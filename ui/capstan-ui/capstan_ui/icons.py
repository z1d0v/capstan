"""Theme icon lookup, recolour, and glyph fallback.

Logical names follow THEMES.md and Theme.icon(). Callers pass a theme
Color: accent for the active state, fg (or muted) otherwise. No hex
in this module. A missing file falls back to a thin-line glyph in the
same colour, so the UI never crashes and never keeps a foreign theme's
baked ink.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .style import STROKE, set_source
from . import theme as _theme

# Contract names from THEMES.md (every shipped theme provides these).
CONTRACT_NAMES = (
    "play", "pause", "play_pause", "stop", "next", "previous",
    "seek_forward", "seek_back", "shuffle", "repeat", "repeat_one",
    "volume", "volume_low", "volume_high", "volume_mute",
    "battery", "battery_charging", "battery_low", "battery_full",
    "hold", "hold_off", "power",
    "jack", "jack_3_5", "jack_4_4", "jack_unplugged",
    "hires", "dsd", "bitperfect",
    "back", "menu", "settings", "home", "search", "library", "eq", "sound",
    "folder", "album", "artist", "track", "playlist",
    "favorite", "favorite_off", "more",
    "add", "check", "lock", "chevron_right", "forward",
)

# App-side aliases (not contract names). plus looks up add.
EXTRA_NAMES = ("plus", "prev", "chevron", "info", "eye", "eye_off",
               "headphones", "phone", "laptop", "bluetooth")

_PNG_CACHE: dict[str, Any] = {}
_BBOX_CACHE: dict[str, tuple[float, float, float, float] | None] = {}


def clear_cache() -> None:
    _PNG_CACHE.clear()
    _BBOX_CACHE.clear()


def _retheme() -> None:
    clear_cache()


def path_for(name: str, th: _theme.Theme | None = None) -> Path | None:
    """Resolved raster path for a logical icon name (PNG preferred for cairo)."""
    th = th or _theme.current()
    aliases = {
        "plus": ("add", "plus"),
        "prev": ("previous", "prev"),
        "chevron": ("chevron_right",),
    }
    names = aliases.get(name, (name,))
    for logical in names:
        try:
            found = th.icon_png(logical) or th.icon(logical)
        except Exception:
            found = None
        if found is None:
            continue
        p = Path(found)
        if p.suffix.lower() == ".svg" and p.with_suffix(".png").is_file():
            p = p.with_suffix(".png")
        if p.is_file() and p.suffix.lower() == ".png":
            return p
    return None


def _surface(path: Path):
    import cairo

    key = str(path)
    if key in _PNG_CACHE:
        return _PNG_CACHE[key]
    try:
        surf = cairo.ImageSurface.create_from_png(str(path))
    except Exception:
        surf = None
    _PNG_CACHE[key] = surf
    return surf


def _ink_bbox(path: Path) -> tuple[float, float, float, float] | None:
    key = str(path)
    if key in _BBOX_CACHE:
        return _BBOX_CACHE[key]
    # From the cairo surface paint() uses anyway, not PIL: importing PIL and
    # decoding the PNG again cost ~30 ms on the box (~0.4 s on the A53) on the
    # first frame (startup 2026-11-23). Same box: the non-zero alpha pixels.
    surf = _surface(path)
    if surf is not None:
        bbox = _alpha_bbox(surf)
    else:  # cairo could not read it: the old PIL route
        try:
            from PIL import Image

            bbox = Image.open(path).convert("RGBA").getchannel("A").getbbox()
        except Exception:
            bbox = None
    if not bbox:
        _BBOX_CACHE[key] = None
        return None
    x0, y0, x1, y1 = bbox
    out = ((x0 + x1) / 2.0, (y0 + y1) / 2.0, float(x1 - x0), float(y1 - y0))
    _BBOX_CACHE[key] = out
    return out


def _alpha_bbox(surf) -> tuple[int, int, int, int] | None:
    """(x0, y0, x1, y1) of the pixels with alpha > 0, like PIL's getbbox()
    on the alpha channel; None when blank or unreadable."""
    if surf is None:
        return None
    try:
        import sys

        import cairo

        w, h = surf.get_width(), surf.get_height()
        if w <= 0 or h <= 0:
            return None
        surf.flush()
        stride = surf.get_stride()
        data = bytes(surf.get_data())
        fmt = surf.get_format()
        if fmt == cairo.FORMAT_ARGB32:
            a_off = 3 if sys.byteorder == "little" else 0
            px = 4
        elif fmt == cairo.FORMAT_A8:
            a_off, px = 0, 1
        else:  # RGB24 and friends: opaque everywhere
            return (0, 0, w, h)
    except Exception:
        return None
    x0, y0, x1, y1 = w, h, 0, 0
    found = False
    for y in range(h):
        row = data[y * stride + a_off: y * stride + w * px: px]
        lead = len(row) - len(row.lstrip(b"\0"))
        if lead == len(row):
            continue
        tail = len(row.rstrip(b"\0"))
        found = True
        if y < y0:
            y0 = y
        y1 = y + 1
        if lead < x0:
            x0 = lead
        if tail > x1:
            x1 = tail
    return (x0, y0, x1, y1) if found else None


def painted_size(
    name: str,
    size: float,
    *,
    fit: str = "box",
    th: _theme.Theme | None = None,
) -> tuple[float, float]:
    """Design-px width and height of the glyph as `paint()` would draw it.

    Used by chrome layout so wide fit="row" marks (jack, battery, hold)
    reserve their real ink, not just `size`. Missing files fall back to
    a square of `size`.
    """
    path = path_for(name, th)
    if path is None:
        return float(size), float(size)
    bbox = _ink_bbox(path) if fit in ("ink", "row") else None
    if bbox is not None:
        _cx, _cy, ink_w, ink_h = bbox
        if ink_w <= 0 or ink_h <= 0:
            return float(size), float(size)
        if fit == "row":
            scale = size / ink_h
            if ink_w * scale > size * 2:
                scale = (size * 2) / ink_w
        else:
            scale = size / max(ink_w, ink_h)
        return float(ink_w * scale), float(ink_h * scale)
    surf = _surface(path)
    if surf is None or surf.get_width() <= 0 or surf.get_height() <= 0:
        return float(size), float(size)
    sw, sh = surf.get_width(), surf.get_height()
    scale = size / max(sw, sh)
    return float(sw * scale), float(sh * scale)


def paint(
    cr: Any,
    name: str,
    cx: float,
    cy: float,
    size: float,
    color,
    *,
    fit: str = "box",
    nudge: float = 0.0,
    fallback: bool = True,
    th: _theme.Theme | None = None,
) -> bool:
    """Paint a theme icon recoloured to `color`.

    fit="box" scales the full PNG to `size`. fit="ink" scales the opaque
    bounding box so its longer side is `size` (home play 43% ink, transport).
    fit="row" scales the ink to `size` tall, capped at 2*size wide, for
    wide chrome marks (jack, battery, hold) in the status bar.
    nudge shifts the glyph right by that fraction of the scaled ink width
    (play triangles). Returns True if a theme file was used.
    """
    # Drop any leftover current point (e.g. after text move_to). cairo's
    # arc() would otherwise line from that point to the glyph.
    cr.new_path()
    path = path_for(name, th)
    surf = _surface(path) if path is not None else None
    if surf is not None and surf.get_width() > 0 and surf.get_height() > 0:
        if fit in ("ink", "row"):
            bbox = _ink_bbox(path) if path is not None else None
            if bbox is not None:
                ink_cx, ink_cy, ink_w, ink_h = bbox
                if fit == "row" and ink_h > 0:
                    scale = size / ink_h
                    if ink_w * scale > size * 2:
                        scale = (size * 2) / ink_w
                else:
                    scale = size / max(ink_w, ink_h)
                ox = cx + ink_w * scale * nudge
                cr.save()
                cr.translate(ox, cy)
                cr.scale(scale, scale)
                cr.translate(-ink_cx, -ink_cy)
                set_source(cr, color)
                cr.mask_surface(surf, 0, 0)
                cr.restore()
                return True
        sw, sh = surf.get_width(), surf.get_height()
        scale = size / max(sw, sh)
        cr.save()
        cr.translate(cx - (sw * scale) / 2 + sw * scale * nudge, cy - (sh * scale) / 2)
        cr.scale(scale, scale)
        set_source(cr, color)
        cr.mask_surface(surf, 0, 0)
        cr.restore()
        return True
    if fallback:
        draw_fallback(cr, name, cx, cy, size, color)
    return False


def _fallback_transport(cr: Any, name: str, cx: float, cy: float, size: float, color) -> bool:
    """Transport and favourite marks. True when `name` was one of them."""
    if name == "pause":
        w, h, gap = size * 0.28, size, size * 0.22
        cr.rectangle(cx - gap / 2 - w, cy - h / 2, w, h)
        cr.rectangle(cx + gap / 2, cy - h / 2, w, h)
        cr.fill()
        return True
    if name in ("play", "play_pause"):
        tw, th = size * 0.88, size
        cr.move_to(cx - tw / 2, cy - th / 2)
        cr.line_to(cx + tw / 2, cy)
        cr.line_to(cx - tw / 2, cy + th / 2)
        cr.close_path()
        cr.fill()
        return True
    if name in ("next", "seek_forward"):
        _skip(cr, cx, cy, size, back=False)
        return True
    if name in ("previous", "prev", "seek_back", "back"):
        _skip(cr, cx, cy, size, back=True)
        return True
    if name == "stop":
        s = size * 0.45
        cr.rectangle(cx - s, cy - s, s * 2, s * 2)
        cr.fill()
        return True
    if name in ("favorite",):
        _heart(cr, cx, cy, size, filled=True, color=color)
        return True
    if name in ("favorite_off",):
        _heart(cr, cx, cy, size, filled=False, color=color)
        return True
    return False


def _fallback_marks(cr: Any, name: str, cx: float, cy: float, size: float, color) -> bool:
    """Plus, check, chevrons and the library marks. True when `name` was one of them."""
    import math

    r = size / 2
    if name in ("add", "plus"):
        cr.move_to(cx - r * 0.7, cy)
        cr.line_to(cx + r * 0.7, cy)
        cr.move_to(cx, cy - r * 0.7)
        cr.line_to(cx, cy + r * 0.7)
        cr.stroke()
        return True
    if name in ("check",):
        cr.move_to(cx - r * 0.55, cy)
        cr.line_to(cx - r * 0.1, cy + r * 0.45)
        cr.line_to(cx + r * 0.6, cy - r * 0.45)
        cr.stroke()
        return True
    if name in ("chevron", "chevron_right", "more"):
        cr.move_to(cx - r * 0.25, cy - r * 0.5)
        cr.line_to(cx + r * 0.25, cy)
        cr.line_to(cx - r * 0.25, cy + r * 0.5)
        cr.stroke()
        return True
    if name == "forward":
        cr.move_to(cx - r * 0.7, cy)
        cr.line_to(cx + r * 0.35, cy)
        cr.stroke()
        cr.move_to(cx - r * 0.05, cy - r * 0.5)
        cr.line_to(cx + r * 0.7, cy)
        cr.line_to(cx - r * 0.05, cy + r * 0.5)
        cr.stroke()
        return True
    if name == "search":
        cr.arc(cx - r * 0.18, cy - r * 0.18, r * 0.55, 0, 2 * math.pi)
        cr.stroke()
        cr.move_to(cx + r * 0.22, cy + r * 0.22)
        cr.line_to(cx + r * 0.8, cy + r * 0.8)
        cr.stroke()
        return True
    if name == "album":
        cr.arc(cx, cy, r * 0.92, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy, r * 0.22, 0, 2 * math.pi)
        cr.fill()
        return True
    if name == "artist":
        cr.arc(cx, cy - r * 0.32, r * 0.34, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy + r * 0.95, r * 0.72, math.pi * 1.12, math.pi * 1.88)
        cr.stroke()
        return True
    if name in ("track", "playlist", "folder", "library", "sound", "eq"):
        cr.rectangle(cx - r * 0.7, cy - r * 0.55, r * 1.4, r * 1.1)
        cr.stroke()
        return True
    if name == "shuffle":
        _shuffle(cr, cx, cy, size, color)
        return True
    if name in ("repeat", "repeat_one"):
        cr.arc(cx, cy, r * 0.7, 0.4, math.pi * 1.6)
        cr.stroke()
        return True
    return False


def _fallback_status(cr: Any, name: str, cx: float, cy: float, size: float, color) -> bool:
    """Status, device and settings marks. True when `name` was one of them."""
    import math

    r = size / 2
    if name in ("hold", "lock", "hold_off"):
        _padlock(cr, cx, cy, size, color, open_shackle=(name == "hold_off"))
        return True
    if name in ("volume", "volume_low", "volume_high", "volume_mute", "speaker"):
        _speaker(cr, cx, cy, size, color, muted=(name == "volume_mute"))
        return True
    if name in ("jack", "jack_3_5", "jack_4_4", "jack_unplugged"):
        _jack(cr, cx, cy, size, color, plugged=(name != "jack_unplugged"))
        return True
    if name in ("battery", "battery_low", "battery_full", "battery_charging"):
        _battery(cr, cx, cy, size, color, name)
        return True
    if name in ("settings", "power", "menu", "home"):
        cr.arc(cx, cy, r * 0.7, 0, 2 * math.pi)
        cr.stroke()
        return True
    if name in ("eye", "eye_off"):
        _eye(cr, cx, cy, size, color, slashed=(name == "eye_off"))
        return True
    if name == "headphones":
        _headphones(cr, cx, cy, size, color)
        return True
    if name == "phone":
        _phone(cr, cx, cy, size, color)
        return True
    if name == "laptop":
        _laptop(cr, cx, cy, size, color)
        return True
    if name == "bluetooth":
        _bluetooth_rune(cr, cx, cy, size, color)
        return True
    if name == "info":
        # Theme fallback: a '?' in a circle. No contract icon for help.
        cr.set_line_width(max(STROKE, size * 0.07))
        cr.arc(cx, cy, r * 0.88, 0, 2 * math.pi)
        cr.stroke()
        cr.set_line_width(max(STROKE, size * 0.08))
        cr.move_to(cx - r * 0.20, cy - r * 0.28)
        cr.curve_to(cx - r * 0.20, cy - r * 0.62, cx + r * 0.40, cy - r * 0.62, cx + r * 0.16, cy - r * 0.16)
        cr.line_to(cx, cy + r * 0.10)
        cr.stroke()
        cr.arc(cx, cy + r * 0.42, max(STROKE, size * 0.07), 0, 2 * math.pi)
        cr.fill()
        return True
    return False


def draw_fallback(cr: Any, name: str, cx: float, cy: float, size: float, color) -> None:
    """Thin-line glyph in `color` when the theme file is missing."""
    import math

    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(max(1.0, float(STROKE)))
    cr.set_line_cap(1)
    cr.set_line_join(1)
    r = size / 2
    if _fallback_transport(cr, name, cx, cy, size, color):
        return
    if _fallback_marks(cr, name, cx, cy, size, color):
        return
    if _fallback_status(cr, name, cx, cy, size, color):
        return
    # Generic mark so an unknown name still paints in the theme colour.
    cr.arc(cx, cy, r * 0.55, 0, 2 * math.pi)
    cr.stroke()


def _skip(cr: Any, cx: float, cy: float, size: float, back: bool) -> None:
    cr.new_path()
    s = size * 0.38
    bar_w = max(float(STROKE), s * 0.18)
    if back:
        cr.rectangle(cx - s, cy - s, bar_w, s * 2)
        cr.move_to(cx + s * 0.7, cy - s)
        cr.line_to(cx - s * 0.45, cy)
        cr.line_to(cx + s * 0.7, cy + s)
    else:
        cr.rectangle(cx + s - bar_w, cy - s, bar_w, s * 2)
        cr.move_to(cx - s * 0.7, cy - s)
        cr.line_to(cx + s * 0.45, cy)
        cr.line_to(cx - s * 0.7, cy + s)
    cr.close_path()
    cr.fill()


def _heart(cr: Any, cx: float, cy: float, size: float, filled: bool, color) -> None:
    s = size
    x, y = cx - s / 2, cy - s / 2
    cr.new_path()
    cr.move_to(cx, y + s * 0.92)
    cr.curve_to(x - s * 0.05, y + s * 0.55, x + s * 0.05, y + s * 0.05, cx, y + s * 0.30)
    cr.curve_to(x + s * 0.95, y + s * 0.05, x + s * 1.05, y + s * 0.55, cx, y + s * 0.92)
    cr.close_path()
    set_source(cr, color)
    if filled:
        cr.fill()
    else:
        cr.stroke()


def _shuffle(cr: Any, cx: float, cy: float, size: float, color) -> None:
    x = cx - size * 0.45
    cy0 = cy
    cr.new_path()
    set_source(cr, color)
    cr.move_to(x, cy0 - 7)
    cr.curve_to(x + 9, cy0 - 7, x + 11, cy0 + 7, x + 20, cy0 + 7)
    cr.move_to(x, cy0 + 7)
    cr.curve_to(x + 9, cy0 + 7, x + 11, cy0 - 7, x + 20, cy0 - 7)
    cr.stroke()



def _eye(cr: Any, cx: float, cy: float, size: float, color, slashed: bool = False) -> None:
    """Standard eye (show) or slashed eye (hide) in the theme stroke."""
    import math

    cr.new_path()
    set_source(cr, color)
    w = size * 0.92
    h = size * 0.52
    cr.move_to(cx - w / 2, cy)
    cr.curve_to(cx - w * 0.18, cy - h, cx + w * 0.18, cy - h, cx + w / 2, cy)
    cr.curve_to(cx + w * 0.18, cy + h, cx - w * 0.18, cy + h, cx - w / 2, cy)
    cr.stroke()
    pupil = size * 0.12
    cr.arc(cx, cy, pupil, 0, 2 * math.pi)
    cr.fill()
    if slashed:
        cr.set_line_width(max(STROKE, size * 0.08))
        cr.move_to(cx - w * 0.42, cy + h * 0.85)
        cr.line_to(cx + w * 0.42, cy - h * 0.85)
        cr.stroke()


def _padlock(cr: Any, cx: float, cy: float, size: float, color, open_shackle: bool = False) -> None:
    import math

    cr.new_path()
    set_source(cr, color)
    body_w = size * 0.56
    body_h = size * 0.50
    top = cy - size / 2
    body_y0 = top + size * 0.40
    body_x0 = cx - body_w / 2
    shackle_r = body_w * 0.26
    arc_cy = body_y0 - size * 0.12
    if open_shackle:
        shift = shackle_r * 1.15
        cr.arc(cx - shift, arc_cy, shackle_r, math.pi, 0)
        cr.stroke()
    else:
        cr.arc(cx, arc_cy, shackle_r, math.pi, 0)
        cr.stroke()
        cr.move_to(cx - shackle_r, arc_cy)
        cr.line_to(cx - shackle_r, body_y0)
        cr.move_to(cx + shackle_r, arc_cy)
        cr.line_to(cx + shackle_r, body_y0)
        cr.stroke()
    cr.rectangle(body_x0, body_y0, body_w, body_h)
    cr.stroke()


def _speaker(cr: Any, cx: float, cy: float, size: float, color, muted: bool) -> None:
    cr.new_path()
    s = size * 0.40
    set_source(cr, color)
    cr.move_to(cx - s * 0.55, cy - s * 0.28)
    cr.line_to(cx - s * 0.15, cy - s * 0.28)
    cr.line_to(cx + s * 0.35, cy - s * 0.72)
    cr.line_to(cx + s * 0.35, cy + s * 0.72)
    cr.line_to(cx - s * 0.15, cy + s * 0.28)
    cr.line_to(cx - s * 0.55, cy + s * 0.28)
    cr.close_path()
    cr.stroke()
    if muted:
        cr.move_to(cx + s * 0.50, cy - s * 0.32)
        cr.line_to(cx + s * 0.92, cy + s * 0.32)
        cr.move_to(cx + s * 0.92, cy - s * 0.32)
        cr.line_to(cx + s * 0.50, cy + s * 0.32)
        cr.stroke()


def _jack(cr: Any, cx: float, cy: float, size: float, color, plugged: bool) -> None:
    import math

    cr.new_path()
    s = size * 0.42
    set_source(cr, color)
    if plugged:
        cr.arc(cx, cy + s * 0.05, s * 0.72, math.pi, 0)
        cr.stroke()
    else:
        cr.move_to(cx - s * 0.15, cy - s * 0.85)
        cr.line_to(cx - s * 0.15, cy + s * 0.20)
        cr.move_to(cx + s * 0.15, cy - s * 0.85)
        cr.line_to(cx + s * 0.15, cy + s * 0.20)
        cr.stroke()


def _battery(cr: Any, cx: float, cy: float, size: float, color, name: str) -> None:
    cr.new_path()
    set_source(cr, color)
    w, h = size * 0.85, size * 0.45
    cr.rectangle(cx - w / 2, cy - h / 2, w * 0.88, h)
    cr.stroke()
    cr.rectangle(cx + w / 2 - w * 0.12, cy - h * 0.2, w * 0.12, h * 0.4)
    cr.fill()
    if name == "battery_charging":
        cr.move_to(cx - 2, cy - h * 0.35)
        cr.line_to(cx + 2, cy)
        cr.line_to(cx - 1, cy)
        cr.line_to(cx + 2, cy + h * 0.35)
        cr.stroke()


def draw_usb_dac_mark(cr: Any, cx: float, cy: float, size: float, color) -> None:
    """Standard USB trident, stroked in the theme accent.

    A vertical stem with an arrowhead on top. A left branch leaves the
    stem at an angle (up and left), turns vertical, and ends in a filled
    circle. A right branch goes up-right, then vertical, and ends in a
    filled square. Every segment is connected. Stroke weight follows
    the theme stroke token, scaled with size, with round caps like the
    navbar line icons — not chunky fills.
    """
    import math

    import cairo

    from capstan_ui.style import STROKE

    s = float(size)
    # Navbar icons use STROKE at 24 px. A slightly lighter ratio keeps
    # the large player mark a line icon, not a heavy bar.
    stroke = float(STROKE) * s / 40.0
    set_source(cr, color)
    cr.save()
    cr.set_line_width(stroke)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_MITER)
    cr.set_miter_limit(4.0)

    # Origin at the mark centre, +y down, units of size. pad keeps the
    # stroke inside the box.
    pad = stroke / s * 0.5 + 0.02
    r = 0.080
    sq = r * 2.0
    y_tip = -0.50 + pad
    arrow_h = 0.135
    y_arrow_base = y_tip + arrow_h
    y_term = -0.18
    y_bend = 0.04
    y_junc = 0.30
    y_end = 0.50 - pad
    arm_x = 0.26

    # Stem: one vertical line from the base through the junction to the arrow.
    cr.move_to(cx, cy + y_end * s)
    cr.line_to(cx, cy + y_arrow_base * s)
    cr.stroke()

    # Left: up-left from the junction, then vertical, stopping at the circle.
    cr.move_to(cx, cy + y_junc * s)
    cr.line_to(cx - arm_x * s, cy + y_bend * s)
    cr.line_to(cx - arm_x * s, cy + (y_term + r) * s)
    cr.stroke()

    # Right: up-right, then vertical, stopping at the square.
    cr.move_to(cx, cy + y_junc * s)
    cr.line_to(cx + arm_x * s, cy + y_bend * s)
    cr.line_to(cx + arm_x * s, cy + (y_term + sq / 2) * s)
    cr.stroke()

    # Arrowhead, filled, sitting on the stem.
    aw = 0.11
    cr.move_to(cx, cy + y_tip * s)
    cr.line_to(cx - aw * s, cy + y_arrow_base * s)
    cr.line_to(cx + aw * s, cy + y_arrow_base * s)
    cr.close_path()
    cr.fill()

    cr.arc(cx - arm_x * s, cy + y_term * s, r * s, 0, 2 * math.pi)
    cr.fill()

    cr.rectangle(
        cx + (arm_x - sq / 2) * s,
        cy + (y_term - sq / 2) * s,
        sq * s,
        sq * s,
    )
    cr.fill()
    cr.restore()



def _headphones(cr: Any, cx: float, cy: float, size: float, color) -> None:
    """On-ear cups and a headband, open stroke in the theme ink."""
    import math

    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(max(STROKE, size * 0.08))
    r = size * 0.48
    # Headband (upper arc).
    cr.arc(cx, cy + r * 0.05, r * 0.78, math.pi * 1.12, math.pi * 1.88)
    cr.stroke()
    cup_w, cup_h = r * 0.42, r * 0.62
    for side in (-1, 1):
        x = cx + side * r * 0.72 - cup_w / 2
        y = cy + r * 0.02
        cr.rectangle(x, y, cup_w, cup_h)
        cr.stroke()


def _phone(cr: Any, cx: float, cy: float, size: float, color) -> None:
    """Handset outline: rounded body and a short earpiece bar."""
    import math

    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(max(STROKE, size * 0.08))
    w, h = size * 0.46, size * 0.82
    x, y = cx - w / 2, cy - h / 2
    radius = min(w, h) * 0.18
    cr.move_to(x + radius, y)
    cr.line_to(x + w - radius, y)
    cr.arc(x + w - radius, y + radius, radius, -math.pi / 2, 0)
    cr.line_to(x + w, y + h - radius)
    cr.arc(x + w - radius, y + h - radius, radius, 0, math.pi / 2)
    cr.line_to(x + radius, y + h)
    cr.arc(x + radius, y + h - radius, radius, math.pi / 2, math.pi)
    cr.line_to(x, y + radius)
    cr.arc(x + radius, y + radius, radius, math.pi, math.pi * 1.5)
    cr.close_path()
    cr.stroke()
    bar = w * 0.36
    cr.move_to(cx - bar / 2, y + h * 0.14)
    cr.line_to(cx + bar / 2, y + h * 0.14)
    cr.stroke()


def _laptop(cr: Any, cx: float, cy: float, size: float, color) -> None:
    """Screen rectangle sitting on a wider keyboard base."""
    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(max(STROKE, size * 0.08))
    sw, sh = size * 0.72, size * 0.46
    sx, sy = cx - sw / 2, cy - size * 0.36
    cr.rectangle(sx, sy, sw, sh)
    cr.stroke()
    base_w = size * 0.92
    by = sy + sh
    cr.move_to(cx - base_w / 2, by + size * 0.16)
    cr.line_to(sx, by)
    cr.line_to(sx + sw, by)
    cr.line_to(cx + base_w / 2, by + size * 0.16)
    cr.close_path()
    cr.stroke()


def _bluetooth_rune(cr: Any, cx: float, cy: float, size: float, color) -> None:
    """Standard Bluetooth rune, same 24-grid as the status-bar mark."""
    scale = size / 24.0
    stroke = max(STROKE, size * 0.08)

    def pt(x: float, y: float) -> tuple[float, float]:
        return (cx + (x - 12.0) * scale, cy + (y - 12.0) * scale)

    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(stroke)
    cr.set_line_cap(1)
    cr.set_line_join(0)
    cr.set_miter_limit(8.0)
    cr.move_to(*pt(7.05, 7.5))
    cr.line_to(*pt(16.95, 16.5))
    cr.line_to(*pt(12.0, 21.0))
    cr.line_to(*pt(12.0, 3.0))
    cr.line_to(*pt(16.95, 7.5))
    cr.line_to(*pt(7.05, 16.5))
    cr.stroke()
