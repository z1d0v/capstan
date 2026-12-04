"""The power menu's layer-shell window."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .shade import ShadeModel

from capstan_ui import layers
from .display import _gi
from .windowbase import ChromeAppT, _DrawThenDispatch, _PressWashMixin, _glib_of, _opaque, _shade, power_menu_top_margin_px


class PowerMenuWindow(_PressWashMixin):
    def __init__(self, scale: float, logical_w: int, logical_h: int, app: ChromeAppT) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.logical_h = logical_h
        self.app = app
        self.model = _shade().ShadeModel()
        self.open = False
        self._glib = GLib
        self._dispatch = _DrawThenDispatch()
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
            layer.set_namespace(win, _shade().POWER_MENU_NAMESPACE)
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_OSD))
            layer.set_anchor(win, layer.Edge.TOP, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.RIGHT, True)
            layer.set_anchor(win, layer.Edge.BOTTOM, True)
            # No bar-height top margin (that would double the exclusive-zone
            # offset, the same bug the shade had). exclusive_zone 0 still
            # lets Hyprland place this below the bar zone.
            layer.set_margin(win, layer.Edge.TOP, power_menu_top_margin_px())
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
        # Scrim is translucent: never claim an opaque region.
        self.refresh_opaque = _opaque().track(win, False)
        self.da = da

    def _to_design(self, ev) -> tuple[float, float]:
        return ev.x / self.scale, ev.y / self.scale

    def present(self, model: ShadeModel) -> None:
        self.model = model
        self.open = True
        self.win.show_all()
        self.da.queue_draw()

    def redraw(self, model: ShadeModel | None = None) -> None:
        if model is not None:
            self.model = model
        if self.open:
            self.da.queue_draw()

    def withdraw(self) -> None:
        self.open = False
        self._press_set(None)
        from dataclasses import replace
        self.model = replace(self.model, confirm=None)
        self.win.hide()

    def _on_draw(self, _w, cr) -> bool:
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        draw_power_menu = _shade().draw_power_menu
        draw_power_menu(cr, self.model)
        self._paint_press(cr)
        self._dispatch.drawn()   # a pending power action may start now
        return False

    def _rid_at_rect(self, rect):  # noqa: ANN001, ANN202
        for rid, r in _shade().layout_power_menu(self.model).hits:
            if tuple(r) == tuple(rect):
                return rid
        return None

    def _paint_pressed_button(self, cr, rect) -> bool:  # noqa: ANN001
        return _shade().paint_pressed_button(cr, self.model, self._rid_at_rect(rect), rect, menu=True)

    def _press_hits(self, x: float, y: float):
        for rid, rect in _shade().layout_power_menu(self.model).hits:
            if rid not in ("panel", "scrim") and rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]:
                return rect
        return None

    def _release_wash(self, w, ev) -> bool:
        if self._dispatch.pending:
            return True
        x, y = self._to_design(ev)
        rid = _shade().hit_power_menu(self.model, x, y)
        if (_shade().starts_power_action(self.model, rid) and self._press_rect is not None
                and self._rid_at_rect(self._press_rect) == rid):
            # Keep the button gold: repaint with the highlight, then start the action.
            if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
                self.app.note_activity()
            self._dispatch.arm(_glib_of(self), self.da.queue_draw, lambda: self.app.handle_power_tap(rid))
            return True
        self._press_set(None)
        return self._on_release(w, ev)

    def _on_key(self, _w, ev) -> bool:
        if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
            self.app.note_activity()
        key = getattr(ev, "keyval", 0)
        if key in (0xFF1B, 0xFF08, 0x1008FF26):
            self.app.close_power_menu()
            return True
        return False

    def _on_release(self, _w, ev) -> bool:
        if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
            self.app.note_activity()
        x, y = self._to_design(ev)
        rid = _shade().hit_power_menu(self.model, x, y)
        if rid == "scrim":
            self.app.close_power_menu()
            return True
        self.app.handle_power_tap(rid)
        return True
