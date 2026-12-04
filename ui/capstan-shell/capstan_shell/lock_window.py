"""The lock screen's full-screen layer-shell window."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .lockscreen import LockState

from capstan_ui import layers
from .display import _gi
from .windowbase import LOCK_NAMESPACE, _bg_is_solid, _lockscreen, _opaque


class LockWindow:
    """Full-screen overlay that covers the bar and swallows touch."""

    def __init__(self, scale: float, logical_w: int, logical_h: int) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.logical_h = logical_h
        self.state = _lockscreen().LockState()
        self.open = False
        top_margin, exclusive = _lockscreen().lock_layer_geometry()
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_app_paintable(True)
        win.set_accept_focus(False)
        try:
            visual = win.get_screen().get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
        except Exception:
            pass
        win.set_default_size(logical_w, logical_h)
        win.set_size_request(logical_w, logical_h)
        if layer is not None:
            layer.init_for_window(win)
            layer.set_namespace(win, LOCK_NAMESPACE)
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_LOCK))
            layer.set_anchor(win, layer.Edge.TOP, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.RIGHT, True)
            layer.set_anchor(win, layer.Edge.BOTTOM, True)
            layer.set_margin(win, layer.Edge.TOP, top_margin)
            layer.set_exclusive_zone(win, exclusive)
            try:
                layer.set_keyboard_mode(win, layer.KeyboardMode.NONE)
            except Exception:
                pass
        da = Gtk.DrawingArea()
        da.set_size_request(logical_w, logical_h)
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.TOUCH_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", self._swallow)
        da.connect("button-release-event", self._swallow)
        da.connect("motion-notify-event", self._swallow)
        da.connect("touch-event", self._swallow)
        win.add(da)
        self.win = win
        # Opaque when the theme bg is solid (sway+pixman blends otherwise).
        self.refresh_opaque = _opaque().track(win, _bg_is_solid)
        self.da = da

    def present(self, state: LockState) -> None:
        self.state = state
        self.open = True
        self.win.show_all()
        self.da.queue_draw()

    def redraw(self, state: LockState | None = None) -> None:
        if state is not None:
            self.state = state
        if self.open:
            self.da.queue_draw()

    def withdraw(self) -> None:
        self.open = False
        self.win.hide()

    def _on_draw(self, _w, cr) -> bool:
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        draw_lock_screen = _lockscreen().draw_lock_screen
        draw_lock_screen(cr, self.state)
        return False

    def _swallow(self, *_args) -> bool:
        # Hold grabs the keys; this surface also eats every touch so nothing
        # under the lock (bar, shade, tiles) can be used.
        return True
