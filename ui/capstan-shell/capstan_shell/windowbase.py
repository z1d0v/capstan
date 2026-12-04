"""Shared pieces of the shell's layer-shell windows: namespaces, margins,
lazy module handles, opaque-region helpers and the press-then-dispatch timing.
"""
from __future__ import annotations

from typing import Any

from .display import _gi

# The ChromeApp that owns a window. Not imported: chrome imports the window
# modules, so a type-only import would close a cycle.
ChromeAppT = Any


def _lockscreen():
    from . import lockscreen as m
    return m


def _aod():
    from . import aod as m
    return m


def _shade():
    from . import shade as m
    return m


BAR_NAMESPACE = "capstan-bar"


SHADE_NAMESPACE = "capstan-shade"


LOCK_NAMESPACE = "capstan-lock"


def shade_layer_geometry(bar_h: int = 0) -> tuple[int, int, int]:
    """(top_margin, exclusive_zone, screen_y) for the shade layer surface.

    Full-screen overlay at (0, 0). exclusive_zone -1 ignores the bar's
    reserved zone so the shade covers the status bar; the shade draws
    its own clock/battery header. Nothing is visible above it.
    `bar_h` is accepted for call-site compatibility and is unused.
    """
    return 0, -1, 0


def shade_top_margin_px(bar_h: int = 0) -> int:
    """Logical-px top margin for the shade layer surface. Always 0."""
    return shade_layer_geometry(bar_h)[0]


def power_menu_top_margin_px() -> int:
    """Logical-px top margin for the power-menu surface.

    The power menu has no extra bar-height margin, so it does not get
    the shade's doubled offset. It sits on the overlay layer with
    exclusive_zone 0; Hyprland may still place it below the bar zone.
    """
    return 0


def lock_top_margin_px() -> int:
    """Logical-px top margin for the lock surface. Always 0 (full screen)."""
    return _lockscreen().lock_layer_geometry()[0]


def _opaque():
    from capstan_ui import opaque

    return opaque


def _bg_is_solid() -> bool:
    from capstan_ui import opaque, style

    return opaque.solid(style.FULL_BG)


POWER_DISPATCH_AFTER_DRAW_MS = 34   # ~2 frames at 60 Hz after the pressed frame was drawn


POWER_DISPATCH_FALLBACK_MS = 300    # dispatch anyway if no draw happens (window hidden)


class _DrawThenDispatch:
    """Start a power action only after the frame with its pressed (gold) button
    has been drawn: arm() queues the redraw, the window's draw handler calls
    drawn() after painting the highlight, and the action runs a couple of frames
    later (so the compositor has the highlighted frame). The highlight is still
    on screen when the process begins."""

    def __init__(self) -> None:
        self.fn = None
        self.glib = None
        self._drawn = False

    @property
    def pending(self) -> bool:
        return self.fn is not None

    def arm(self, glib, queue_draw, fn) -> None:  # noqa: ANN001
        if self.fn is not None:
            return
        self.fn, self.glib, self._drawn = fn, glib, False
        queue_draw()
        glib.timeout_add(POWER_DISPATCH_FALLBACK_MS, self._fire)

    def drawn(self) -> None:
        if self.fn is None or self._drawn:
            return
        self._drawn = True
        self.glib.timeout_add(POWER_DISPATCH_AFTER_DRAW_MS, self._fire)

    def _fire(self) -> bool:
        fn, self.fn = self.fn, None
        if fn is not None:
            fn()
        return False


def _glib_of(win):  # noqa: ANN001, ANN202
    g = getattr(win, "_glib", None)
    return g if g is not None else _gi()[2]


class _PressWashMixin:
    """Touch-down pressed state for a modal window with a few buttons: the shared
    accent wash (same look as a pressed draw_action_button), cancelled on slide-off
    or a move past the tap slop. Subclasses give _press_hits(x, y) -> rect | None."""

    _press_rect = None
    _press_xy = (0.0, 0.0)
    _PRESS_SLOP = 16.0

    def _press_hits(self, x: float, y: float):
        return None

    def _press_set(self, rect) -> None:
        if rect == self._press_rect:
            return
        old, self._press_rect = self._press_rect, rect
        k = self.scale if self.scale > 0 else 1.0
        for r in (old, rect):
            if r is not None:
                x, y, w, h = r
                self.da.queue_draw_area(int(x * k) - 1, int(y * k) - 1, int(w * k) + 3, int(h * k) + 3)

    def _paint_press(self, cr) -> None:
        if self._press_rect is not None and not self._paint_pressed_button(cr, self._press_rect):
            from capstan_ui.controls import paint_press_wash

            paint_press_wash(cr, self._press_rect)

    def _paint_pressed_button(self, cr, rect) -> bool:  # noqa: ANN001
        """Subclasses redraw a pad-style button in the accent fill; False = wash."""
        return False

    def _on_press_down(self, _w, ev) -> bool:
        if self._dispatch_pending():
            return True   # a power action is starting: its button stays pressed
        x, y = self._to_design(ev)
        self._press_xy = (x, y)
        self._press_set(self._press_hits(x, y))
        return True

    def _on_press_motion(self, _w, ev) -> bool:
        if self._press_rect is None or self._dispatch_pending():
            return True
        x, y = self._to_design(ev)
        x0, y0 = self._press_xy
        if abs(x - x0) > self._PRESS_SLOP or abs(y - y0) > self._PRESS_SLOP or self._press_hits(x, y) != self._press_rect:
            self._press_set(None)
        return True

    def _on_press_touch(self, w, ev) -> bool:
        try:
            from gi.repository import Gdk
        except Exception:
            return False
        t = ev.get_event_type()
        if t == Gdk.EventType.TOUCH_BEGIN:
            return self._on_press_down(w, ev)
        if t == Gdk.EventType.TOUCH_UPDATE:
            return self._on_press_motion(w, ev)
        if t == Gdk.EventType.TOUCH_END:
            return self._release_wash(w, ev)
        if t == Gdk.EventType.TOUCH_CANCEL:
            if not self._dispatch_pending():
                self._press_set(None)
        return True

    def _dispatch_pending(self) -> bool:
        d = getattr(self, "_dispatch", None)
        return bool(d is not None and d.pending)

    def _release_wash(self, w, ev) -> bool:
        self._press_set(None)
        return self._on_release(w, ev)
