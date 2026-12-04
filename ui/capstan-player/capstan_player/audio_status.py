"""Read-only view of the audio route state written by capstan-audio-route.

capstan-audio-route owns the output: routing, mute and volume.
It publishes /run/capstan/audio.json; the player only reads it, and only to
decide whether starting playback makes sense. The player never mutes,
unmutes, sets volume or changes the route, and never calls
capstan-audio-route for that.

Fields used (others are ignored, the format may grow):
  route      str   canonical output: se, btl, usb, usb_gadget, or off.
                   "off" and "none" mean no output. A missing field is
                   not a reason to refuse play (legacy audio.json).
  active     bool  an output is live (headphones plugged in). Missing -> true.
  user_mute  bool  the user muted. The player shows "muted" and leaves it.
  volume     int   optional, shown read-only.
  dsd        bool  the current source is DSD (true even after SE-path PCM conversion).
  dsd_mode   str   pcm or native. Empty when the field is absent.
  dsd_native_btl  bool  native DSD on the 4.4 mm jack is allowed.
A missing or unreadable file means "no information": playback is allowed,
so a box or a device without capstan-audio-route keeps working.
$CAPSTAN_AUDIO_STATUS overrides the path (tests, development).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from capstan_ui.audio_route import route_is_off
from capstan_ui.usb_dac import UsbDac, parse_usb_dac
from capstan_ui import config as _config

DEFAULT_PATH = Path("/run/capstan/audio.json")

OK = "ok"
NO_OUTPUT = "no-output"
MUTED = "muted"

MESSAGES = {
    MUTED: "muted",
}


def status_path(override: str | os.PathLike | None = None) -> Path:
    raw = override if override is not None else _config.get("CAPSTAN_AUDIO_STATUS")
    return Path(raw).expanduser() if raw else DEFAULT_PATH


def _bool(v: Any, default: bool) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
    return default


@dataclass(frozen=True)
class AudioStatus:
    present: bool = False
    active: bool = True
    user_mute: bool = False
    volume: int | None = None
    dsd: bool = False
    dsd_mode: str = ""
    dsd_native_btl: bool = False
    usb_dac: UsbDac = field(default_factory=UsbDac)
    route: str | None = None  # None when the route field is missing

    @property
    def no_output(self) -> bool:
        """Always False: playing with nothing plugged in is allowed.

        Kept as a property for callers; the backend keeps an idle muted sink."""
        return False

    @property
    def idle(self) -> bool:
        """True when the route is off/none (nothing plugged in). Display only."""
        return self.route is not None and route_is_off(self.route)

    @property
    def gate(self) -> str:
        """OK or MUTED: whether the player may start playback.

        A missing route field is not a reason to refuse (legacy files, and
        the 2026-11-15 default). A present off/none route is.
        `active` is still parsed for display."""
        if self.user_mute:
            return MUTED
        return OK

    @property
    def can_play(self) -> bool:
        return self.gate == OK

    @property
    def message(self) -> str:
        """Dim status line for the player UI, '' when nothing to say.

        Mute stays on the line. The no-output case is a short toast instead.
        """
        if self.gate == MUTED:
            return MESSAGES[MUTED]
        return ""

    @property
    def status_line(self) -> str:
        """Player page strip: `message`, else a dim "No output" when nothing is plugged in.

        Plain hint, no warning styling; play is never blocked by it."""
        return self.message or ("No output" if self.idle else "")

    @property
    def play_block_message(self) -> str:
        """Copy for a play press that must not start: toast or error."""
        if self.gate == MUTED:
            return MESSAGES[MUTED]
        return ""

    def shows_playing(self, status: str | None = None, playing: bool = False) -> bool:
        """Whether transport should look and tick as playing."""
        return bool(playing) or (status or "") == "Playing"

    @property
    def volume_label(self) -> str:
        return "" if self.volume is None else f"vol {self.volume}"


def parse(data: Any) -> AudioStatus:
    if not isinstance(data, dict):
        return AudioStatus()
    vol = data.get("volume")
    try:
        volume = int(vol) if vol is not None and not isinstance(vol, bool) else None
    except (TypeError, ValueError):
        volume = None
    # capstan-audio 0.1.0-9: with route "bluetooth" the top-level volume / user_mute already are the
    # headphone's (the jack is under "wired"), so they are used as they are. Only the earlier
    # volume_target / bt_volume keys are a fallback, and only for a file whose route is not bluetooth.
    # Read-only: the player never sets volume or unmutes.
    user_mute = _bool(data.get("user_mute"), False)
    bt_volume = data.get("bt_volume")
    if (str(data.get("route") or "").strip().lower() != "bluetooth"
            and str(data.get("volume_target") or "").strip().lower() == "bluetooth"
            and isinstance(bt_volume, (int, float)) and not isinstance(bt_volume, bool)):
        volume = max(0, min(120, int(round(bt_volume))))
        user_mute = _bool(data.get("bt_muted"), False)
    mode = str(data.get("dsd_mode") or "").strip().lower()
    if mode not in ("pcm", "native"):
        mode = ""
    route = None
    if "route" in data:
        raw = data.get("route")
        if raw is not None and str(raw).strip() != "":
            route = str(raw).strip().lower()
    return AudioStatus(
        present=True,
        active=_bool(data.get("active"), True),
        user_mute=user_mute,
        volume=volume,
        dsd=_bool(data.get("dsd"), False),
        dsd_mode=mode,
        dsd_native_btl=_bool(data.get("dsd_native_btl"), False),
        usb_dac=parse_usb_dac(data),
        route=route,
    )


def read(path: str | os.PathLike | None = None) -> AudioStatus:
    """Never raises. Missing/unreadable/invalid -> AudioStatus() (play allowed)."""
    try:
        text = status_path(path).read_text(encoding="utf-8")
        return parse(json.loads(text))
    except (OSError, ValueError, UnicodeDecodeError):
        return AudioStatus()


def blocked_error(st: AudioStatus) -> str:
    """'' if playback may start, else the 'error: ...' string the API returns."""
    return "" if st.can_play else f"error: {st.message}"
