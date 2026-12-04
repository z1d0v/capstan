"""Top status bar: clock, format, volume, hold, Wi-Fi, Bluetooth, battery.

Drawn in 60 design-px and placed as a top exclusive zone (about 60 px
physical / 38 logical on the AM2). No gold W. No headphone jack (route
stays on the shade and the route OSD). Volume is hidden when no
headphone cable is plugged in (route is none), except in USB DAC
gadget mode (volume keys still work) and USB DAC host mode with
hardware volume. 24-hour clock. No quality or format label (0.8.0):
the format slot is empty, except in USB DAC mode, where
it shows the incoming sample rate (gadget: "USB DAC · 96 kHz / 24 bit")
or the format sent to the external DAC (host: native DSD, DoP or PCM).

This module is pure for parsing, state and cairo drawing. The GTK window
lives in chrome.py.
"""
from __future__ import annotations

from capstan_ui.audio_route import route_is_off
from capstan_ui.usb_dac import (
    UsbDac,
    gadget_bar_format,
    host_format_label,
    parse_usb_dac,
    usb_dac_mode as parse_usb_dac_mode,
)

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

from capstan_ui import theme
from capstan_ui.style import SCREEN_W, draw_round_rect, set_source
from capstan_ui import icons as theme_icons
from capstan_ui.text import show_text, text_size, text_width

# --- status bar sizes: the one set of constants (design px) -----------------
# Text is the clock, format, volume, codec, USB tag and battery %. BAR_FONT
# None means the theme's body size (T.body: [layout] text_size + the pads
# bump + type_bump), the same size as the rest of the UI's text, so the
# bar follows a theme's text size: gold (medium + pads) 30, modern 26,
# Tokyo Night 24, toggle themes 20 (since capstan-shell 0.7.0-4; until
# 0.7.0-3 the bar stayed at small body 20 + type_offset, 24 in gold).
# Icon sizes are the icons' nominal sizes (their ink is measured by the
# status-bar size preview); they do not change with the text size.
BAR_H = 60
BAR_FONT: int | None = None
BAR_PAD = 16
JACK_SIZE = 22  # shade / OSD only; not drawn in the bar
BATT_SIZE = 22
HOLD_SIZE = 22
SPEAKER_SIZE = 22
RADIO_SIZE = 22
UNUSED_ARC_ALPHA = 0.28  # unused Wi-Fi arcs: 25–30% of the text colour
BAR_SMALL = 16  # unused by the bar (kept for old previews)


def bar_font() -> int:
    """Status-bar text size in design px: the theme's body size (T.body), read at
    draw time so a live theme switch is picked up like everywhere else."""
    if BAR_FONT is not None:
        return int(BAR_FONT)
    from capstan_ui.typography import DEFAULT_TYPE_SCALE
    try:
        from capstan_ui import theme as _th
        return int(_th.current().type_size("body"))
    except Exception:
        return int(DEFAULT_TYPE_SCALE["body"])


SWIPE_DOWN_PX = 36  # design px

# MPD "192000:24:2" or "dsd64:2"
_CODEC = {
    "flac": "FLAC",
    "wav": "WAV",
    "aiff": "AIFF",
    "aif": "AIFF",
    "mp3": "MP3",
    "m4a": "ALAC",
    "alac": "ALAC",
    "dsf": "DSD",
    "dff": "DSD",
    "ape": "APE",
    "ogg": "Ogg",
    "oga": "Ogg",
    "wv": "WavPack",
}


@dataclass
class BarState:
    clock: str = "00:00"
    format: str | None = None
    route: str = "none"  # se | btl | none
    volume: int = 0
    muted: bool = False
    hold: bool = False
    battery: int | None = 0
    charging: bool = False
    care: bool = False       # Battery Care setting is on (glyph left of the battery mark)
    # Wi-Fi: None/"off" hidden; "on" (dim outline); "connected" (bars 0–3 or full).
    wifi: str | None = None
    wifi_signal: int | None = None  # 0–3 when radio.json exposes it
    # Bluetooth: None/"off" hidden; "on" (dim); "connected" (full) if exposed.
    bluetooth: str | None = None
    usb_dac: UsbDac = field(default_factory=UsbDac)
    volume_bt: bool = False  # volume/muted above are the Bluetooth target's (route bluetooth / volume_target)
    bt_codec: str = ""       # "LDAC" ... from bluetooth.json while Bluetooth is the route; "" = icon only


@dataclass
class SwipeTracker:
    """Simple vertical swipe. No animation; we only care about the end."""

    start_x: float = 0.0
    start_y: float = 0.0
    last_x: float = 0.0
    last_y: float = 0.0
    active: bool = False
    threshold: float = SWIPE_DOWN_PX

    def start(self, x: float, y: float) -> None:
        self.start_x = self.last_x = x
        self.start_y = self.last_y = y
        self.active = True

    def move(self, x: float, y: float) -> None:
        if self.active:
            self.last_x = x
            self.last_y = y

    def end(self) -> str | None:
        if not self.active:
            return None
        self.active = False
        dy = self.last_y - self.start_y
        if dy >= self.threshold:
            return "down"
        if dy <= -self.threshold:
            return "up"
        return None


