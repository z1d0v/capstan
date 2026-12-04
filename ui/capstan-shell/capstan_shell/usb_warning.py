"""One-time 'fixed full output' warning for a USB DAC without volume.

Remembered per device name in UI settings (~/.config/capstan-shell/usb.json,
CAPSTAN_USB_PREFS overrides), never in audio.json. Pure helpers plus a
cairo card; the shell presents the card from an audio.json file watch,
not from the draw path of the status bar.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from capstan_ui import config as _config

FILE_NAME = "usb.json"


def prefs_path() -> Path:
    override = (_config.get("CAPSTAN_USB_PREFS") or "").strip()
    if override:
        return Path(os.path.expanduser(override))
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "capstan-shell" / FILE_NAME


def _device_key(name: str | None) -> str:
    raw = (name or "").strip()
    return raw or "unknown"


def load(path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else prefs_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        data = {}
    warned = data.get("fixed_output_warned") if isinstance(data, dict) else None
    names = [str(n) for n in warned] if isinstance(warned, list) else []
    return {"fixed_output_warned": names}


def save(prefs: dict[str, Any], path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else prefs_path()
    names = []
    raw = (prefs or {}).get("fixed_output_warned")
    if isinstance(raw, list):
        for n in raw:
            key = _device_key(str(n))
            if key not in names:
                names.append(key)
    clean = {"fixed_output_warned": names}
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return clean


def already_warned(device: str | None, path: str | os.PathLike | None = None) -> bool:
    return _device_key(device) in load(path)["fixed_output_warned"]


def mark_warned(device: str | None, path: str | os.PathLike | None = None) -> dict[str, Any]:
    prefs = load(path)
    key = _device_key(device)
    if key not in prefs["fixed_output_warned"]:
        prefs["fixed_output_warned"].append(key)
    return save(prefs, path)


def should_warn(dac: Any, path: str | os.PathLike | None = None) -> bool:
    """True when host mode has hw_volume explicitly false and this device is new."""
    mode = getattr(dac, "mode", None)
    hw = getattr(dac, "hw_volume", None)
    device = getattr(dac, "device", "")
    if mode != "host" or hw is not False:
        return False
    return not already_warned(device, path)


# --- card layout (design px, 720×1280) --------------------------------------

CARD_W = 560
CARD_H = 280
OK_W = 160
OK_H = 52


def _screen_size(width: float | None, height: float | None) -> tuple[float, float]:
    from capstan_ui import style
    return (
        float(style.SCREEN_W if width is None else width),
        float(style.SCREEN_H if height is None else height),
    )


def card_rect(width: float | None = None, height: float | None = None) -> tuple[float, float, float, float]:
    width, height = _screen_size(width, height)
    return ((width - CARD_W) / 2, (height - CARD_H) / 2 - 20, float(CARD_W), float(CARD_H))


def ok_rect(width: float | None = None, height: float | None = None) -> tuple[float, float, float, float]:
    width, height = _screen_size(width, height)
    x, y, w, h = card_rect(width, height)
    return (x + (w - OK_W) / 2, y + h - OK_H - 28, float(OK_W), float(OK_H))


def ok_radius() -> float:
    """Corner radius of the OK button (the theme's radius_small)."""
    try:
        from capstan_ui import theme

        return float(theme.current().metric("radius_small"))
    except Exception:
        return 4.0


def hit_ok(x: float, y: float, width: float | None = None, height: float | None = None) -> bool:
    width, height = _screen_size(width, height)
    ox, oy, ow, oh = ok_rect(width, height)
    return ox <= x <= ox + ow and oy <= y <= oy + oh


def draw_fixed_output_warning(cr, *, device: str = "", width: float | None = None, height: float | None = None) -> None:
    """Full-screen dim scrim and a centred card. Uses body/title type only."""
    from capstan_ui import theme
    from capstan_ui.style import draw_round_rect, set_source
    from capstan_ui.text import show_text, text_size, text_width
    from capstan_ui.typography import T

    def _C(role: str):
        return theme.current().color(role)

    def _metric(name: str, fallback: float) -> float:
        try:
            return float(theme.current().metric(name))
        except (KeyError, TypeError, ValueError):
            return fallback

    def _show(x: float, y: float, text: str, size: int, color, *, bold: bool = False, weight: int | None = None):
        set_source(cr, color)
        return show_text(cr, x, y, text, size, bold=bold, weight=weight)

    width, height = _screen_size(width, height)
    set_source(cr, _C("bg"), 0.72)
    cr.rectangle(0, 0, width, height)
    cr.fill()
    x, y, w, h = card_rect(width, height)
    radius = _metric("radius", 12.0)
    draw_round_rect(cr, x, y, w, h, radius)
    set_source(cr, _C("bg"))
    cr.fill_preserve()
    set_source(cr, _C("frame"))
    cr.set_line_width(_metric("border", 2.0))
    cr.stroke()

    title = "fixed full output"
    body = "This USB DAC has no volume control. Output is at full level."
    name = (device or "").strip()
    pad = 32
    ty = y + 28
    _show(x + pad, ty, title, T.title, _C("text"), weight=int(T.title_weight))
    by = ty + text_size(title, T.title)[1] + 20
    avail = w - 2 * pad
    # Simple word wrap to the card width.
    lines, cur = [], ""
    for word in body.split():
        trial = word if not cur else f"{cur} {word}"
        if cur and text_width(trial, T.body) > avail:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    lh = text_size("Ay", T.body)[1]
    for line in lines:
        _show(x + pad, by, line, T.body, _C("text"))
        by += lh + 4
    if name:
        _show(x + pad, by + 8, name, T.body, _C("text_dim"))
    ox, oy, ow, oh = ok_rect(width, height)
    r_small = _metric("radius_small", 4.0)
    draw_round_rect(cr, ox, oy, ow, oh, r_small)
    set_source(cr, _C("accent"))
    cr.fill()
    label = "OK"
    lw, lh = text_width(label, T.body, bold=True), text_size(label, T.body, bold=True)[1]
    # Accent button: contrast text (bg on gold, or text on a dim theme).
    try:
        ink = _C("on_accent")
    except (KeyError, TypeError, ValueError):
        ink = _C("bg")
    _show(ox + (ow - lw) / 2, oy + (oh - lh) / 2, label, T.body, ink, bold=True)
