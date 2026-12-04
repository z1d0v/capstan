"""Wayland opaque regions for Capstan's own surfaces.

An opaque surface must say so: without an opaque region sway (pixman) and
Hyprland blend the layers underneath on every frame (sway+pixman on the
AM2: 12-15 fps without, 57-59 fps with). GTK3 does not do it for us: our
windows are app-paintable with an RGBA visual, and GTK resets the region on
realize, size-allocate and style changes, so `track()` re-applies it after
each of those (connect_after).

Only surfaces that cover every pixel with alpha 1 may claim it. Translucent
ones (shade scrim, power menu, OSD pill) call track(win, lambda: False),
which keeps the region empty. Rounded tiles pass `corner`, the corner radius
in logical px: the four corner squares are left out.

CAPSTAN_UI_OPAQUE=0 turns every claim off (debugging, screenshots).
"""
from __future__ import annotations

import math
import sys
from typing import Any, Callable
from capstan_ui import config as _config

Rect = tuple[int, int, int, int]


def enabled() -> bool:
    return _config.get("CAPSTAN_UI_OPAQUE", "1").strip().lower() not in ("0", "off", "no", "false")


def solid(*colors: Any) -> bool:
    """True when every colour (r, g, b[, a]) is fully opaque."""
    for c in colors:
        try:
            if len(c) > 3 and float(c[3]) < 1.0:
                return False
        except TypeError:
            return False
    return True


def rects(width: int, height: int, corner: float = 0.0) -> list[Rect]:
    """Opaque rectangles for a width x height surface whose corners are rounded
    with radius `corner` (logical px). Empty for an empty surface."""
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        return []
    r = int(math.ceil(max(0.0, corner)))
    if r <= 0:
        return [(0, 0, w, h)]
    if 2 * r >= w or 2 * r >= h:
        return []
    return [(r, 0, w - 2 * r, r), (0, r, w, h - 2 * r), (r, h - r, w - 2 * r, r)]


def apply(win: Any, opaque: bool, corner: float = 0.0) -> list[Rect]:
    """Set (or clear) the opaque region of a realized Gtk.Window now."""
    gw = win.get_window() if win is not None else None
    if gw is None:
        return []
    try:
        if not (opaque and enabled()):
            gw.set_opaque_region(None)
            return []
        import cairo

        rs = rects(win.get_allocated_width(), win.get_allocated_height(), corner)
        if not rs:
            gw.set_opaque_region(None)
            return []
        gw.set_opaque_region(cairo.Region([cairo.RectangleInt(*r) for r in rs]))
        return rs
    except Exception as exc:  # old GDK / pycairo without Region: just blend
        print(f"capstan: opaque region unavailable ({exc})", file=sys.stderr)
        return []


def track(win: Any, is_opaque: Callable[[], bool] | bool = True,
          corner: Callable[[], float] | float = 0.0) -> Callable[[], list[Rect]]:
    """Keep `win`'s opaque region right across realize / resize / style changes.
    Returns a refresh() to call after a theme change."""
    def refresh(*_a: Any) -> list[Rect]:
        o = is_opaque() if callable(is_opaque) else bool(is_opaque)
        c = corner() if callable(corner) else float(corner)
        return apply(win, o, c)

    for sig in ("realize", "size-allocate", "style-updated", "map"):
        try:
            win.connect_after(sig, refresh)
        except Exception:
            pass
    return refresh
