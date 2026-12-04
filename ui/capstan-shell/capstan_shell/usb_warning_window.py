"""The USB-connection warning window."""
from __future__ import annotations

from .display import _gi
from .windowbase import ChromeAppT, _PressWashMixin, _opaque


class UsbWarningWindow(_PressWashMixin):
    """Full-screen dim card for a USB DAC with no volume control."""

    def __init__(self, scale: float, logical_w: int, logical_h: int, app: ChromeAppT) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.logical_h = logical_h
        self.app = app
        self.device = ""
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
            from capstan_ui import layers
            layer.init_for_window(win)
            layer.set_namespace(win, "capstan-usb-warning")
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_OSD))
            layer.set_anchor(win, layer.Edge.TOP, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.RIGHT, True)
            layer.set_anchor(win, layer.Edge.BOTTOM, True)
            layer.set_margin(win, layer.Edge.TOP, 0)
            layer.set_exclusive_zone(win, 0)
            try:
                layer.set_keyboard_mode(win, layer.KeyboardMode.ON_DEMAND)
            except Exception:
                pass
        da = Gtk.DrawingArea()
        da.set_size_request(logical_w, logical_h)
        da.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                      | Gdk.EventMask.BUTTON_MOTION_MASK | Gdk.EventMask.TOUCH_MASK)
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", self._on_press_down)
        da.connect("motion-notify-event", self._on_press_motion)
        da.connect("button-release-event", self._release_wash)
        da.connect("touch-event", self._on_press_touch)
        win.add(da)
        win.connect("key-press-event", self._on_key)
        self.win = win
        self.refresh_opaque = _opaque().track(win, False)
        self.da = da

    def _to_design(self, ev) -> tuple[float, float]:
        return ev.x / self.scale, ev.y / self.scale

    def present(self, device: str = "") -> None:
        self.device = device or ""
        self.open = True
        self.win.show_all()
        self.da.queue_draw()

    def redraw(self) -> None:
        if self.open:
            self.da.queue_draw()

    def withdraw(self) -> None:
        self.open = False
        self.win.hide()

    def _on_draw(self, _w, cr) -> bool:
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        from .usb_warning import draw_fixed_output_warning
        draw_fixed_output_warning(
            cr, device=self.device, width=float(self.logical_w), height=float(self.logical_h),
        )
        self._paint_press(cr)
        return False

    def _paint_pressed_button(self, cr, rect) -> bool:  # noqa: ANN001
        """The OK button is already accent-filled: pressed adds the text-colour ring."""
        from capstan_ui.controls import paint_press_ring

        from .usb_warning import ok_radius
        paint_press_ring(cr, rect, ok_radius())
        return True

    def _press_hits(self, x: float, y: float):
        from .usb_warning import hit_ok, ok_rect
        w, h = float(self.logical_w), float(self.logical_h)
        return tuple(ok_rect(w, h)) if hit_ok(x, y, width=w, height=h) else None

    def _release_wash(self, w, ev) -> bool:
        self._press_set(None)
        return self._on_release(w, ev)

    def _on_key(self, _w, ev) -> bool:
        if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
            self.app.note_activity()
        key = getattr(ev, "keyval", 0)
        if key in (0xFF1B, 0xFF08, 0xFF0D, 0x20, 0x1008FF26):
            self.app.dismiss_usb_warning()
            return True
        return False

    def _on_release(self, _w, ev) -> bool:
        if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
            self.app.note_activity()
        from .usb_warning import hit_ok
        x, y = self._to_design(ev)
        if hit_ok(x, y, width=float(self.logical_w), height=float(self.logical_h)):
            self.app.dismiss_usb_warning()
            return True
        return True
