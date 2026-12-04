"""Pango text measurement and drawing. Never ellipsizes."""
from __future__ import annotations


import cairo

from .theme import current as _current_theme

# The theme's UI typeface (= style.FONT_FAMILY); style.retheme() rebinds it.
FONT_FAMILY = _current_theme().font_family

_MEASURE_CACHE: dict[tuple, tuple[float, float]] = {}
_INK_CACHE: dict[tuple, tuple[float, float, float, float]] = {}

_PANGO = None
_PANGOCAIRO = None


def _pango():
    global _PANGO, _PANGOCAIRO
    if _PANGO is not None:
        return _PANGO, _PANGOCAIRO
    import gi

    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

    from .theme import register_fonts

    register_fonts()  # theme fonts/ (no-op for the built-in theme)
    _PANGO, _PANGOCAIRO = Pango, PangoCairo
    return Pango, PangoCairo


def _title_weight() -> int:
    try:
        from capstan_ui.typography import T

        return int(T.title_weight)
    except Exception:
        return 700


def _body_weight() -> int:
    try:
        from capstan_ui.typography import T

        return int(T.body_weight)
    except Exception:
        return 400


def _title_size() -> int:
    try:
        from capstan_ui.typography import T

        return int(T.title)
    except Exception:
        return 24


def font_desc(size: int, bold: bool = False, weight: int | None = None):
    Pango, _ = _pango()
    fd = Pango.FontDescription()
    fd.set_family(FONT_FAMILY)
    fd.set_absolute_size(size * Pango.SCALE)
    if weight is None:
        # Title-sized text (page/tile titles, clocks) uses title_weight.
        # Body-sized text (labels, values, buttons, legacy bold values) uses
        # body_weight: Regular, as the player and album pages draw it. Light
        # (content_weight) is only ever asked for explicitly, by the player's
        # stage lines. It used to be this default, so every quick-settings,
        # Settings and power-menu label came out Light while the player was
        # Regular: same family, visibly another font.
        if int(size) >= _title_size():
            weight = _title_weight()
        else:
            weight = _body_weight()
    else:
        # Legacy call sites pass 700 for titles; honour the theme title weight.
        title_w = _title_weight()
        if weight == 700 and title_w != 700:
            weight = title_w
    fd.set_weight(int(weight))
    return fd


def make_layout(cr, text: str, size: int, bold: bool = False, weight: int | None = None):
    Pango, PangoCairo = _pango()
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(font_desc(size, bold=bold, weight=weight))
    layout.set_text(text or "", -1)
    layout.set_ellipsize(Pango.EllipsizeMode.NONE)
    layout.set_single_paragraph_mode(True)
    return layout


def text_size(text: str, size: int, bold: bool = False, weight: int | None = None) -> tuple[float, float]:
    """Width and height in pixels (logical extents)."""
    key = (text, size, bold, weight, FONT_FAMILY)
    hit = _MEASURE_CACHE.get(key)
    if hit is not None:
        return hit
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 8, 8)
    cr = cairo.Context(surf)
    layout = make_layout(cr, text, size, bold=bold, weight=weight)
    ink, logical = layout.get_pixel_extents()
    out = (float(logical.width), float(logical.height))
    _MEASURE_CACHE[key] = out
    return out


def text_ink(text: str, size: int, bold: bool = False, weight: int | None = None) -> tuple[float, float, float, float]:
    """Ink x, y, width, height relative to the layout origin."""
    key = (text, size, bold, weight, FONT_FAMILY)
    hit = _INK_CACHE.get(key)
    if hit is not None:
        return hit
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 8, 8)
    cr = cairo.Context(surf)
    layout = make_layout(cr, text, size, bold=bold, weight=weight)
    ink, _logical = layout.get_pixel_extents()
    out = (float(ink.x), float(ink.y), float(ink.width), float(ink.height))
    _INK_CACHE[key] = out
    return out


def text_width(text: str, size: int, bold: bool = False, weight: int | None = None) -> float:
    return text_size(text, size, bold=bold, weight=weight)[0]


def show_text(cr, x: float, y: float, text: str, size: int, bold: bool = False,
              weight: int | None = None) -> tuple[float, float]:
    """Draw text with the top-left at (x, y). Returns width, height."""
    _, PangoCairo = _pango()
    layout = make_layout(cr, text, size, bold=bold, weight=weight)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    ink, logical = layout.get_pixel_extents()
    return float(logical.width), float(logical.height)


def _retheme() -> None:
    _MEASURE_CACHE.clear()
    _INK_CACHE.clear()
    try:
        from .theme import register_fonts

        register_fonts()
    except Exception:
        pass
