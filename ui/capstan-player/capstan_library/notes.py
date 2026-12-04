"""Artist bios and album notes for the bio and album pages (read-only).

The JSON files were written in earlier design work (one file per artist or
album plus an index.json of normalised names to slugs). Search order:
$CAPSTAN_BIOS / $CAPSTAN_ALBUMS, ~/.local/share/capstan-player/{bios,albums},
/usr/share/capstan-player/{bios,albums}, then the source tree
(linux/capstan-player/data). Lives in capstan_library so the player
service (artist Top 5 "start with" picks) and the UI read the same files. Unknown names return an empty record, which the
pages show as "no bio yet" / "no notes yet". Text with an ellipsis is
refused rather than shown.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

NO_BIO = "no bio yet"
NO_NOTES = "no notes yet"
INDEX = "index.json"
_SRC = Path(__file__).resolve().parents[1] / "data"


def _dirs(kind: str) -> list[Path]:
    env = os.environ.get("CAPSTAN_BIOS" if kind == "bios" else "CAPSTAN_ALBUMS")
    out = [Path(env)] if env else []
    out += [
        Path.home() / ".local/share/capstan-player" / kind,
        Path("/usr/share/capstan-player") / kind,
        _SRC / kind,
    ]
    return out


def data_dir(kind: str) -> Path | None:
    for d in _dirs(kind):
        if (d / INDEX).is_file():
            return d
    return None


def normalise(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "").strip()
    return re.sub(r"\s+", " ", s).casefold()


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def artist_keys(name: str) -> list[str]:
    keys: list[str] = []

    def add(raw: str) -> None:
        n = normalise(raw)
        for k in (n, _fold(n)):
            if k and k not in keys:
                keys.append(k)
        if n.startswith("the "):
            add(n[4:])
        if "&" in n:
            add(n.replace("&", "and"))

    add(name)
    parts = re.split(r"\s*(?:,|&|/)\s*|\s+(?:feat\.?|ft\.?|featuring)\s+", name or "", maxsplit=1, flags=re.I)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        add(parts[0])
        add(parts[1])
    return keys


def album_keys(artist: str, title: str) -> list[str]:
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


@lru_cache(maxsize=8)
def _index_at(directory: str, mtime_ns: int) -> dict[str, str]:
    try:
        data = json.loads((Path(directory) / INDEX).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _index(directory: str) -> dict[str, str]:
    # Keyed on the file's mtime so notes copied in by a sync show up without
    # restarting the UI or the player service.
    try:
        mtime = (Path(directory) / INDEX).stat().st_mtime_ns
    except OSError:
        mtime = -1
    return _index_at(directory, mtime)


def _read(directory: Path, keys: list[str]) -> dict[str, Any] | None:
    idx = _index(str(directory))
    for k in keys:
        slug = idx.get(k)
        if not slug:
            continue
        try:
            data = json.loads((directory / f"{slug}.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return None


def _paragraphs(data: dict[str, Any], body_key: str) -> list[str]:
    paras = data.get("paragraphs")
    if isinstance(paras, list):
        out = [str(p).strip() for p in paras if str(p).strip()]
    else:
        out = [p.strip() for p in str(data.get(body_key) or "").split("\n\n") if p.strip()]
    if any("..." in p or "…" in p for p in out):
        return []  # never surface a truncated extract
    return out


def load_bio(artist: str, directory: str | Path | None = None) -> dict[str, Any]:
    rec = {"name": artist or "", "facts": "", "paragraphs": [], "library": [], "found": False}
    if not (artist or "").strip():
        return rec
    d = Path(directory) if directory else data_dir("bios")
    if d is None:
        return rec
    data = _read(d, artist_keys(artist))
    if not data:
        return rec
    paras = _paragraphs(data, "bio")
    facts = [str(data.get(k) or "").strip() for k in ("origin", "years")]
    genres = data.get("genres") or []
    if isinstance(genres, list) and genres:
        facts.append(", ".join(str(g) for g in genres if g))
    rec.update(
        name=str(data.get("name") or artist),
        facts="  ·  ".join(f for f in facts if f),
        paragraphs=paras,
        library=[str(x) for x in (data.get("library") or []) if x],
        found=bool(paras),
    )
    return rec


def load_album(artist: str, title: str, directory: str | Path | None = None) -> dict[str, Any]:
    rec = {"title": title or "", "artist": artist or "", "facts": "", "paragraphs": [], "found": False}
    if not (title or "").strip():
        return rec
    d = Path(directory) if directory else data_dir("albums")
    if d is None:
        return rec
    data = _read(d, album_keys(artist, title))
    if not data:
        return rec
    paras = _paragraphs(data, "notes")
    facts = [str(data.get(k) or "").strip() for k in ("year", "label", "recorded")]
    rec.update(
        title=str(data.get("title") or title),
        artist=str(data.get("artist") or artist),
        facts="  ·  ".join(f for f in facts if f),
        paragraphs=paras,
        found=bool(paras),
    )
    return rec
