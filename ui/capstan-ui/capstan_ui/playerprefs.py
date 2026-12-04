"""Player look preferences: "match background to cover" (every theme).

Stored in ~/.config/capstan-player/player.json (CAPSTAN_PLAYER_PREFS
overrides), next to home.json and written the same way (tmp + rename):

    {"cover_match": false}

Missing or unreadable means off (the user turns it on). Every theme offers
the option (capstan_ui.covercolor picks dark or light ink for the active
theme's mode).
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from .prefsfile import config_path, read_json, write_json

FILE_NAME = "player.json"
# Legacy constant kept for callers/tests; every theme now offers cover-match.
COVER_MATCH_THEMES: tuple[str, ...] = ()
_STAT_TTL = 0.25
_cache: dict[str, Any] = {"t": -1e9, "key": None, "val": None, "path": None}


def prefs_path() -> Path:
    return config_path("CAPSTAN_PLAYER_PREFS", FILE_NAME)


def normalize(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    v = raw.get("cover_match")
    return {"cover_match": v if isinstance(v, bool) else False}


def load(path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else prefs_path()
    return normalize(read_json(target))


def save(prefs: dict[str, Any], path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else prefs_path()
    raw = read_json(target)
    raw = raw if isinstance(raw, dict) else {}
    raw.update(normalize(prefs))  # keep keys a later version may add
    write_json(target, raw)
    _cache["t"] = -1e9
    return normalize(raw)


def set_cover_match(on: bool, path: str | os.PathLike | None = None) -> dict[str, Any]:
    prefs = load(path)
    prefs["cover_match"] = bool(on)
    return save(prefs, path)


def theme_offers_cover_match(th=None) -> bool:  # noqa: ANN001
    """Every Capstan theme offers "match background to cover"."""
    return True


def cover_match_pref(path: str | os.PathLike | None = None, now: float | None = None) -> bool:
    """The stored switch, re-read at most once a second and only when the file changed."""
    target = Path(path) if path else prefs_path()
    now = time.monotonic() if now is None else now
    if _cache["path"] == str(target) and now - _cache["t"] < _STAT_TTL and _cache["val"] is not None:
        return bool(_cache["val"])
    try:
        st = target.stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key != _cache["key"] or _cache["path"] != str(target) or _cache["val"] is None:
        _cache["val"] = load(target)["cover_match"] if key is not None else False
        _cache["key"] = key
    _cache["path"] = str(target)
    _cache["t"] = now
    return bool(_cache["val"])


def cover_match_active(path: str | os.PathLike | None = None) -> bool:
    """On and offered by the active theme."""
    return theme_offers_cover_match() and cover_match_pref(path)
