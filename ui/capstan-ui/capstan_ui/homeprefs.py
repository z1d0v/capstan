"""Home screen preferences: which home widgets show, and open player at startup.

Stored in ~/.config/capstan-player/home.json (CAPSTAN_HOME_PREFS overrides):

    {"widgets": {"library": true, "nowplaying": true},
     "boot_to_player": false}

Keys are the spec's home.widgets.* and home.boot_to_player. A missing
widget key is true and a missing boot_to_player is false, so an upgrade
keeps today's home. Unknown keys (and a leftover "launcher") are ignored:
the open-player button is always shown. A leftover "sound" widget key from
before 0.8.0 (the removed home sound tile) is ignored the same way. Written atomically (tmp + rename)
so file watchers never see half a file.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .prefsfile import config_path, read_json, write_json

HIDEABLE = ("library", "nowplaying")
LABELS = {"library": "library stats", "nowplaying": "audio player"}
FILE_NAME = "home.json"
# First player-ui start of this login session (tmpfs; gone after a reboot).
ONCE_NAME = "capstan-player-ui.started"
# First capstan-widgets start of this login session (its own marker, so the
# two processes never race for one file).
WIDGETS_ONCE_NAME = "capstan-widgets.started"
SHELL_ONCE_NAME = "capstan-shell.started"
# Written by player-ui once its window has drawn its first visible frame.
PLAYER_SHOWN_NAME = "capstan-player-ui.shown"


def prefs_path() -> Path:
    return config_path("CAPSTAN_HOME_PREFS", FILE_NAME)


def _as_bool(v: Any, default: bool) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("on", "true", "1", "yes"):
            return True
        if s in ("off", "false", "0", "no"):
            return False
    return default


def normalize(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    # accept a nested {"home": {...}} too
    if isinstance(raw.get("home"), dict):
        raw = raw["home"]
    w = raw.get("widgets") if isinstance(raw.get("widgets"), dict) else {}
    return {"widgets": {k: _as_bool(w.get(k), True) for k in HIDEABLE},
            "boot_to_player": _as_bool(raw.get("boot_to_player"), False)}


def load(path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else prefs_path()
    return normalize(read_json(target))


def save(prefs: dict[str, Any], path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else prefs_path()
    clean = normalize(prefs)
    write_json(target, clean)
    return clean


def set_widget(kind: str, on: bool, path: str | os.PathLike | None = None) -> dict[str, Any]:
    if kind not in HIDEABLE:
        raise ValueError(f"not a hideable home widget: {kind!r}")
    prefs = load(path)
    prefs["widgets"][kind] = bool(on)
    return save(prefs, path)


def set_boot_to_player(on: bool, path: str | os.PathLike | None = None) -> dict[str, Any]:
    prefs = load(path)
    prefs["boot_to_player"] = bool(on)
    return save(prefs, path)


def visible_widgets(prefs: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Hideable tiles that are on, in the fixed order. The launcher is
    never in this list: it is always shown."""
    p = normalize(prefs) if prefs is not None else load()
    return tuple(k for k in HIDEABLE if p["widgets"].get(k, True))


def _runtime_dir() -> Path:
    xdg = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    return Path(xdg) if xdg else Path("/run/user") / str(os.getuid())


def claim_first_start(runtime_dir: str | os.PathLike | None = None, name: str = ONCE_NAME) -> bool:
    """True exactly once per login session: the first player-ui start.

    The marker lives in XDG_RUNTIME_DIR (tmpfs, cleared at logout/reboot),
    so a Restart=on-failure later in the session returns False and the
    player stays hidden instead of popping over home or settings."""
    d = Path(runtime_dir) if runtime_dir else _runtime_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(d / name), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    except OSError:
        return False
    os.close(fd)
    return True


def boot_to_player_now(prefs: dict[str, Any] | None = None, runtime_dir: str | os.PathLike | None = None) -> bool:
    """Whether a --hidden player-ui start should show the player now.

    Claims the once-per-session marker on every first start (so turning the
    setting on mid-session does not pop the player on a later restart).

    A theme without a home screen ([layout] home = false, modern) shows the
    player on EVERY start, not only the session's first: there the player is
    the base surface, and a hidden player leaves the old widgets home page on
    screen, which such a theme must never show (2026-11-23: a player-ui
    restart in the session, e.g. a package install or a crash restart, left
    modern on the home tiles; a reboot clears the tmpfs marker and was fine)."""
    first = claim_first_start(runtime_dir)
    if not theme_has_home():
        return True
    p = normalize(prefs) if prefs is not None else load()
    return first and p["boot_to_player"]


def player_shown_path(runtime_dir: str | os.PathLike | None = None) -> Path:
    return (Path(runtime_dir) if runtime_dir else _runtime_dir()) / PLAYER_SHOWN_NAME


def mark_player_shown(runtime_dir: str | os.PathLike | None = None) -> bool:
    """player-ui: its window has painted a visible frame (once per session). Never raises."""
    p = player_shown_path(runtime_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        return True
    except OSError:
        return False


def player_shown(runtime_dir: str | os.PathLike | None = None) -> bool:
    try:
        return player_shown_path(runtime_dir).exists()
    except OSError:
        return False


def defer_home_at_start(prefs: dict[str, Any] | None = None, runtime_dir: str | os.PathLike | None = None,
                        name: str = WIDGETS_ONCE_NAME) -> bool:
    """capstan-widgets: keep the home tiles unmapped at startup until the
    player has painted, because this session opens on the player.

    True only on the widgets' first start of the login session (its own
    marker) when the default page is the player (boot_to_player on, or a
    theme without home), i.e. exactly when player-ui's boot_to_player_now()
    shows the player. A later restart maps home at once. Never raises."""
    try:
        first = claim_first_start(runtime_dir, name)
        return first and default_page(prefs) == "player" and not player_shown(runtime_dir)
    except Exception:
        return False


def defer_chrome_at_start(prefs: dict[str, Any] | None = None, runtime_dir: str | os.PathLike | None = None) -> bool:
    """capstan-shell: the same rule as defer_home_at_start, with the shell's
    own once-per-session marker (status bar held until the player is up)."""
    return defer_home_at_start(prefs, runtime_dir, SHELL_ONCE_NAME)


def theme_has_home() -> bool:
    """False when the active theme declares [layout] home = false."""
    from capstan_ui import theme

    return theme.has_home()


def default_page(prefs: dict[str, Any] | None = None) -> str:
    """The page a session starts on: "player" or "home". (Until 0.8.0 the
    bottom-edge swipe followed it too; GoHome now always goes home.)

    A theme with no home screen ([layout] home = false, e.g. modern) is always
    "player". Any other theme follows the "open player at startup" setting
    (home.boot_to_player): on means "player", off means "home"."""
    if not theme_has_home():
        return "player"
    p = normalize(prefs) if prefs is not None else load()
    return "player" if p["boot_to_player"] else "home"
