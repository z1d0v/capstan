"""Battery Care indicator: when it is on, the glyph and the text.

Two states live here:
  * on(): the Battery Care setting is switched on (system.json battery_care,
    the setting itself). The status bar shows the glyph whenever this is
    true, charging, discharging or full, as the stock firmware does.
  * held(): the charger has stopped at the care limit. Used by the shade
    and Settings "Battery Care is on" row only.

"Held" means the charger has stopped at the care limit (about 93 %, 4.21 V)
while a charger is plugged in: care mode is on AND the charger status reads
Full AND the device is plugged in. Nothing here ever writes to sysfs.

Where the facts come from, cheapest first:
  1. the system.json fields capstan-sys already writes (battery_care,
     battery_status, plugged). No file access, no timers.
  2. only when plugged and a field is missing: two tiny sysfs reads
     (care_mode and the charger's status), taken when system.json changes.
     Nothing in this module schedules a wake-up of its own, so screen-off
     wake-ups stay where they were.

The glyph: a device build may ship its own artwork as a white-on-transparent
PNG (device.json battery.care_icon, or CAPSTAN_BATTERY_CARE_ICON, or
/usr/share/capstan/device/icons/battery-care.png). It is painted as a mask
in the theme colour, never tinted by anything else. Without that file the
original shield-and-tick drawn below is used. No vendor artwork is part of
this source tree.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .style import set_source
from capstan_ui import config as _config

TEXT = "Battery Care is on"
DEFAULT_CARE_MODE = "/sys/bus/i2c/devices/3-006b/care_mode"
DEFAULT_CHARGER = "bq25898-charger"
DEFAULT_ICON = "/usr/share/capstan/device/icons/battery-care.png"
# Height : width of the drawn shield (width = 0.82 * height).
SHIELD_ASPECT = 0.82


def _device_battery() -> Mapping[str, Any]:
    try:
        from . import device
        b = (device.load() or {}).get("battery")
        if isinstance(b, Mapping):
            return b
        return device.AM2["battery"]
    except Exception:
        return {}


def care_mode_path() -> Path:
    raw = (_config.get("CAPSTAN_BATTERY_CARE_MODE") or "").strip()
    return Path(raw) if raw else Path(str(_device_battery().get("care_mode_path") or DEFAULT_CARE_MODE))


def charger_status_path() -> Path:
    raw = (_config.get("CAPSTAN_BATTERY_CHARGER_STATUS") or "").strip()
    if raw:
        return Path(raw)
    name = str(_device_battery().get("charger") or DEFAULT_CHARGER)
    return Path("/sys/class/power_supply") / name / "status"


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii", errors="replace").strip()
    except OSError:
        return None


def _flag(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("1", "on", "true", "yes"):
            return True
        if s in ("0", "off", "false", "no"):
            return False
    return None


def on(system: Mapping[str, Any] | None, *, sysfs: bool = False) -> bool:
    """True while the Battery Care setting is switched on.

    Keyed off system.json battery_care alone: charger state, plug state and
    the care limit play no part. With sysfs=True and no battery_care field,
    the charger's care_mode node is read (read-only)."""
    care = _flag((system or {}).get("battery_care"))
    if care is None and sysfs:
        care = _flag(_read(care_mode_path()))
    return bool(care)


def held(system: Mapping[str, Any] | None, *, sysfs: bool = False) -> bool:
    """True while battery care is holding a plugged-in battery at its limit.

    `system` is a system.json dict. With sysfs=True a missing care or status
    field is read from sysfs (read-only), and only when plugged in."""
    src = system or {}
    plugged = _flag(src.get("plugged"))
    if plugged is False:
        return False
    care = _flag(src.get("battery_care"))
    status = src.get("battery_status")
    status = str(status).strip().lower() if status is not None else None
    if sysfs and (care is None or status is None):
        if care is None:
            care = _flag(_read(care_mode_path()))
        if status is None:
            status = (_read(charger_status_path()) or "").lower() or None
    return bool(care) and status == "full" and plugged is not False


# --- glyph ------------------------------------------------------------------

_ICON_CACHE: dict[str, Any] = {}


def overlay_icon_path() -> Path | None:
    raw = (_config.get("CAPSTAN_BATTERY_CARE_ICON") or "").strip()
    cand = raw or str(_device_battery().get("care_icon") or DEFAULT_ICON)
    p = Path(cand)
    try:
        return p if p.is_file() else None
    except OSError:
        return None


def clear_cache() -> None:
    _ICON_CACHE.clear()


def _overlay_surface():
    p = overlay_icon_path()
    if p is None:
        return None
    key = str(p)
    if key not in _ICON_CACHE:
        try:
            import cairo
            _ICON_CACHE[key] = cairo.ImageSurface.create_from_png(key)
        except Exception:
            _ICON_CACHE[key] = None
    return _ICON_CACHE[key]


def glyph_size(size: float) -> tuple[float, float]:
    """Design-px (width, height) of the glyph when painted `size` tall."""
    surf = _overlay_surface()
    if surf is not None and surf.get_width() > 0 and surf.get_height() > 0:
        return float(size) * surf.get_width() / surf.get_height(), float(size)
    return float(size) * SHIELD_ASPECT, float(size)


def paint_glyph(cr: Any, cx: float, cy: float, size: float, color) -> bool:
    """Paint the glyph centred on (cx, cy), `size` tall, in `color`.
    Returns True when a device-supplied icon was used."""
    cr.new_path()
    surf = _overlay_surface()
    if surf is not None and surf.get_width() > 0 and surf.get_height() > 0:
        scale = size / surf.get_height()
        cr.save()
        cr.translate(cx, cy)
        cr.scale(scale, scale)
        cr.translate(-surf.get_width() / 2.0, -surf.get_height() / 2.0)
        set_source(cr, color)
        cr.mask_surface(surf, 0, 0)
        cr.restore()
        return True
    draw_shield(cr, cx, cy, size, color)
    return False


def draw_shield(cr: Any, cx: float, cy: float, size: float, color) -> None:
    """Original glyph: a shield outline with a tick inside."""
    cr.new_path()
    h = float(size)
    w = h * SHIELD_ASPECT
    x0, y0 = cx - w / 2.0, cy - h / 2.0
    lw = max(1.4, h * 0.10)
    inset = lw / 2.0
    set_source(cr, color)
    cr.set_line_width(lw)
    cr.set_line_join(1)   # round
    cr.set_line_cap(1)
    l, r, t, b = x0 + inset, x0 + w - inset, y0 + inset, y0 + h - inset
    mid = cx
    sh = t + (b - t) * 0.50      # where the sides start to curve in
    cr.move_to(mid, t)
    cr.line_to(r, t + (b - t) * 0.16)
    cr.line_to(r, sh)
    cr.curve_to(r, sh + (b - sh) * 0.62, mid + w * 0.16, b - (b - sh) * 0.14, mid, b)
    cr.curve_to(mid - w * 0.16, b - (b - sh) * 0.14, l, sh + (b - sh) * 0.62, l, sh)
    cr.line_to(l, t + (b - t) * 0.16)
    cr.close_path()
    cr.stroke()
    # tick
    cr.move_to(cx - w * 0.20, cy + h * 0.02)
    cr.line_to(cx - w * 0.04, cy + h * 0.17)
    cr.line_to(cx + w * 0.22, cy - h * 0.12)
    cr.stroke()