def clock_24h(now: datetime | None = None) -> str:
    t = now or datetime.now()
    return t.strftime("%H:%M")


def parse_mpd_audio(audio: str | None) -> dict[str, Any]:
    info: dict[str, Any] = {}
    raw = (audio or "").strip().lower()
    if not raw:
        return info
    parts = raw.split(":")
    first = parts[0]
    if first.startswith("dsd"):
        tag = first.upper()
        if tag == "DSD":
            tag = "DSD64"
        info["dsd"] = tag
        return info
    try:
        rate = int(first)
        if rate > 0:
            info["rate_hz"] = rate
    except ValueError:
        pass
    if len(parts) >= 2:
        try:
            depth = int(parts[1])
            if depth > 0:
                info["bit_depth"] = depth
        except ValueError:
            pass
    return info


def _clean_format_label(text: str | None) -> str:
    """Take the first mid-dot segment; drop a separator-only quality string."""
    raw = (text or "").strip()
    if not raw:
        return ""
    if "·" in raw:
        parts = [p.strip() for p in raw.split("·") if p.strip()]
        return parts[0] if parts else ""
    return raw


def _codec_label(file_format: str) -> str:
    raw = _clean_format_label(file_format)
    if not raw:
        return ""
    # "FLAC", "flac", ".flac", "audio/flac"
    key = raw.lower().removeprefix("audio/").removeprefix("x-").lstrip(".")
    if "/" in key:
        key = key.rsplit("/", 1)[-1]
    if key in _CODEC:
        return _CODEC[key]
    if raw.isupper() or raw[:1].isupper():
        return raw.split("/")[-1].split(":")[0]
    return raw.upper()


def format_when_playing(
    *,
    playing: bool,
    file_format: str = "",
    dsd: str = "",
    bit_depth: int = 0,
    sample_rate: int = 0,
    mpd_audio: str = "",
) -> str | None:
    """Status-bar format, e.g. 'FLAC 24/192' or 'DSD64'. None when not playing."""
    if not playing:
        return None
    parsed = parse_mpd_audio(mpd_audio) if mpd_audio else {}
    dsd_tag = dsd or parsed.get("dsd") or ""
    if dsd_tag:
        tag = _clean_format_label(str(dsd_tag))
        if tag.isdigit():
            tag = f"DSD{tag}"
        upper = tag.upper()
        if not upper.startswith("DSD"):
            upper = "DSD" + upper
        return upper
    rate = int(sample_rate or 0) or int(parsed.get("rate_hz") or 0)
    depth = int(bit_depth or 0) or int(parsed.get("bit_depth") or 0)
    kind = _codec_label(file_format)
    if kind == "DSD" and rate:
        # DSD64 = 2.8224 MHz
        mhz = rate / 44100
        n = int(round(mhz))
        return f"DSD{n}" if n else "DSD64"
    if kind and depth and rate:
        return f"{kind} {depth}/{max(1, rate // 1000)}"
    if kind and rate:
        return f"{kind} {rate // 1000}k"
    return kind or None


def route_kind(audio: Mapping[str, Any] | None) -> str:
    src = dict(audio or {})
    kind = str(src.get("route") or src.get("kind") or src.get("output") or "").strip().lower()
    # Canonical unplugged value is "off"; "none" is legacy / jack fields.
    # Map those before the usb_dac mode fallback, which must not win.
    if route_is_off(kind):
        return "none"
    if kind in {"se", "headphones", "headphone", "3.5", "3.5 se", "3.5 mm", "jack"}:
        return "se"
    if kind in {"btl", "balanced", "4.4", "4.4 btl", "4.4 mm", "4.4 mm balanced"}:
        return "btl"
    if kind == "bluetooth":
        return "bluetooth"   # capstan-audio 0.1.0-9: Bluetooth is MPD's output
    if kind in {"usb", "usb_dac", "usb-dac"}:
        return "usb"
    if kind in {"usb_gadget", "usb-gadget", "gadget"}:
        return "usb_gadget"
    # Host / gadget mode in usb_dac also implies the route when `route` is empty.
    dac_mode = parse_usb_dac_mode(src)
    if dac_mode == "host":
        return "usb"
    if dac_mode == "gadget":
        return "usb_gadget"
    active = src.get("active") or src.get("output")
    if isinstance(active, str):
        return route_kind({"route": active})
    if src.get("headphones"):
        return "se"
    if src.get("balanced"):
        return "btl"
    return "none"


def route_label(kind: str, codec: str = "") -> str | None:
    """Display name for a route id. Jack labels come from device.json outputs[].
    Bluetooth is "Bluetooth" plus the codec ("Bluetooth LDAC") when bluetooth.json names one."""
    if kind == "bluetooth":
        return f"Bluetooth {codec}".strip()
    from capstan_ui.device import output_label

    return output_label(kind)


def usb_dac_mode(audio: Mapping[str, Any] | None = None) -> str | None:
    """Return 'host' or 'gadget' from audio.json, or None when off/missing."""
    return parse_usb_dac_mode(audio)


