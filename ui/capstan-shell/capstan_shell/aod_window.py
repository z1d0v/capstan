"""The always-on display's full-screen layer-shell window."""
from __future__ import annotations

from capstan_ui import layers
from .display import _gi
from .windowbase import ChromeAppT, _aod, _bg_is_solid, _opaque


class AodWindow:
    """Full-screen always-on overlay. Any touch or key dismisses it."""

    def __init__(self, scale: float, logical_w: int, logical_h: int, app: ChromeAppT) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.logical_h = logical_h
        self.app = app
        self.state = _aod().AodState()
        self.open = False
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_app_paintable(True)
        win.set_accept_focus(True)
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
            layer.set_namespace(win, "capstan-aod")
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_LOCK))
            layer.set_anchor(win, layer.Edge.TOP, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.RIGHT, True)
            layer.set_anchor(win, layer.Edge.BOTTOM, True)
            layer.set_margin(win, layer.Edge.TOP, 0)
            layer.set_exclusive_zone(win, -1)
            try:
                layer.set_keyboard_mode(win, layer.KeyboardMode.ON_DEMAND)
            except Exception:
                pass
        da = Gtk.DrawingArea()
        da.set_size_request(logical_w, logical_h)
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.TOUCH_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", self._on_input)
        da.connect("button-release-event", self._on_input)
        da.connect("touch-event", self._on_input)
        win.connect("key-press-event", self._on_input)
        win.add(da)
        self.win = win
        # Opaque when the theme bg is solid (sway+pixman blends otherwise).
        self.refresh_opaque = _opaque().track(win, _bg_is_solid)
        self.da = da

    def present(self, state) -> None:
        self.state = state
        self.open = True
        self.win.show_all()
        self.da.queue_draw()

    def redraw(self, state=None) -> None:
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
        _aod().draw_aod(cr, self.state)
        return False

    def _on_input(self, *_args) -> bool:
        if self.app is not None:
            self.app.dismiss_aod()
        return True
