"""Pixel-exact blits under the window's scale (GTK buffer scale x UI scale).

A surface whose device scale equals the context's user->pixel scale and that
sits on a whole pixel is copied 1:1 by pixman (no bilinear filtering). Used by
cover thumbnails and the scroll-strip tiles (listcache).
"""
from __future__ import annotations

import cairo


def pixel_scale(cr: cairo.Context) -> float:
    """User units -> target pixels, or 0.0 if the transform is not a plain uniform scale."""
    m = cr.get_matrix()
    if abs(m.xy) > 1e-9 or abs(m.yx) > 1e-9 or abs(m.xx - m.yy) > 1e-9 or m.xx <= 0:
        return 0.0
    ds = cr.get_target().get_device_scale()
    if abs(ds[0] - ds[1]) > 1e-9:
        return 0.0
    return m.xx * ds[0]


def snap(cr: cairo.Context, x: float, y: float, p: float) -> tuple[float, float]:
    """User point nearest to (x, y) that lands on a whole target pixel."""
    ds = cr.get_target().get_device_scale()[0]
    dx, dy = cr.user_to_device(x, y)
    px, py = dx * ds, dy * ds
    return x + (round(px) - px) / p, y + (round(py) - py) / p


def blit(cr: cairo.Context, surf: cairo.ImageSurface, x: float, y: float, p: float) -> None:
    """Copy `surf` (rendered at p pixels per user unit) with its top-left snapped near (x, y)."""
    surf.set_device_scale(p, p)
    ux, uy = snap(cr, x, y, p)
    cr.set_source_surface(surf, ux, uy)
    cr.rectangle(ux, uy, surf.get_width() / p, surf.get_height() / p)
    cr.fill()
