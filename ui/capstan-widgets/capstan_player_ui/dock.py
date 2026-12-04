"""Bottom tab dock for capstan-player-ui.

Four tabs — player, sound, search, library — sit above the home
indicator. Layout B (p5 default) places a 52 px icon above a body-20 label
(lowercase; sentence case in list-style themes, see case.py); the active icon and label are gold, with no pill. Layout A
(set DOCK_STYLE or call set_dock_style) is icons only, active gold,
no pill. Icons are original SVGs shipped with the package
and coloured with theme tokens. The top pad is slightly tighter than
the bottom pad (theme space_s less than the 45 px bottom gap).
"""
from __future__ import annotations

import cairo

from capstan_ui.typography import T

from capstan_ui.style import (
    BORDER_THIN,
    GOLD,
    GOLD_TEXT,
    MUTED,
    SPACE_S,
    TEAL_BORDER,
    set_source,
)

from . import layout as L
from .case import ui
from .pages import (
    LIBRARY_SCREENS,
    SCREEN_PLAYER,
    SCREEN_QUEUE,
    SCREEN_SEARCH,
    SOUND_SCREENS,
)
from .render import SEMI, _layout, _text
from . import tab_icons


def tab_for_screen(screen: str) -> str:
    if screen in (SCREEN_PLAYER, SCREEN_QUEUE):
        return "player"
    if screen == SCREEN_SEARCH:
        return "search"
    if screen in SOUND_SCREENS:
        return "sound"
    if screen in LIBRARY_SCREENS:
        return "library"
    return "player"


def _label_size(text: str, size: int, weight: int) -> tuple[float, float]:
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 4, 4)
    ext = _layout(cairo.Context(surf), text, size, weight).get_pixel_extents()[1]
    return float(ext.width), float(ext.height)


_DOCK_SURF = None
_DOCK_KEY = None


def _retheme() -> None:
    global _DOCK_SURF, _DOCK_KEY
    _DOCK_SURF = None
    _DOCK_KEY = None
    tab_icons._retheme()


def draw_dock(cr, screen: str) -> None:
    """Paint the 4-tab dock for the current screen. Theme colors only."""
    global _DOCK_SURF, _DOCK_KEY
    from capstan_ui import theme as _theme
    import cairo

    active = tab_for_screen(screen)
    key = (
        active,
        L.DOCK_STYLE,
        _theme.current().id,
        int(L.DOCK[1]),
        int(L.DOCK[3]),
        int(L.W),
        int(L.DOCK_ICON),
    )
    if _DOCK_KEY == key and _DOCK_SURF is not None:
        cr.set_source_surface(_DOCK_SURF, 0, L.DOCK[1])
        cr.paint()
        return
    _x, y, _w, h = L.DOCK
    # Visual bar runs to the screen edge (bottom pad lives below the hit rect).
    surf_h = max(int(h) + 2, int(L.H - y) + 2)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), surf_h)
    c = cairo.Context(surf)
    c.translate(0, -y)
    _draw_dock_body(c, screen)
    _DOCK_SURF, _DOCK_KEY = surf, key
    cr.set_source_surface(surf, 0, y)
    cr.paint()


def _draw_dock_body(cr, screen: str) -> None:
    """Uncached dock painter (design px, origin at the screen top)."""
    active = tab_for_screen(screen)
    _x, y, _w, _h = L.DOCK
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.move_to(0, y + 0.5)
    cr.line_to(L.W, y + 0.5)
    cr.stroke()
    ink_top, _ink_bottom = L.dock_ink_band()
    icon = float(L.DOCK_ICON)
    for name, (tx, ty, tw, th) in L.dock_tab_rects():
        on = name == active
        color = GOLD if on else MUTED
        cx = tx + tw / 2
        icy = ink_top + icon / 2
        tab_icons.paint(cr, name, cx, icy, icon, color)
        if L.DOCK_STYLE == "B":
            weight = SEMI if on else 400
            label = ui(name)  # "Player" in modern, "player" elsewhere
            lw, _lh = _label_size(label, T.body, weight)
            from capstan_ui.text import text_ink
            _ix, iy, _iw, _ih = text_ink(label, T.body, bold=on)
            ly = ink_top + icon + float(SPACE_S) - iy
            _text(cr, cx - lw / 2, ly, label, T.body, GOLD_TEXT if on else MUTED, weight)


L.on_dock_style_change("dock", _retheme)
