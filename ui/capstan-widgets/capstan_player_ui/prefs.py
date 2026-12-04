"""Small UI state that survives restarts: album grid sort and recent searches.

Stored as JSON under ~/.local/state/capstan/ ($XDG_STATE_HOME/capstan, or
$CAPSTAN_STATE_DIR for tests), written atomically (tmp + rename). Nothing
here touches mpd, ALSA, the mixer, capstan-audio-route or capstan-sys.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from capstan_ui import config as _config

LIBRARY_FILE = "library-ui.json"
SEARCH_FILE = "search.json"
RECENT_MAX = 5


def state_dir() -> Path:
    env = _config.get("CAPSTAN_STATE_DIR")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return base / "capstan"


def _read(name: str) -> dict[str, Any]:
    try:
        data = json.loads((state_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(name: str, data: dict[str, Any]) -> Path:
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    dest = d / name
    import tempfile  # on first write only (startup 2026-11-23)

    fd, tmp = tempfile.mkstemp(prefix=f".{name}.", dir=str(d))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return dest


def load_album_sort(default: str = "title") -> str:
    v = str(_read(LIBRARY_FILE).get("album_sort") or "")
    return v if v in ("artist", "title") else default


def save_album_sort(sort: str) -> None:
    if sort not in ("artist", "title"):
        raise ValueError(f"unknown sort {sort!r}")
    data = _read(LIBRARY_FILE)
    data["album_sort"] = sort
    try:
        _write(LIBRARY_FILE, data)
    except OSError:
        pass  # read-only home: the choice lasts until the UI restarts


def load_recent() -> list[str]:
    raw = _read(SEARCH_FILE).get("recent") or []
    out = [str(q).strip() for q in raw if isinstance(q, str) and str(q).strip()]
    return out[:RECENT_MAX]


def push_recent(recent: list[str], query: str) -> list[str]:
    """Newest first, case-insensitive de-dupe, at most RECENT_MAX."""
    q = " ".join((query or "").split())
    if not q:
        return list(recent)
    out = [q] + [r for r in recent if r.casefold() != q.casefold()]
    return out[:RECENT_MAX]


def save_recent(recent: list[str]) -> None:
    data = _read(SEARCH_FILE)
    data["recent"] = list(recent)[:RECENT_MAX]
    try:
        _write(SEARCH_FILE, data)
    except OSError:
        pass