def usb_dac_shows_volume(bar: BarState) -> bool:
    """Whether USB DAC mode keeps a volume number on the bar.

    Gadget: yes (volume keys keep working). Host: only when hw_volume
    is true. Host with hw_volume false or unknown hides the number
    (the USB tag still occupies the volume slot).
    """
    dac = bar.usb_dac
    if dac.mode == "gadget":
        return True
    return dac.mode == "host" and dac.hw_volume is True


def usb_tag_on_bar(bar: BarState) -> str | None:
    """Host mode puts a 'USB' tag in the volume slot."""
    return "USB" if bar.usb_dac.mode == "host" else None


def volume_on_bar(bar: BarState) -> bool:
    """Volume number appears when a headphone cable is in, or USB DAC says so.

    Uses BarState.route from route_kind() — se / btl / none for the
    jacks, usb / usb_gadget from audio.json. Hidden when the jack
    route is none, except in USB DAC gadget mode and host mode with
    hardware volume.
    """
    if getattr(bar, "volume_bt", False):
        return True   # Bluetooth is the volume target: number shown without a cable
    if usb_dac_shows_volume(bar):
        return True
    if usb_tag_on_bar(bar):
        return False
    if route_is_off(bar.route):
        return False
    return bar.route in {"se", "btl"}


def exclusive_zone_px(scale: float, bar_h: int = BAR_H) -> int:
    """Logical px reserved at the top: 60 design px x scale (38 at output scale 1.6, 30 at sway scale 2)."""
    s = scale if scale and scale > 0 else 1.0
    return max(1, int(round(bar_h * s)))



def _dbm_to_bars(dbm: float) -> int:
    """Map dBm to 0–3 bars for the status-bar Wi-Fi mark."""
    if dbm >= -50:
        return 3
    if dbm >= -60:
        return 2
    if dbm >= -70:
        return 1
    return 0


def _bars_0_3(value: object) -> int | None:
    try:
        n = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if n <= -20:
        return _dbm_to_bars(n)
    n = round(n)
    if 0 <= n <= 3:
        return n
    if n == 4:
        return 3
    return None


def wifi_signal_from(wifi: Mapping[str, Any] | None) -> int | None:
    """0–3 from radio.json if a signal field is present, else None (full)."""
    src = dict(wifi or {})
    for key in ("signal", "signal_level", "bars", "quality"):
        if key in src and src[key] is not None:
            bars = _bars_0_3(src[key])
            if bars is not None:
                return bars
    for key in ("signal_dbm", "rssi"):
        if key in src and src[key] is not None:
            try:
                return _dbm_to_bars(float(src[key]))
            except (TypeError, ValueError):
                pass
    for nest in ("link", "connection", "current", "assoc"):
        block = src.get(nest)
        if isinstance(block, dict):
            bars = wifi_signal_from(block)
            if bars is not None:
                return bars
    return None


def _truthy(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off", "none"}
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) > 0
    return bool(value)


def parse_wifi(wifi: Mapping[str, Any] | None) -> tuple[str | None, int | None]:
    """Return (state, signal) for the bar. Hidden when off or missing."""
    src = dict(wifi or {})
    state = str(src.get("state") or "").strip().lower()
    if state in {"", "off"}:
        return None, None
    if state == "connected":
        return "connected", wifi_signal_from(src)
    # "on", "partial", or any other non-off state: radio is up, not associated.
    return "on", None


def parse_bluetooth(bt: Mapping[str, Any] | None) -> str | None:
    """Hidden when off; 'connected' only when radio.json exposes it."""
    src = dict(bt or {})
    state = str(src.get("state") or "").strip().lower()
    if state in {"connected"}:
        return "connected"
    connected = src.get("connected")
    if connected is not None and not isinstance(connected, (list, tuple, dict)) and _truthy(connected):
        return "connected"
    try:
        if int(src.get("connected_count") or 0) > 0:
            return "connected"
    except (TypeError, ValueError):
        pass
    for key in ("connected_devices", "devices", "connections"):
        block = src.get(key)
        if isinstance(block, list) and any(
            (isinstance(item, dict) and _truthy(item.get("connected", True)))
            or (not isinstance(item, dict) and _truthy(item))
            for item in block
        ):
            # A bare list of devices is only treated as connected when the
            # key name already says so, or an item is marked connected.
            if key == "devices":
                if any(isinstance(item, dict) and _truthy(item.get("connected")) for item in block):
                    return "connected"
            else:
                return "connected"
    if state in {"", "off"}:
        return None
    # "on", "ready", "partial": adapter is up, no connected field.
    return "on"


def radio_from_json(raw: Mapping[str, Any] | None) -> tuple[str | None, int | None, str | None]:
    """Parse a radio.json object into (wifi, wifi_signal, bluetooth) bar fields.

    A radio the device.json radios object does not list is omitted, even
    if radio.json still has leftover state.
    """
    from capstan_ui.device import has_radio

    src = dict(raw or {})
    wifi, signal = parse_wifi(src.get("wifi") if isinstance(src.get("wifi"), Mapping) else {})
    bluetooth = parse_bluetooth(src.get("bluetooth") if isinstance(src.get("bluetooth"), Mapping) else {})
    if not has_radio("wifi"):
        wifi, signal = None, None
    if not has_radio("bluetooth"):
        bluetooth = None
    return wifi, signal, bluetooth


