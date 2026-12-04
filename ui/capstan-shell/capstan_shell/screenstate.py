"""Is the panel lit right now? A read-only probe for the charger notice.

The shell never turns the screen on or off: capstan-input (am2-input) owns
that, and capstan-sys owns the timeout. This module only answers "is the
screen already on?", so a charger plug / unplug can show a brief notice
when it is and stay dark when it is not.

Sources, first answer wins:
  1. /run/capstan/screen, written by capstan-input: "on" or "off"
     (whitespace stripped, any case). Authoritative; updated within 2 s of
     every change, idle blanks included. Anything else in it is unknown.
     Its mtime tells when the state last changed.
  2. DRM connector ``dpms`` in sysfs: "On" means lit; "Off", "Standby" and
     "Suspend" mean dark. Only connected connectors count.
  3. backlight ``bl_power``: 4 (FB_BLANK_POWERDOWN) means dark. 0 alone is
     not proof of "on" (idle blanking is DPMS-only), so it is not used for a
     yes.
No answer means unknown, and callers treat unknown as "off" (no notice).
system.json is not used (it can be stale). Nothing here writes, watches,
or calls a compositor or capstan-sys: one small read when asked.
"""
from __future__ import annotations

import os
from pathlib import Path
from capstan_ui import config as _config

DEFAULT_RUN_DIR = Path("/run/capstan")
SCREEN_NAME = "screen"
DEFAULT_DRM_DIR = Path("/sys/class/drm")
DEFAULT_BACKLIGHT_DIR = Path("/sys/class/backlight")


def _dir(env: str, default: Path) -> Path:
    raw = (os.environ.get(env) or "").strip()
    return Path(raw) if raw else default


def screen_file_path() -> Path:
    raw = (_config.get("CAPSTAN_SCREEN_STATE") or "").strip()
    if raw:
        return Path(raw)
    return _dir("CAPSTAN_RUN_DIR", DEFAULT_RUN_DIR) / SCREEN_NAME


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii", errors="replace").strip()
    except OSError:
        return None


def read_screen_file(path: Path | None = None) -> tuple[bool | None, float | None]:
    """(state, mtime) from capstan-input's screen file. state is None when the
    file is missing, unreadable or holds anything but on / off."""
    p = path or screen_file_path()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return None, None
    raw = _read(p)
    word = (raw or "").strip().lower()
    if word == "on":
        return True, mtime
    if word == "off":
        return False, mtime
    return None, None


def drm_state(root: Path | None = None) -> bool | None:
    """True if any connected connector reports DPMS On, False if all report off."""
    root = root or _dir("CAPSTAN_DRM_DIR", DEFAULT_DRM_DIR)
    seen_off = False
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return None
    for conn in entries:
        dpms = _read(conn / "dpms")
        if dpms is None:
            continue
        status = (_read(conn / "status") or "").lower()
        if status and status != "connected":
            continue
        d = dpms.lower()
        if d == "on":
            return True
        if d in ("off", "standby", "suspend"):
            seen_off = True
    return False if seen_off else None


def backlight_off(root: Path | None = None) -> bool:
    """True when a backlight reports bl_power 4 (powered down)."""
    root = root or _dir("CAPSTAN_BACKLIGHT_DIR", DEFAULT_BACKLIGHT_DIR)
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return False
    for dev in entries:
        if _read(dev / "bl_power") == "4":
            return True
    return False


def probe() -> tuple[bool | None, float | None]:
    """(state, changed_at): the screen file first, then dpms / bl_power.
    changed_at is the screen file's mtime, None for the sysfs fallback."""
    state, mtime = read_screen_file()
    if state is not None:
        return state, mtime
    if backlight_off():
        return False, None
    return drm_state(), None


def any_source() -> bool:
    """True if at least one screen source exists: the screen file (whatever it
    holds), a DRM connector dpms node or a backlight bl_power node. False means
    this system has no probe at all (callers then do not wait for the screen)."""
    try:
        screen_file_path().stat()
        return True
    except OSError:
        pass
    for root, node in ((_dir("CAPSTAN_DRM_DIR", DEFAULT_DRM_DIR), "dpms"),
                       (_dir("CAPSTAN_BACKLIGHT_DIR", DEFAULT_BACKLIGHT_DIR), "bl_power")):
        try:
            if any((d / node).exists() for d in root.iterdir()):
                return True
        except OSError:
            continue
    return False


def screen_on() -> bool | None:
    """True / False when known, None when no source answers."""
    return probe()[0]


def screen_is_on() -> bool:
    """screen_on() with unknown treated as off: the safe answer for a notice."""
    return screen_on() is True
