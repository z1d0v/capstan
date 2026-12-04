"""OSD model: audio.json / osd.event parsing, the views they map to,
the charger and headphone notice rules and the show/hide controller. No drawing.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from capstan_ui import theme

from .statusbar import route_label
from capstan_ui import config as _config

# --- paths and protocol -------------------------------------------------------

DEFAULT_RUN_DIR = Path("/run/capstan")


DEFAULT_HOLD_PATH = Path("/sys/bus/platform/devices/hold_switch/state")


DEFAULT_RELOAD_STAMP = Path.home() / ".config" / "capstan" / "theme" / "reload"


AUDIO_NAME = "audio.json"


EVENT_NAME = "osd.event"


VOL_MAX = 120


HIDE_AFTER_S = 1.2


STALE_AFTER_MS = 2000


RETRY_MS = 5000


EVENT_KINDS = frozenset({"play", "pause", "next", "prev", "stop", "hold", "power"})


# View-kind names for a route change (ids stay se / btl).
ROUTE_LABELS = {"se": "headphones", "btl": "balanced", "bluetooth": "bluetooth"}


JACK_ROUTES = frozenset({"se", "btl"})


# Plug notices. Headphone plug and unplug use the normal card and duration
# (the screen is woken for them by the input side, never by this module).
# A charger plug / unplug never wakes the screen: its notice is shown only
# when the panel is already on, after the plug state has settled, at most
# once per cooldown, and for a shorter time.
CHARGER_KINDS = frozenset({"charger_in", "charger_out"})


CHARGER_HIDE_S = 0.9


CHARGER_SETTLE_S = 0.6    # a plug state must hold this long (contact bounce, flaky cable)


CHARGER_COOLDOWN_S = 5.0  # at most one charger notice per this many seconds


# A screen-state change stamped later than this before the charger change began
# counts as part of the same moment (a coincident wake): no charger notice.
SCREEN_CHANGE_GRACE_S = 0.5


# Headphone cards and a dark screen: capstan-audio wakes the panel on a jack
# change, ~1.2-1.9 s after the uevent. A card that fires while the screen reads
# off (or unknown) is held, the screen polled every HOLD_POLL_S, and the card is
# shown with its full HIDE_AFTER_S from the moment the screen reads on. It is
# dropped silently HOLD_MAX_S after the jack event. Charger notices never wait.
HEADPHONE_KINDS = frozenset({"headphones", "balanced", "unplugged"})


HOLD_POLL_S = 0.12


HOLD_MAX_S = 3.0


# Design px (720x1280). Volume and mute use a slim vertical pill on the
# right edge, vertically centered. Other kinds use a compact horizontal
# card (icon + short label) centered on the panel. Every size here is
# design px: the window is design * ui_scale logical px (0.5 under sway at
# scale 2: 360x640 logical; 0.625 under Hyprland at 1.6), so the OSD keeps
# its physical size on the panel. osd_scale() shrinks it further only if a
# card would not fit inside the panel with OSD_MARGIN on both sides.
PANEL_W = 400


PANEL_H = 112


ICON_SIZE = 56


LABEL_SIZE = 24


VOLUME_SIZE = 36


CARD_PAD = 28


CARD_MIN_W = 200


CARD_MAX_W = 400  # design px: 200 logical at ui_scale 0.5 (360-px panel)


OSD_MARGIN = 24  # design px kept clear on each side of the panel


# Volume HUD (design px): capsule with the number underneath. No icon.
VOL_HUD_W = 64


VOL_HUD_PAD = 10   # = capstan_ui.hud.PAD: one even inset, panel edge to track on the sides, top and bottom


VOL_PILL_W = VOL_HUD_W - 2 * VOL_HUD_PAD   # 44: track fills the panel width minus the inset


VOL_PILL_H = 256


VOL_NUMBER_SIZE = 26  # band for the digits' ink (body digits are ~14-18 px tall); the ink bottom is pinned VOL_HUD_PAD above the panel bottom


VOL_EDGE = 16


VOL_STACK_GAP = 10


VOL_HUD_RADIUS = VOL_HUD_W / 2.0                    # outer panel corner radius


VOL_PILL_RADIUS = VOL_HUD_RADIUS - VOL_HUD_PAD      # concentric track radius (= pill width / 2)


VOL_NUMBER_BELOW = 6   # extra room under the digits; theme token [hud] volume_number_below


VOL_NUMBER_BELOW_MAX = 24


VOL_HUD_H = (   # default-theme height; vol_hud_h(look) follows the token
    VOL_HUD_PAD
    + VOL_PILL_H
    + VOL_STACK_GAP
    + VOL_NUMBER_SIZE
    + VOL_NUMBER_BELOW
    + VOL_HUD_PAD
)


VOL_BT_BAND = 26   # extra HUD height above the pill for the Bluetooth tag (BT target only)


OSD_EXCLUSIVE_ZONE = 0


LAYER_NAMESPACE = "capstan-osd"


# Logical icon names (THEMES.md). Event kind "prev" maps to "previous".
ICON_FOR_KIND = {
    "muted": "volume_mute",
    "play": "play",
    "pause": "pause",
    "next": "next",
    "prev": "previous",
    "stop": "stop",
    "headphones": "jack_3_5",
    "balanced": "jack_4_4",
    "bluetooth": "bluetooth",
    "unplugged": "jack_unplugged",
    "charger_in": "battery_charging",
    "charger_out": "battery",
    "volume": "volume",
    "gain": "volume",
}


def run_dir() -> Path:
    raw = _config.get("CAPSTAN_RUN_DIR")
    return Path(raw).expanduser() if raw else DEFAULT_RUN_DIR


def audio_path() -> Path:
    raw = _config.get("CAPSTAN_AUDIO_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / AUDIO_NAME


def event_path() -> Path:
    raw = _config.get("CAPSTAN_OSD_EVENT")
    return Path(raw).expanduser() if raw else run_dir() / EVENT_NAME


def hold_path() -> Path:
    raw = _config.get("CAPSTAN_HOLD_STATE")
    if raw:
        return Path(raw).expanduser()
    from capstan_ui.device import hold_path as device_hold_path
    path = device_hold_path()
    # Missing hold switch: a path that will not read as on/off.
    return Path(path) if path else Path("/run/capstan/no-hold-switch")


def reload_stamp_path() -> Path:
    raw = _config.get("CAPSTAN_THEME_RELOAD")
    if raw:
        return Path(raw).expanduser()
    fn = getattr(theme, "stamp_path", None) or getattr(theme, "reload_path", None)
    if callable(fn):
        try:
            return Path(fn())
        except Exception:
            pass
    return Path.home() / ".config" / "capstan" / "theme" / "reload"


def _bool(v: Any, default: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
    return default


def _int(v: Any, default: int = 0, lo: int | None = 0, hi: int | None = VOL_MAX) -> int:
    try:
        if isinstance(v, bool) or v is None:
            return default
        n = int(v)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def _opt_int(v: Any, lo: int, hi: int) -> int | None:
    """Clamped int, or None for null / missing / non-numeric."""
    if v is None or isinstance(v, bool):
        return None
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return None


def _str(v: Any, default: str = "") -> str:
    return default if v is None else str(v).strip()


# --- audio.json ---------------------------------------------------------------

@dataclass(frozen=True)
class AudioSnapshot:
    route: str = ""
    route_mode: str = ""
    jack_se: str = ""
    jack_btl: str = ""
    volume: int = 0
    user_volume: int = 0
    volume_cap: int = VOL_MAX
    muted: bool = False
    user_mute: bool = False
    analog_playback_mute: bool = False
    active: bool = True
    gain: str = "normal"  # normal | high; set only via capstan-audio-route
    usb_dac: Mapping[str, Any] | None = None
    # Bluetooth volume target (audio.json additions; all optional, older files lack them).
    volume_target: str = "wired"        # wired | bluetooth
    bt_volume: int | None = None        # 0..120; None = unknown
    bt_muted: bool = False
    bt_device: str = ""
    bt_name: str = ""
    # capstan-audio 0.1.0-9: while Bluetooth is MPD's output the top level (route "bluetooth", volume,
    # volume_cap, muted, user_mute) describes the headphone and the jack moves to this block.
    wired: Mapping[str, Any] | None = None

    @property
    def bt_route(self) -> bool:
        return self.route == "bluetooth"

    @property
    def bt_active(self) -> bool:
        """Bluetooth is what the user hears: route "bluetooth" (0.1.0-9), else the earlier
        volume_target keys with a known bt_volume. A null bt_volume falls back to wired."""
        return self.bt_route or (self.volume_target == "bluetooth" and self.bt_volume is not None)

    @property
    def display_volume(self) -> int:
        """The number the user set (the headphone's level when Bluetooth is active).
        Hardware volume is 0 when muted or idle."""
        if self.bt_route:
            return self.volume   # top level already is the headphone's (never add bt_volume on top)
        return int(self.bt_volume) if self.bt_active else self.user_volume

    @property
    def display_muted(self) -> bool:
        if self.bt_route:
            return self.user_mute
        return self.bt_muted if self.bt_active else self.user_mute

    @property
    def display_cap(self) -> int:
        return VOL_MAX if self.bt_active else self.volume_cap

    @property
    def wired_route(self) -> str:
        """The jack's route: the wired block while Bluetooth is the output, else the top level."""
        if self.bt_route and isinstance(self.wired, Mapping):
            return _str(self.wired.get("route")).lower()
        return "" if self.bt_route else self.route

    @property
    def bt_label(self) -> str:
        """Short tag for the OSD: the device name, else 'BT'; '' when wired."""
        return (self.bt_name or "BT") if self.bt_active else ""


def _gain(value: Any) -> str:
    raw = _str(value).lower()
    return raw if raw in {"normal", "high"} else "normal"


def parse_audio(data: Any) -> AudioSnapshot | None:
    """Return a snapshot, or None if `data` is not an object."""
    if not isinstance(data, Mapping):
        return None
    cap = _int(data.get("volume_cap"), VOL_MAX, 0, VOL_MAX)
    user = data.get("user_volume")
    hw = data.get("volume")
    user_volume = _int(user if user is not None else hw, 0, 0, VOL_MAX)
    volume = _int(hw if hw is not None else user, 0, 0, VOL_MAX)
    if _str(data.get("route")).lower() == "bluetooth" and hw is None:
        btv = _opt_int(data.get("bt_volume"), 0, VOL_MAX)
        if btv is not None:
            volume = btv   # null top-level volume: the earlier bt_volume key, never the jack's
    return AudioSnapshot(
        route=_str(data.get("route")).lower(),
        route_mode=_str(data.get("route_mode")).lower(),
        jack_se=_str(data.get("jack_se")),
        jack_btl=_str(data.get("jack_btl")),
        volume=volume,
        user_volume=user_volume,
        volume_cap=cap if cap > 0 else VOL_MAX,
        muted=_bool(data.get("muted"), False),
        user_mute=_bool(data.get("user_mute"), False),
        analog_playback_mute=_bool(data.get("analog_playback_mute"), False),
        active=_bool(data.get("active"), True),
        gain=_gain(data.get("gain")),
        usb_dac=data.get("usb_dac") if isinstance(data.get("usb_dac"), Mapping) else None,
        volume_target="bluetooth" if _str(data.get("volume_target")).lower() == "bluetooth" else "wired",
        bt_volume=_opt_int(data.get("bt_volume"), 0, VOL_MAX),
        bt_muted=_bool(data.get("bt_muted"), False),
        bt_device=_str(data.get("bt_device")),
        bt_name=_str(data.get("bt_name")),
        wired=data.get("wired") if isinstance(data.get("wired"), Mapping) else None,
    )


def load_audio(path: str | os.PathLike | None = None) -> AudioSnapshot | None:
    try:
        raw = Path(path or audio_path()).read_text(encoding="utf-8")
        return parse_audio(json.loads(raw))
    except (OSError, ValueError, UnicodeDecodeError, TypeError):
        return None


def audio_changes(old: AudioSnapshot, new: AudioSnapshot) -> frozenset[str]:
    """Reasons to show the OSD. Hardware-only `muted` is ignored."""
    reasons: set[str] = set()
    if old.bt_active or new.bt_active:
        # Bluetooth is the output: only the headphone's level / mute matter
        # (the jack's values move under "wired" without being heard).
        if (old.bt_active, old.display_volume) != (new.bt_active, new.display_volume):
            reasons.add("volume")
        if old.display_muted != new.display_muted:
            reasons.add("mute")
    else:
        if old.user_volume != new.user_volume or old.volume != new.volume:
            reasons.add("volume")
        if old.user_mute != new.user_mute:
            reasons.add("mute")
    if old.route != new.route or old.active != new.active:
        reasons.add("route")
    elif new.bt_route and old.wired_route != new.wired_route:
        reasons.add("jack")   # a cable plugged / unplugged while Bluetooth is the output
    if old.gain != new.gain:
        reasons.add("gain")
    return frozenset(reasons)


# --- osd.event (INPUT.md) -----------------------------------------------------

@dataclass(frozen=True)
class OsdEvent:
    seq: int
    ts: int  # unix time in milliseconds
    kind: str
    value: bool | str | None = None


def parse_event(data: Any) -> OsdEvent | None:
    """Parse one osd.event object.

    `value` is required for kind=hold (bool) and is the string "long"
    for kind=power (a power-key press of 1.5 s or more). Extra fields
    (for example `woke`, true if that press woke the screen) are ignored.
    """
    if not isinstance(data, Mapping):
        return None
    kind = _str(data.get("kind")).lower()
    if kind not in EVENT_KINDS:
        return None
    try:
        if "seq" not in data or "ts" not in data:
            return None
        seq = int(data["seq"])
        ts = int(data["ts"])
    except (TypeError, ValueError):
        return None
    if kind == "hold":
        value: bool | str | None = _bool(data.get("value"), False)
    elif kind == "power":
        raw = _str(data.get("value")).strip().lower()
        value = raw or "long"
    else:
        value = None
    return OsdEvent(seq=seq, ts=ts, kind=kind, value=value)


def is_power_long(ev: OsdEvent) -> bool:
    """True for a long press of the power key (osd.event kind=power, value=long)."""
    if ev.kind != "power":
        return False
    v = ev.value
    if v is None:
        return True
    return str(v).strip().lower() == "long"


def load_event(path: str | os.PathLike | None = None) -> OsdEvent | None:
    try:
        raw = Path(path or event_path()).read_text(encoding="utf-8")
        return parse_event(json.loads(raw))
    except (OSError, ValueError, UnicodeDecodeError, TypeError):
        return None


def event_is_fresh(ev: OsdEvent, now_s: float, last_seq: int | None) -> bool:
    """Ignore a repeated or backwards seq, and events older than STALE_AFTER_MS.

    seq is persisted in /var/lib/capstan/osd.seq and never goes backwards
    across capstan-input restarts, so anything at or below last_seq is a leftover
    or a replay. A stale leftover (for example a hold test event left in
    osd.event) must not flash at start.
    """
    if last_seq is not None and ev.seq <= last_seq:
        return False
    age_ms = now_s * 1000.0 - ev.ts
    return age_ms <= STALE_AFTER_MS


def read_hold(path: str | os.PathLike | None = None) -> bool | None:
    """Hold switch: 1 = hold on, 0 = hold off. None if the node is missing."""
    try:
        raw = Path(path or hold_path()).read_text(encoding="utf-8").strip().lower()
    except OSError:
        return None
    if raw in ("1", "on", "yes", "true"):
        return True
    if raw in ("0", "off", "no", "false"):
        return False
    return None


# --- view + controller --------------------------------------------------------

@dataclass(frozen=True)
class OsdView:
    kind: str
    volume: int = 0
    volume_cap: int = VOL_MAX
    hold_on: bool = False
    gain: str = "normal"
    bt: str = ""   # Bluetooth target tag (device name or "BT"); "" when wired
    codec: str = ""   # "LDAC", "aptX HD", ... from bluetooth.json; "" when unknown
    battery: int | None = None   # charger notices: battery percent for the fallback glyph
    charging: bool = False       # charger_in: the charger reports Charging (not Full / held)

    @property
    def label(self) -> str:
        if self.kind == "hold":
            return "hold on" if self.hold_on else "hold off"
        if self.kind == "unplugged":
            return "unplugged"
        if self.kind == "charger_in":
            return "charging" if self.charging else "plugged in"
        if self.kind == "charger_out":
            return "on battery"
        if self.kind == "volume":
            return str(self.volume)
        if self.kind == "gain":
            return f"gain {self.gain}" if self.gain else "gain"
        return {
            "muted": "muted",
            "play": "play",
            "pause": "pause",
            "next": "next",
            "prev": "prev",
            "stop": "stop",
            "headphones": route_label("se") or "",
            "balanced": route_label("btl") or "",
            "bluetooth": route_label("bluetooth", self.codec) or "",
        }.get(self.kind, self.kind)

    @property
    def icon_name(self) -> str:
        if self.kind == "hold":
            return "hold" if self.hold_on else "hold_off"
        if self.kind == "gain":
            return "volume_high" if self.gain == "high" else "volume"
        return ICON_FOR_KIND.get(self.kind, self.kind)


def current_codec(snap: AudioSnapshot) -> str:
    """Codec label from /run/capstan/bluetooth.json while Bluetooth is active, else ''."""
    if not snap.bt_active:
        return ""
    from .btstate import load_codec
    return load_codec()


def view_volume(snap: AudioSnapshot, codec: str | None = None) -> OsdView:
    return OsdView(
        kind="volume",
        volume=snap.display_volume,
        volume_cap=snap.display_cap,
        bt=snap.bt_label,
        codec=current_codec(snap) if codec is None else codec,
    )


def hide_after(view: OsdView | None) -> float:
    """Seconds a view stays up: charger notices are brief, the rest 1.2 s."""
    if view is not None and view.kind in CHARGER_KINDS:
        return CHARGER_HIDE_S
    return HIDE_AFTER_S


def is_volume_hud(view: OsdView | None) -> bool:
    """Volume and mute share the right-edge pill; other kinds keep the card."""
    return view is not None and view.kind in ("volume", "muted")


def view_from_audio(old: AudioSnapshot, new: AudioSnapshot) -> OsdView | None:
    """Pick the single replacement view for an audio.json change, or None."""
    reasons = audio_changes(old, new)
    if not reasons:
        return None
    if "route" in reasons and _jack_unplugged(old, new):
        return _unplugged_view(new)
    if not new.active and ("volume" in reasons or "route" in reasons):
        # No "plug in headphones" message: a volume change while unplugged
        # shows the normal volume view (unplugging itself is handled above).
        return view_volume(new) if "route" not in reasons else None
    if "mute" in reasons and new.display_muted:
        return OsdView(kind="muted", volume=new.display_volume, volume_cap=new.display_cap,
                       bt=new.bt_label, codec=current_codec(new))
    if "route" in reasons:
        label_kind = ROUTE_LABELS.get(new.route)
        if label_kind:
            return OsdView(kind=label_kind, volume=new.display_volume, volume_cap=new.display_cap,
                           bt=new.bt_label, codec=current_codec(new))
        return None
    if "jack" in reasons:
        if old.wired_route in JACK_ROUTES and new.wired_route not in JACK_ROUTES:
            return _unplugged_view(new)   # cable pulled while Bluetooth is the output
        label_kind = ROUTE_LABELS.get(new.wired_route)
        if label_kind and label_kind != "bluetooth":
            return OsdView(kind=label_kind, volume=new.display_volume, volume_cap=new.display_cap,
                           bt=new.bt_label, codec=current_codec(new))
        return None
    if "gain" in reasons:
        return OsdView(
            kind="gain",
            volume=new.display_volume,
            volume_cap=new.volume_cap,
            gain=new.gain,
        )
    if "volume" in reasons or "mute" in reasons:
        return view_volume(new)
    return None


def _jack_unplugged(old: AudioSnapshot, new: AudioSnapshot) -> bool:
    """A wired jack was the live route and now no output is: the cable came out.

    Switching to Bluetooth or a USB DAC is not an unplug."""
    was_jack = old.route in JACK_ROUTES and old.active
    now_jack = new.route in JACK_ROUTES and new.active
    if not was_jack or now_jack:
        return False
    return new.route in ("", "off", "none") or not new.active


def _unplugged_view(new: AudioSnapshot) -> OsdView:
    """Same card as the plug notice: jack icon (unplugged form) and a short label."""
    return OsdView(kind="unplugged", volume=new.display_volume, volume_cap=new.display_cap,
                   bt=new.bt_label, codec=current_codec(new))


@dataclass
class ChargerWatch:
    """Charger plug / unplug notice policy. Pure: time and screen state are passed in.

    observe() is called on every system.json change with the plug state. It
    returns the delay after which due() should be called, or None. due() is
    given the screen state read once, when the change settles, and when that
    state last changed (the screen file's mtime, None if unknown); it returns
    a brief notice view, or None. The rules:
      * the first observation only records the state (no notice at start);
      * a change must hold CHARGER_SETTLE_S; flipping back first cancels it
        (a flapping contact makes no notice and no flicker);
      * the screen must be on when the change settles, and must not have
        changed since the charger change began (SCREEN_CHANGE_GRACE_S before
        it included), so a charger change that coincides with a wake for some
        other reason (a headphone plug, a key) stays silent;
      * at most one notice per CHARGER_COOLDOWN_S.
    observe() also takes an optional screen_on for callers that have it
    already; False there silences the change too.
    Nothing here wakes the screen or writes anything.
    """

    settle_s: float = CHARGER_SETTLE_S
    cooldown_s: float = CHARGER_COOLDOWN_S
    state: bool | None = None
    pending: bool | None = None
    pending_since: float = 0.0
    pending_screen_on: bool = True
    last_notice: float | None = None

    def observe(self, plugged: bool, now: float, screen_on: bool | None = None) -> float | None:
        plugged = bool(plugged)
        if self.state is None:
            self.state = plugged
            return None
        if plugged == self.state:
            self.pending = None   # flapped back before settling
            return None
        if self.pending == plugged:
            self.pending_screen_on = self.pending_screen_on and screen_on is not False
            return max(0.0, self.settle_s - (now - self.pending_since))
        self.pending = plugged
        self.pending_since = now
        self.pending_screen_on = screen_on is not False
        return self.settle_s

    def due(self, now: float, screen_on: bool, *, screen_changed_at: float | None = None,
            charging: bool = False, battery: int | None = None) -> OsdView | None:
        if self.pending is None or now - self.pending_since < self.settle_s - 1e-3:
            return None
        plugged = self.pending
        self.state = plugged
        self.pending = None
        if not (self.pending_screen_on and screen_on):
            return None
        if screen_changed_at is not None and screen_changed_at > self.pending_since - SCREEN_CHANGE_GRACE_S:
            return None   # the screen came on with (or after) the charger change: a coincident wake
        if self.last_notice is not None and now - self.last_notice < self.cooldown_s:
            return None
        self.last_notice = now
        return OsdView(kind="charger_in" if plugged else "charger_out",
                       battery=battery, charging=bool(charging and plugged))


def should_hold(view: OsdView | None, screen_on: bool | None, have_probe: bool) -> bool:
    """Hold a headphone card for the screen? Only when the screen is not known
    to be on and some screen source exists. Other kinds are never held."""
    if view is None or view.kind not in HEADPHONE_KINDS:
        return False
    return screen_on is not True and have_probe


@dataclass
class ScreenWaitHold:
    """One held headphone card waiting for the screen. Pure: time and screen state passed in.

    start() holds a card (a newer one replaces the held one, keeping no part of
    the old wait). poll() returns "show" (screen reads on: show it now, the hide
    timer starts now), "drop" (HOLD_MAX_S passed since the event), "wait" or
    "idle" (nothing held)."""

    max_s: float = HOLD_MAX_S
    view: OsdView | None = None
    since: float = 0.0

    @property
    def held(self) -> bool:
        return self.view is not None

    def start(self, view: OsdView, now: float) -> None:
        self.view = view
        self.since = now

    def clear(self) -> None:
        self.view = None

    def poll(self, now: float, screen_on: bool | None) -> tuple[str, OsdView | None]:
        if self.view is None:
            return "idle", None
        if screen_on is True:
            view, self.view = self.view, None
            return "show", view
        if now - self.since >= self.max_s - 1e-3:
            self.view = None
            return "drop", None
        return "wait", None


def system_plugged(system: Mapping[str, Any] | None) -> bool:
    """Plug state from a parsed system.json: plugged, or charging (a charger that
    reports Charging is plugged even if an older capstan-sys left plugged out)."""
    src = system or {}
    return bool(src.get("plugged")) or bool(src.get("charging"))


def view_from_event(ev: OsdEvent, audio: AudioSnapshot | None) -> OsdView:
    """Map a transport event to its view.

    Play shows the normal play card whatever the route.
    """
    snap = audio
    vol = 0 if snap is None else snap.display_volume
    cap = VOL_MAX if snap is None else snap.display_cap
    if ev.kind == "hold":
        return OsdView(kind="hold", hold_on=bool(ev.value), volume=vol, volume_cap=cap)
    return OsdView(kind=ev.kind, volume=vol, volume_cap=cap)


class HideTimer:
    """Deadline clock for the hide-after-idle rule. `now` is injected."""

    def __init__(self, delay_s: float = HIDE_AFTER_S) -> None:
        self.delay_s = delay_s
        self.deadline: float | None = None

    def bump(self, now: float, delay_s: float | None = None) -> float:
        self.deadline = now + (self.delay_s if delay_s is None else delay_s)
        return self.deadline

    def expired(self, now: float) -> bool:
        return self.deadline is not None and now >= self.deadline

    def clear(self) -> None:
        self.deadline = None


@dataclass
class OsdController:
    """Pure state machine: parse, diff, show, hide. No GTK, no I/O."""

    timer: HideTimer = field(default_factory=HideTimer)
    visible: bool = False
    view: OsdView | None = None
    last_audio: AudioSnapshot | None = None
    last_seq: int | None = None
    hold_on: bool = False
    booted: bool = False

    def show(self, view: OsdView, now: float) -> OsdView:
        self.view = view
        self.visible = True
        self.timer.bump(now, hide_after(view))
        return view

    def hide(self) -> None:
        self.visible = False
        self.view = None
        self.timer.clear()

    def tick(self, now: float) -> bool:
        if self.visible and self.timer.expired(now):
            self.hide()
        return self.visible

    def bootstrap(
        self,
        audio: AudioSnapshot | None = None,
        hold: bool | None = None,
        event: OsdEvent | None = None,
    ) -> None:
        """First read: remember state, never show the OSD.

        A leftover osd.event (stale test hold, or a pre-reboot file) is
        recorded only so its seq is not replayed. capstan-input does not emit
        a hold event at startup; hold comes from sysfs and is not shown.
        """
        if audio is not None:
            self.last_audio = audio
        if hold is not None:
            self.hold_on = hold
        if event is not None:
            self.last_seq = event.seq
        self.booted = True

    def handle_audio(self, snap: AudioSnapshot | None, now: float) -> OsdView | None:
        if snap is None:
            return None
        if self.last_audio is None or not self.booted:
            self.last_audio = snap
            self.booted = True
            return None
        view = view_from_audio(self.last_audio, snap)
        self.last_audio = snap
        if view is None:
            return None
        return self.show(view, now)

    def handle_event(self, ev: OsdEvent | None, now: float) -> OsdView | None:
        if ev is None:
            return None
        if not event_is_fresh(ev, now, self.last_seq):
            return None
        self.last_seq = ev.seq
        if ev.kind == "hold":
            self.hold_on = bool(ev.value)
        if ev.kind == "power":
            # Chrome opens the power menu; do not flash a button OSD.
            if is_power_long(ev):
                return OsdView(kind="power")
            return None
        view = view_from_event(ev, self.last_audio)
        return self.show(view, now)