def bar_format_label(dac: UsbDac) -> str | None:
    """The bar's format slot: only in USB DAC mode (gadget: the incoming sample
    rate; host: what goes to the external DAC). None otherwise."""
    if dac.mode == "gadget":
        return gadget_bar_format(dac)
    if dac.mode == "host":
        return host_format_label(dac, fallback=None)
    return None


def bar_state_from(
    *,
    now: datetime | None = None,
    playing: bool = False,
    file_format: str = "",
    dsd: str = "",
    bit_depth: int = 0,
    sample_rate: int = 0,
    mpd_audio: str = "",
    audio: Mapping[str, Any] | None = None,
    hold: bool = False,
    battery_pct: int | None = None,
    charging: bool = False,
    radio: Mapping[str, Any] | None = None,
    care: bool = False,
) -> BarState:
    src = dict(audio or {})
    try:
        volume = int(src.get("volume") if src.get("volume") is not None else src.get("vol") or 0)
    except (TypeError, ValueError):
        volume = 0
    muted = bool(src.get("muted") or src.get("mute"))
    volume_bt = str(src.get("volume_target") or "").lower() == "bluetooth"
    btv = src.get("bt_volume")
    if route_kind(src) == "bluetooth":
        volume_bt = True      # 0.1.0-9: the top-level volume / muted already are the headphone's
    elif volume_bt and "bt_volume" in src:      # raw audio.json (chrome passes resolved values without bt_volume)
        if isinstance(btv, (int, float)) and not isinstance(btv, bool):
            volume, muted = max(0, min(120, int(round(btv)))), bool(src.get("bt_muted"))
        else:
            volume_bt = False                 # null level: fall back to the wired number
    wifi, wifi_signal, bluetooth = radio_from_json(radio)
    dac = parse_usb_dac(src)
    # The bar shows no track quality or format (0.8.0). The playing
    # arguments are still accepted (callers pass them) but no longer shown;
    # format_when_playing() stays for other callers. USB DAC keeps its label.
    fmt = bar_format_label(dac)
    return BarState(
        clock=clock_24h(now),
        format=fmt,
        route=route_kind(src),
        volume=volume,
        muted=muted,
        hold=bool(hold),
        battery=battery_pct,
        charging=bool(charging),
        care=bool(care),
        wifi=wifi,
        wifi_signal=wifi_signal,
        bluetooth=bluetooth,
        usb_dac=parse_usb_dac(src),
        volume_bt=volume_bt,
        bt_codec=str(src.get("bt_codec") or "") if volume_bt or route_kind(src) == "bluetooth" else "",
    )


# --- drawing (design px, 720 x 60) -------------------------------------------

def _C(role: str):
    return theme.current().color(role)


def _has_metric(name: str) -> bool:
    try:
        theme.current().metric(name)
        return True
    except Exception:
        return False


_METRIC_FALLBACK = {"radius_small": 2.0, "border_thin": 1.0, "border": 2.0, "radius": 12.0}


def _metric(name: str, fallback: float | None = None) -> float:
    try:
        return float(theme.current().metric(name))
    except Exception:
        if fallback is None:
            return _METRIC_FALLBACK.get(name, 1.0)
        return fallback


def _stroke(cr, width: float) -> None:
    cr.set_line_width(width)
    cr.set_line_cap(1)
    cr.set_line_join(1)


def _show(cr, x, y, text, size, color, bold=False) -> tuple[float, float]:
    set_source(cr, color)
    return show_text(cr, x, y, text, size, bold=bold)


def _center_y(h: float, font: int, bold: bool = False) -> float:
    _w, th = text_size("Ag", font, bold=bold)
    return (h - th) / 2


def draw_padlock(cr, cx: float, cy: float, size: float, fill) -> None:
    cr.new_path()
    body_w = size * 0.56
    body_h = size * 0.50
    top = cy - size / 2
    body_y0 = top + size * 0.40
    body_x0 = cx - body_w / 2
    from capstan_ui.theme import current as _theme_now
    corner = min(float(_theme_now().metric("radius_small")), body_h * 0.14)
    shackle_r = body_w * 0.26
    arc_cy = body_y0 - size * 0.12
    set_source(cr, fill)
    try:
        thin = theme.current().metric("border_thin") if _has_metric("border_thin") else 1.5
    except Exception:
        thin = 1.5
    _stroke(cr, max(1.2, thin))
    cr.arc(cx, arc_cy, shackle_r, math.pi, 0)
    cr.stroke()
    cr.move_to(cx - shackle_r, arc_cy)
    cr.line_to(cx - shackle_r, body_y0)
    cr.stroke()
    cr.move_to(cx + shackle_r, arc_cy)
    cr.line_to(cx + shackle_r, body_y0)
    cr.stroke()
    draw_round_rect(cr, body_x0, body_y0, body_w, body_h, corner)
    cr.stroke()


