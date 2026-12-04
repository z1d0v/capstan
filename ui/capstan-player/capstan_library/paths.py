"""Writable locations and safety checks for the AM2 library index.

The player is the only writer. It may write under ~/.local/share/capstan-player
and ~/.cache/capstan-player. It must never create, modify, move or delete
anything under a Music folder or on a leftover Android path for a
configured or auto-detected music card. On the device, the Linux home
directory may live on that same card as the root filesystem; writing to
$HOME is fine.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Iterable
from capstan_ui import config as _config

DATA_HOME = os.path.expanduser("~/.local/share/capstan-player")
CACHE_HOME = os.path.expanduser("~/.cache/capstan-player")
CONFIG_HOME = os.path.expanduser("~/.config/capstan-player")

DEFAULT_DB = os.path.join(DATA_HOME, "library.db")
DEFAULT_STATS = os.path.join(DATA_HOME, "stats.json")
DEFAULT_ART_CACHE = os.path.join(CACHE_HOME, "art")
DEFAULT_LIBRARY_CONF = os.path.join(CONFIG_HOME, "library.conf")
DEFAULT_PATH_CONF = os.path.join(CONFIG_HOME, "path.conf")

_FAT_UUID_RE = re.compile(r"(?i)^[0-9A-F]{4}-[0-9A-F]{4}$")
_GPT_UUID_RE = re.compile(r"(?i)^[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}$")
_VFAT_TYPES = frozenset({"vfat", "exfat", "msdos", "fat", "fat32"})
_ANDROID_SKIP = frozenset({"emulated", "self", "sdcard0", "sdcard", ".", ".."})


def _current_user() -> str:
    return os.environ.get("USER") or os.environ.get("LOGNAME") or Path.home().name or "user"


def normalize_volume_uuid(value: str | None) -> str | None:
    """Return a canonical volume UUID, or None if value is not a UUID."""
    if not value:
        return None
    text = value.strip()
    if _FAT_UUID_RE.match(text) or _GPT_UUID_RE.match(text):
        return text.upper()
    return None


def _uuid_in_path(path: Path) -> str | None:
    for part in path.parts:
        uuid = normalize_volume_uuid(part)
        if uuid:
            return uuid
    return None


def path_conf_file() -> Path:
    """path.conf: $CAPSTAN_PATH_CONF, else $XDG_CONFIG_HOME/capstan-player/path.conf."""
    env = (_config.get("CAPSTAN_PATH_CONF") or "").strip()
    if env:
        return Path(os.path.expanduser(env))
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return Path(os.path.expanduser(xdg)) / "capstan-player" / "path.conf"
    return Path(DEFAULT_PATH_CONF)


def _music_card_from_conf(conf: Path) -> str | None:
    if not conf.is_file():
        return None
    try:
        lines = conf.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip().lower() == "music_card":
            value = value.strip()
            return value or None
    return None


def music_card_spec() -> str | None:
    """Configured card location: env (UUID or mount path), then path.conf music_card=."""
    env = (_config.get("CAPSTAN_MUSIC_CARD") or "").strip()
    if env:
        return env
    return _music_card_from_conf(path_conf_file())


def linux_media_roots(user: str | None = None) -> list[Path]:
    u = user or _current_user()
    return [Path("/run/media") / u, Path("/media") / u]


def android_storage_roots() -> list[Path]:
    return [Path("/storage"), Path("/mnt/media_rw")]


def read_mount_table(path: str | os.PathLike | None = None) -> list[tuple[str, str, str]]:
    """Parse a /proc/self/mounts-style file into (device, mountpoint, fstype) rows."""
    src = Path(path or "/proc/self/mounts")
    try:
        text = src.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        rows.append((parts[0], parts[1].replace("\\040", " "), parts[2]))
    return rows


def _fstype_for(path: Path, mounts: list[tuple[str, str, str]]) -> str | None:
    best = None
    best_len = -1
    want = str(path)
    for _dev, mp, fs in mounts:
        if want == mp or want.startswith(mp.rstrip("/") + "/"):
            if len(mp) > best_len:
                best, best_len = fs, len(mp)
    return best


def _is_vfat_mount(path: Path, mounts: list[tuple[str, str, str]]) -> bool:
    fs = _fstype_for(path, mounts)
    return bool(fs and fs.lower() in _VFAT_TYPES)


def _has_music_dir(path: Path) -> bool:
    return (path / "Music").is_dir() or (path / "Music" / "Library").is_dir()


def _resolve_spec(spec: str) -> tuple[str | None, Path | None]:
    raw = os.path.expanduser(spec.strip())
    uuid = normalize_volume_uuid(raw)
    if uuid:
        user = _current_user()
        candidates: list[Path] = []
        for root in android_storage_roots():
            candidates.append(root / uuid)
        for root in linux_media_roots(user):
            candidates.append(root / uuid)
        for cand in candidates:
            if cand.is_dir():
                return uuid, cand
        return uuid, None
    mount = Path(raw)
    return _uuid_in_path(mount), mount


def _auto_detect_music_card() -> tuple[str | None, Path | None]:
    """First qualifying Linux media mount, then leftover Android /storage layout."""
    mounts = read_mount_table()
    for root in linux_media_roots():
        if not root.is_dir():
            continue
        try:
            children = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            continue
        for child in children:
            if _has_music_dir(child) and _is_vfat_mount(child, mounts):
                return _uuid_in_path(child), child
    for root in android_storage_roots():
        if not root.is_dir():
            continue
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            if name in _ANDROID_SKIP or name.startswith("."):
                continue
            uuid = normalize_volume_uuid(name)
            if not uuid:
                continue
            path = root / name
            if path.is_dir():
                return uuid, path
    return None, None


def resolve_music_card() -> tuple[str | None, Path | None]:
    """Return (uuid, mount_path) for the music card, or (None, None) if none.

    Order: $CAPSTAN_MUSIC_CARD (UUID or path), then music_card= in path.conf
    under $XDG_CONFIG_HOME/capstan-player (or ~/.config/capstan-player),
    then auto-detect, then no card (internal library only).
    """
    spec = music_card_spec()
    if spec:
        return _resolve_spec(spec)
    return _auto_detect_music_card()


def music_card_uuid() -> str | None:
    uuid, _mount = resolve_music_card()
    return uuid


def music_card_path() -> Path | None:
    _uuid, mount = resolve_music_card()
    return mount


def music_card_note(uuid: str | None = None) -> str:
    u = uuid or music_card_uuid()
    label = f"microSD {u}" if u else "This microSD"
    if u:
        return (
            f"{label} is reserved for a future Linux root. "
            "This scan is read-only and never writes to the card."
        )
    return (
        "This microSD is reserved for a future Linux root. "
        "This scan is read-only and never writes to the card."
    )


def is_card_path(path: str | os.PathLike) -> bool:
    """True for the resolved music-card mount or leftover Android volume paths, not the Linux root fs."""
    p = Path(path)
    uuid, mount = resolve_music_card()
    if uuid and any(part.upper() == uuid for part in p.parts):
        return True
    s = str(p)
    if uuid:
        for prefix in (f"/storage/{uuid}", f"/mnt/media_rw/{uuid}"):
            if prefix in s or prefix.lower() in s.lower():
                return True
    if mount:
        ms = str(mount)
        if s == ms or s.startswith(ms.rstrip("/") + "/"):
            return True
        try:
            real_p, real_m = os.path.realpath(s), os.path.realpath(ms)
            if real_p == real_m or real_p.startswith(real_m.rstrip("/") + os.sep):
                return True
        except OSError:
            pass
    return False


def is_music_tree(path: str | os.PathLike) -> bool:
    return "Music" in Path(path).parts


def refuse_write(path: str | os.PathLike, what: str = "path") -> None:
    p = Path(path)
    if is_card_path(p):
        uuid = music_card_uuid()
        label = uuid or "music card"
        raise ValueError(f"refusing to write {what} on reserved microSD ({label}): {path}")
    if is_music_tree(p):
        raise ValueError(f"refusing to write {what} under a Music folder: {path}")


def ensure_dir(path: str | os.PathLike, what: str = "directory") -> str:
    refuse_write(path, what)
    Path(path).mkdir(parents=True, exist_ok=True)
    return str(path)


def atomic_write_bytes(dest: str | os.PathLike, data: bytes, what: str = "file") -> None:
    """Write to a temp file in the same directory, fsync, then os.replace."""
    dest = Path(dest)
    refuse_write(dest, what)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        refuse_write(tmp, what)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(dest: str | os.PathLike, text: str, what: str = "file") -> None:
    atomic_write_bytes(dest, text.encode("utf-8"), what)


def default_roots() -> list[str]:
    """Library roots: CAPSTAN_LIBRARY_ROOTS, then library.conf, then ~/Music/Library."""
    env = _config.get("CAPSTAN_LIBRARY_ROOTS") or ""
    if env.strip():
        return [os.path.expanduser(p) for p in env.split(os.pathsep) if p.strip()]
    conf = Path(_config.get("CAPSTAN_LIBRARY_CONF") or DEFAULT_LIBRARY_CONF)
    if conf.is_file():
        roots: list[str] = []
        for line in conf.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("root="):
                line = line.split("=", 1)[1].strip()
            roots.append(os.path.expanduser(line))
        if roots:
            return roots
    library = os.path.expanduser("~/Music/Library")
    if os.path.isdir(library):
        return [library]
    music = os.path.expanduser("~/Music")
    if os.path.isdir(music):
        return [music]
    return [library]


def existing_roots(roots: Iterable[str] | None = None) -> list[str]:
    out: list[str] = []
    for r in roots if roots is not None else default_roots():
        if r and os.path.isdir(r):
            out.append(os.path.abspath(r))
    return out
