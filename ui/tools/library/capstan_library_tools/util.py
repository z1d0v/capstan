"""Shared helpers: paths, slugs, names, and atomic writes."""
from __future__ import annotations

import json
import os
import posixpath
import re
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

# Folder images the on-device art loader recognises first.
FOLDER_COVER_NAMES = ("cover.jpg", "folder.jpg", "front.jpg", "cover.png")
FOLDER_COVER_STEMS = ("cover", "folder", "front")
IMAGE_EXTS = {".jpg", ".jpeg", ".png"}

# Extensions the slim MPD on the player can decode (plus a few it shows as
# unsupported, which we still scan for tags).
AUDIO_EXTS = frozenset({
    ".flac", ".dsf", ".dff", ".wav", ".aif", ".aiff", ".aifc", ".w64", ".caf",
    ".mp3", ".ogg", ".oga", ".opus", ".aac",
    ".m4a", ".mp4", ".m4b", ".alac", ".wv", ".ape", ".wma",
})

PLAYABLE_EXTS = frozenset({
    ".flac", ".dsf", ".dff", ".wav", ".aif", ".aiff", ".aifc", ".w64", ".caf",
    ".mp3", ".ogg", ".oga", ".opus", ".aac",
})


def expand(path: str | os.PathLike) -> Path:
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def normalise(name: str) -> str:
    """Match capstan_library.notes.normalise: NFKC, strip, fold, squash spaces."""
    s = unicodedata.normalize("NFKC", name or "").strip()
    return re.sub(r"\s+", " ", s).casefold()


def fold(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )


def artist_keys(name: str) -> list[str]:
    """Index keys compatible with capstan_library.notes.artist_keys."""
    keys: list[str] = []

    def add(raw: str) -> None:
        n = normalise(raw)
        for k in (n, fold(n)):
            if k and k not in keys:
                keys.append(k)
        if n.startswith("the "):
            add(n[4:])
        if "&" in n:
            add(n.replace("&", "and"))

    add(name)
    parts = re.split(
        r"\s*(?:,|&|/)\s*|\s+(?:feat\.?|ft\.?|featuring)\s+",
        name or "",
        maxsplit=1,
        flags=re.I,
    )
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        add(parts[0])
        add(parts[1])
    return keys


def album_keys(artist: str, title: str) -> list[str]:
    """Index keys compatible with capstan_library.notes.album_keys."""
    keys: list[str] = []

    def add(raw: str) -> None:
        n = normalise(raw)
        if n and n not in keys:
            keys.append(n)

    title = (title or "").replace("…", " ").replace("...", " ").strip()
    artist = (artist or "").strip()
    short = title[: title.rfind("(")].strip() if "(" in title and title.endswith(")") else ""
    if title:
        add(title)
        if short:
            add(short)
    if artist and title:
        for a in artist_keys(artist) or [artist]:
            for t in (title, short):
                if t:
                    add(f"{a}|{t}")
                    add(f"{a} - {t}")
                    add(f"{a}/{t}")
    return keys


def slugify(name: str) -> str:
    """Lowercase hyphenated slug from a display name."""
    s = fold(normalise(name))
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-") or "untitled"


def contains_ellipsis(text: str) -> bool:
    return "..." in (text or "") or "…" in (text or "")


def text_has_ellipsis(*parts: str) -> bool:
    return any(contains_ellipsis(p) for p in parts if p)


def atomic_write_bytes(dest: str | os.PathLike, data: bytes) -> None:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(dest: str | os.PathLike, text: str) -> None:
    if not text.endswith("\n"):
        text += "\n"
    atomic_write_bytes(dest, text.encode("utf-8"))


def atomic_write_json(dest: str | os.PathLike, data: Any) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(dest, text)


def is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def refuse_under_source(dest: Path, source: Path, what: str) -> None:
    """Refuse to write tool output into the music source tree."""
    if is_under(dest, source):
        raise ValueError(f"refusing to write {what} under the music source: {dest}")


# --- remote / rsync path safety ------------------------------------------------

_HOST_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
    r"|\[(?:[0-9A-Fa-f:]+)\]|\d{1,3}(?:\.\d{1,3}){3})$"
)
_USER_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]*$")


def check_ssh_user(user: str) -> str:
    if not user or not _USER_RE.match(user):
        raise ValueError(f"invalid ssh user: {user!r}")
    return user


def check_ssh_host(host: str) -> str:
    if not host or not _HOST_RE.match(host):
        raise ValueError(f"invalid ssh host: {host!r}")
    return host


def safe_target_dir(path: str) -> str:
    """Normalise a destination directory and reject paths that climb or are root.

    The returned path is the exact rsync destination directory. rsync will only
    be invoked with this path as the destination, so it cannot write outside it.
    """
    raw = (path or "").strip()
    if not raw:
        raise ValueError("target directory is required")
    if raw != (path or "").strip() or "\x00" in raw:
        raise ValueError("invalid target directory")
    if any(part == ".." for part in re.split(r"[/\\]", raw)):
        raise ValueError(f"refusing target directory that climbs: {path}")
    # Keep a leading tilde as a remote home prefix; do not expand it here
    # (the remote account may differ from this machine).
    if raw.startswith("~"):
        rest = raw[1:]
        if rest and not rest.startswith("/"):
            raise ValueError(f"refusing target directory: {path}")
        body = rest[1:] if rest.startswith("/") else rest
        if any(part == ".." for part in body.split("/")):
            raise ValueError(f"refusing target directory that climbs: {path}")
        normalised = "~" + ("/" + "/".join(p for p in body.split("/") if p) if body else "")
        if normalised in {"~", "~/"}:
            raise ValueError("refusing to use the remote home root as the sync target")
        return normalised
    # Local-style or absolute remote path.
    if raw.startswith("/"):
        normalised = posixpath.normpath(raw)
    else:
        # relative dest: still reject climb; do not implicitly write to cwd root
        normalised = posixpath.normpath("/" + raw).lstrip("/") or "."
        if normalised.startswith(".."):
            raise ValueError(f"refusing target directory that climbs: {path}")
        # treat as relative; still refuse empty / dot
    if normalised in {"/", ".", "", "./"}:
        raise ValueError("refusing to use a filesystem root as the sync target")
    if normalised.startswith("//"):
        raise ValueError(f"refusing target directory: {path}")
    # Require some depth so `rsync --delete /` can never happen by typo.
    parts = [p for p in PurePosixPath(normalised).parts if p not in ("/",)]
    if normalised.startswith("/") and len(parts) < 2:
        raise ValueError(
            "refusing a shallow target directory; "
            "give at least two path components (for example /home/user/Music/Library)"
        )
    return normalised


def fingerprint_name(name: str) -> str:
    """Loose key for clustering artist spellings."""
    s = fold(normalise(name))
    if s.startswith("the "):
        s = s[4:]
    s = s.replace("&", "and")
    s = re.sub(r"[^\w\s]", "", s)
    return re.sub(r"\s+", " ", s).strip()