def draw_battery(cr, cx: float, cy: float, size: float, pct: int, charging: bool, ink, accent) -> None:
    cr.new_path()
    w, h = size * 0.72, size * 0.44
    x, y = cx - w / 2, cy - h / 2
    nub = size * 0.10
    set_source(cr, ink)
    _stroke(cr, 1.6)
    cell_r = _metric("radius_small")
    draw_round_rect(cr, x, y, w, h, cell_r)
    cr.stroke()
    cr.rectangle(x + w, cy - h * 0.22, nub, h * 0.44)
    cr.fill()
    inner = 2.0
    fill_w = max(0.0, (w - inner * 2) * max(0, min(100, pct)) / 100.0)
    if fill_w > 0:
        set_source(cr, accent if charging or pct <= 15 else ink)
        cr.rectangle(x + inner, y + inner, fill_w, h - inner * 2)
        cr.fill()
    if charging:
        set_source(cr, accent)
        s = size * 0.34
        bx, by = x - s * 0.95, cy
        cr.move_to(bx + s * 0.15, by - s * 0.85)
        cr.line_to(bx - s * 0.20, by + s * 0.02)
        cr.line_to(bx + s * 0.05, by + s * 0.02)
        cr.line_to(bx - s * 0.15, by + s * 0.85)
        cr.line_to(bx + s * 0.20, by - s * 0.02)
        cr.line_to(bx - s * 0.05, by - s * 0.02)
        cr.close_path()
        cr.fill()


def draw_jack(cr, cx: float, cy: float, size: float, ink, plugged: bool) -> None:
    cr.new_path()
    set_source(cr, ink)
    _stroke(cr, 1.6)
    s = size * 0.50
    cr.rectangle(cx - s * 0.85, cy - s * 0.28, s * 0.70, s * 0.56)
    cr.stroke()
    cr.move_to(cx - s * 0.15, cy)
    cr.line_to(cx + s * 0.55, cy)
    cr.stroke()
    if plugged:
        cr.arc(cx + s * 0.70, cy, s * 0.16, 0, 2 * math.pi)
        cr.fill()
    else:
        cr.arc(cx + s * 0.70, cy, s * 0.16, 0, 2 * math.pi)
        cr.stroke()


def draw_speaker(cr, cx: float, cy: float, size: float, ink) -> None:
    cr.new_path()
    set_source(cr, ink)
    s = size * 0.50
    cr.rectangle(cx - s * 0.70, cy - s * 0.28, s * 0.40, s * 0.56)
    cr.fill()
    cr.move_to(cx - s * 0.30, cy - s * 0.28)
    cr.line_to(cx + s * 0.15, cy - s * 0.70)
    cr.line_to(cx + s * 0.15, cy + s * 0.70)
    cr.line_to(cx - s * 0.30, cy + s * 0.28)
    cr.close_path()
    cr.fill()
    _stroke(cr, 1.3)
    cr.arc(cx + s * 0.10, cy, s * 0.55, -0.7, 0.7)
    cr.stroke()





def _radio_stroke(size: float) -> float:
    """Theme status icons are 24×24 with stroke 1.7; scale that to `size`."""
    return max(1.2, 1.7 * float(size) / 24.0)


def _wifi_geometry(size: float) -> tuple[float, tuple[float, float, float], float, float, float]:
    """Dot radius, arc radii, and ink width/height so the fan fills `size`."""
    import math

    stroke = _radio_stroke(size)
    dot_r = max(1.2, size * 0.08)
    # Top of the outer arc sits just inside the box; the dot sits on the baseline.
    r3 = max(stroke * 3, size * 0.72)
    radii = (r3 * 0.36, r3 * 0.66, r3)
    half = r3 * math.sin(math.radians(45))
    width = 2 * half + stroke
    height = r3 + dot_r + stroke
    return dot_r, radii, width, height, stroke


def radio_ink_width(name: str, size: float) -> float:
    """Painted width of a cairo radio mark (no theme file)."""
    if name.startswith("wifi"):
        return _wifi_geometry(size)[2]
    if name.startswith("bluetooth"):
        return _bluetooth_geometry(size)[1]
    return float(size)


def draw_wifi(
    cr,
    cx: float,
    cy: float,
    size: float,
    ink,
    dim=None,
    *,
    level: int | None = 3,
    outline: bool = False,
) -> None:
    """Wi-Fi fan: three arcs and a base dot, matching bar stroke weight.

    outline=True is 'on but not connected' (all dim strokes, hollow
    dot). Connected draws arcs 1..level in full `ink` and unused arcs
    at UNUSED_ARC_ALPHA of the same colour (level None is full). The
    fan fills the nominal icon size so it matches the other bar marks.
    """
    import math

    cr.new_path()
    dot_r, radii, _w, height, stroke = _wifi_geometry(size)
    # Vertically centre the ink in the slot.
    oy = cy + height / 2 - dot_r
    ox = cx
    a0, a1 = math.radians(225), math.radians(315)
    if outline:
        set_source(cr, dim if dim is not None else ink)
        _stroke(cr, stroke)
        for r in radii:
            cr.new_path()
            cr.arc(ox, oy, r, a0, a1)
            cr.stroke()
        cr.new_path()
        cr.arc(ox, oy, dot_r, 0, 2 * math.pi)
        cr.stroke()
        return
    shown = 3 if level is None else max(0, min(3, int(level)))
    set_source(cr, ink, UNUSED_ARC_ALPHA)
    _stroke(cr, stroke)
    for i, r in enumerate(radii):
        if i >= shown:
            cr.new_path()
            cr.arc(ox, oy, r, a0, a1)
            cr.stroke()
    set_source(cr, ink)
    _stroke(cr, stroke)
    for i, r in enumerate(radii):
        if i < shown:
            cr.new_path()
            cr.arc(ox, oy, r, a0, a1)
            cr.stroke()
    cr.new_path()
    cr.arc(ox, oy, dot_r, 0, 2 * math.pi)
    cr.fill()


def _bluetooth_geometry(size: float) -> tuple[float, float, float]:
    """Uniform scale, ink width and stroke so the rune matches the Wi-Fi fan.

    Vertices live on a 24×24 grid (Material-style outline): stem at x=12,
    y=3..21, left/right at x=7.05 and 16.95 (width/height = 0.55). The
    grid is scaled uniformly to the Wi-Fi ink height, not squashed.
    """
    _dot, _r, _ww, height, stroke = _wifi_geometry(size)
    # y=3..21 leaves room in the 24-box for the stroke and mitered tips.
    return height / 24.0, 9.9 * (height / 24.0) + stroke, stroke


def _bluetooth_points(cx: float, cy: float, size: float):
    """Stem, arrowheads and crossing diagonals in canvas coordinates."""
    scale, _width, stroke = _bluetooth_geometry(size)

    def pt(x: float, y: float) -> tuple[float, float]:
        return (cx + (x - 12.0) * scale, cy + (y - 12.0) * scale)

    # 24×24 grid, official-like proportions (width/height ≈ 0.55).
    # Stem (12, 3)–(12, 21); right arrowheads at (16.95, 7.5) and
    # (16.95, 16.5); left diagonal ends at (7.05, 7.5) and (7.05, 16.5).
    return {
        "stem_top": pt(12.0, 3.0),
        "stem_bot": pt(12.0, 21.0),
        "right_top": pt(16.95, 7.5),
        "right_bot": pt(16.95, 16.5),
        "left_top": pt(7.05, 7.5),
        "left_bot": pt(7.05, 16.5),
        "stroke": stroke,
    }


def draw_bluetooth(cr, cx: float, cy: float, size: float, ink) -> None:
    """Standard Bluetooth rune, same stroke and ink height as the Wi-Fi fan.

    A vertical stem, top-right and bottom-right arrowheads meeting the
    stem, and the two diagonals from the upper-left and lower-left that
    cross the stem at the middle. Open strokes, miter joins so the
    arrowheads stay sharp at 22 px.
    """
    pts = _bluetooth_points(cx, cy, size)
    cr.new_path()
    set_source(cr, ink)
    cr.set_line_width(pts["stroke"])
    cr.set_line_cap(1)   # round caps on the open left ends
    cr.set_line_join(0)  # miter: sharp official arrowheads
    cr.set_miter_limit(8.0)
    # One open path: left-top → right-bot → stem-bot → stem-top →
    # right-top → left-bot. That is the stem, both arrowheads, and
    # both crossing diagonals.
    cr.move_to(*pts["left_top"])
    cr.line_to(*pts["right_bot"])
    cr.line_to(*pts["stem_bot"])
    cr.line_to(*pts["stem_top"])
    cr.line_to(*pts["right_top"])
    cr.line_to(*pts["left_bot"])
    cr.stroke()


def wifi_icon_name(bar: BarState) -> str | None:
    if not bar.wifi or bar.wifi == "off":
        return None
    if bar.wifi == "on":
        return "wifi_on"
    if bar.wifi_signal is None:
        return "wifi_3"
    return f"wifi_{max(0, min(3, int(bar.wifi_signal)))}"


def bluetooth_icon_name(bar: BarState) -> str | None:
    if not bar.bluetooth or bar.bluetooth == "off":
        return None
    if bar.bluetooth == "connected":
        return "bluetooth_connected"
    return "bluetooth_on"


def battery_icon_name(bar: BarState) -> str:
    if bar.charging:
        return "battery_charging"
    if bar.battery is not None and int(bar.battery) >= 95:
        return "battery_full"
    if bar.battery is not None and int(bar.battery) <= 15:
        return "battery_low"
    return "battery"


def _icon_width(name: str, size: float, fit: str) -> float:
    """Real painted ink width (fit=row marks can be up to 2*size wide)."""
    if name.startswith("wifi") or name.startswith("bluetooth"):
        # These marks are cairo-drawn (no theme file yet); use the ink size.
        return radio_ink_width(name, size)
    return float(theme_icons.painted_size(name, size, fit=fit)[0])


@dataclass(frozen=True)
class BarSlot:
    """One icon or label in the status-bar right cluster, x is the left edge."""

    name: str
    kind: str
    x: float
    w: float
    icon: str | None = None
    fit: str | None = None
    size: float | None = None
    text: str | None = None


def status_bar_slots(
    bar: BarState,
    width: float,
    route_lab: str | None,
    vol: str | None,
) -> list[BarSlot]:
    """Lay out the right cluster, reserving painted icon width plus gap tokens.

    Icon-to-text uses space_s (~8 px); groups are separated by space_m (~16 px).
    """
    from capstan_ui.style import SPACE_M, SPACE_S

    right = float(width) - float(BAR_PAD)
    slots: list[BarSlot] = []

    def place(name: str, kind: str, w: float, **kw) -> None:
        nonlocal right
        right -= w
        slots.append(BarSlot(name=name, kind=kind, x=right, w=w, **kw))

    if bar.battery is not None:
        pct = f"{int(bar.battery)}%"
        bname = battery_icon_name(bar)
        bw = _icon_width(bname, BATT_SIZE, "row")
        place("battery_pct", "text", text_width(pct, bar_font()), text=pct)
        right -= float(SPACE_S)
        place("battery", "icon", bw, icon=bname, fit="row", size=BATT_SIZE)
        if bar.care:
            from capstan_ui import batterycare
            right -= float(SPACE_S)
            place("battery_care", "icon", batterycare.glyph_size(BATT_SIZE)[0], icon="battery_care",
                  fit="row", size=BATT_SIZE)
        right -= float(SPACE_M)
    # Radio pair, left to right: Wi-Fi, Bluetooth, then battery.
    # SPACE_S between the two radios; SPACE_M to neighbouring groups.
    # route_lab is accepted for call-site compatibility and ignored.
    bt_name = bluetooth_icon_name(bar)
    wf_name = wifi_icon_name(bar)
    if bt_name:
        tw = _icon_width(bt_name, RADIO_SIZE, "row")
        place("bluetooth", "icon", tw, icon=bt_name, fit="row", size=RADIO_SIZE)
        right -= float(SPACE_S if wf_name else SPACE_M)
    if wf_name:
        ww = _icon_width(wf_name, RADIO_SIZE, "row")
        place("wifi", "icon", ww, icon=wf_name, fit="row", size=RADIO_SIZE)
        right -= float(SPACE_M)
    if bar.hold:
        hw = _icon_width("hold", HOLD_SIZE, "row")
        place("hold", "icon", hw, icon="hold", fit="row", size=HOLD_SIZE)
        right -= float(SPACE_M)
    # Volume is omitted entirely when unplugged (route is none) so the
    # cluster reflows with no leftover gap. When plugged in, a None vol
    # still leaves the speaker (crowded-bar drop of the number only).
    # Host USB DAC puts a 'USB' tag in this slot; the number stays only
    # when hw_volume is true.
    tag = usb_tag_on_bar(bar)
    show_vol = volume_on_bar(bar)
    if tag or show_vol:
        if show_vol and vol is not None and bar.route == "bluetooth" and bar.bt_codec:
            place("codec", "text", text_width(bar.bt_codec, bar_font()), text=bar.bt_codec)
            right -= float(SPACE_S)
        if show_vol and vol is not None:
            place("volume", "text", text_width(vol, bar_font()), text=vol)
            right -= float(SPACE_S)
        if tag:
            place("usb", "text", text_width(tag, bar_font()), text=tag)
            right -= float(SPACE_M)
        else:
            vname = "volume_mute" if bar.muted else "volume"
            sw = _icon_width(vname, SPEAKER_SIZE, "row")
            place("volume_icon", "icon", sw, icon=vname, fit="row", size=SPEAKER_SIZE)
            right -= float(SPACE_M)
    return slots



_VOLUME_ROUTE_FIELDS = ("route", "volume", "muted", "usb_dac", "volume_bt", "bt_codec")
_VOLUME_ROUTE_SLOTS = {"volume", "volume_icon", "usb", "codec"}


def volume_route_damage_area(
    prev: BarState,
    new: BarState,
    width: float = SCREEN_W,
) -> tuple[float, float, float, float] | None:
    """Design-px rect covering the volume/route/USB cluster, or None.

    None means the caller should repaint the whole bar (the change is not
    limited to those elements, or neither state shows a volume slot).
    """
    from dataclasses import fields as _fields

    changed = [f.name for f in _fields(BarState) if getattr(prev, f.name) != getattr(new, f.name)]
    if not changed or any(name not in _VOLUME_ROUTE_FIELDS for name in changed):
        return None

    def cluster(bar: BarState) -> tuple[float, float, float, float] | None:
        _fmt, route_lab, vol = pack_status_bar(bar, width)
        slots = status_bar_slots(bar, width, route_lab, vol)
        xs = [s.x for s in slots if s.name in _VOLUME_ROUTE_SLOTS]
        if not xs:
            return None
        left = min(xs)
        return (left, 0.0, float(width) - left, float(BAR_H))

    boxes = [b for b in (cluster(prev), cluster(new)) if b is not None]
    if not boxes:
        return None
    left = min(b[0] for b in boxes)
    return (left, 0.0, float(width) - left, float(BAR_H))


def right_cluster_width(bar: BarState, route_lab: str | None, vol: str | None, width: float = SCREEN_W) -> float:
    """Width of the right cluster including the trailing bar pad."""
    slots = status_bar_slots(bar, width, route_lab, vol)
    if not slots:
        return float(BAR_PAD)
    leftmost = min(s.x for s in slots)
    return float(width) - leftmost


def pack_status_bar(bar: BarState, width: float = SCREEN_W) -> tuple[str | None, str | None, str | None]:
    """Choose format and volume text that fit beside the clock.

    The status bar never shows a route label or a headphone jack.
    Volume (icon and number) is omitted when no headphone cable is
    plugged in, except in USB DAC gadget mode and host mode with
    hardware volume. A host USB tag in the volume slot is never
    dropped. Lowest-priority tags are shortened or dropped first:
    format, then the volume number (speaker or USB tag stays, if
    shown). Clock, battery, hold, a plugged-in volume icon, the USB
    tag and the radio icons are never dropped. The second tuple
    element is always None; route_label() remains for the shade and
    the route OSD.
    """
    from capstan_ui.style import SPACE_M, SPACE_S, shorten_no_ellipsis

    clock_w = text_width(bar.clock or "", bar_font())
    vol: str | None
    if volume_on_bar(bar):
        vol = "—" if bar.muted else str(int(bar.volume))
    else:
        vol = None
    route = None
    # Gadget (and host USB) labels may include a mid-dot; do not strip them.
    if bar.usb_dac.mode in {"gadget", "host"} and (bar.format or "").strip():
        fmt: str | None = (bar.format or "").strip() or None
    else:
        fmt = _clean_format_label(bar.format or "") or None

    def right_w(route_lab: str | None, vol_s: str | None) -> float:
        return right_cluster_width(bar, route_lab, vol_s, width)

    def left_w(fmt_s: str | None) -> float:
        used = float(BAR_PAD) + clock_w
        if fmt_s:
            used += SPACE_M + text_width(fmt_s, bar_font())
        return used

    def fits(fmt_s: str | None, route_lab: str | None, vol_s: str | None) -> bool:
        return width - left_w(fmt_s) - right_w(route_lab, vol_s) >= SPACE_S

    if fmt and not fits(fmt, route, vol):
        budget = width - left_w(None) - right_w(route, vol) - SPACE_S - SPACE_M
        fmt = shorten_no_ellipsis(fmt, lambda s: text_width(s, bar_font()), max(0.0, budget)) or None
        if fmt and not fits(fmt, route, vol):
            fmt = None
    if not fits(fmt, route, vol):
        vol = None
    return fmt, route, vol


def draw_status_bar(cr, bar: BarState, y: float = 0.0, width: float = SCREEN_W) -> None:
    """Draw the bar in design px. No gold W."""
    accent, text, dim, bg = _C("accent"), _C("text"), _C("text_dim"), _C("bg")
    cr.save()
    cr.translate(0, y)
    set_source(cr, bg)
    cr.rectangle(0, 0, width, BAR_H)
    cr.fill()
    set_source(cr, _C("frame"), 0.55)
    cr.set_line_width(_metric("border_thin"))
    cr.move_to(0, BAR_H - 0.5)
    cr.line_to(width, BAR_H - 0.5)
    cr.stroke()

    ty = _center_y(BAR_H, bar_font())
    fmt, route_lab, vol = pack_status_bar(bar, width)
    x = BAR_PAD
    _show(cr, x, ty, bar.clock, bar_font(), text, bold=False)
    x += text_width(bar.clock, bar_font()) + 16
    if fmt:
        _show(cr, x, ty, fmt, bar_font(), text, bold=False)

    # Right cluster, right-to-left: battery, Bluetooth, Wi-Fi, hold,
    # volume. No W, no jack. Each icon reserves painted_size() plus
    # space_s to its label and space_m to the next group.
    slots = status_bar_slots(bar, width, route_lab, vol)
    for slot in slots:
        if slot.kind == "text":
            color = dim if slot.name in ("volume", "codec") and bar.muted else text
            _show(cr, slot.x, ty, slot.text or "", bar_font(), color)
            continue
        cx = slot.x + slot.w / 2
        cy = BAR_H / 2
        name = slot.icon or slot.name
        size = float(slot.size or BATT_SIZE)
        fit = slot.fit or "row"
        if name.startswith("battery") and name != "battery_care":
            ink = accent if bar.charging else text
            if not theme_icons.paint(cr, name, cx, cy, size, ink, fit=fit):
                draw_battery(cr, cx, cy, size, int(bar.battery or 0), bar.charging, text, accent)
        elif name == "battery_care":
            from capstan_ui import batterycare
            batterycare.paint_glyph(cr, cx, cy, size, text)
        elif name == "hold":
            if not theme_icons.paint(cr, "hold", cx, cy, size, accent, fit=fit):
                draw_padlock(cr, cx, cy, size, accent)
        elif name in ("volume", "volume_mute"):
            ink = dim if bar.muted else text
            if not theme_icons.paint(cr, name, cx, cy, size, ink, fit=fit):
                draw_speaker(cr, cx, cy, size, ink)
        elif name.startswith("wifi"):
            if name == "wifi_on":
                draw_wifi(cr, cx, cy, size, dim, dim, outline=True)
            else:
                level = 3
                if name[-1].isdigit():
                    level = int(name[-1])
                draw_wifi(cr, cx, cy, size, text, dim, level=level, outline=False)
        elif name.startswith("bluetooth"):
            ink = text if name == "bluetooth_connected" else dim
            if not theme_icons.paint(cr, name, cx, cy, size, ink, fit=fit):
                draw_bluetooth(cr, cx, cy, size, ink)
    cr.restore()
