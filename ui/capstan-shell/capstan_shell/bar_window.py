"""The status bar's layer-shell window (top layer, exclusive zone)."""
from __future__ import annotations

from datetime import datetime

from capstan_ui import layers
from .display import _gi
from .statusbar import BarState, SwipeTracker, clock_24h, draw_status_bar, exclusive_zone_px, volume_route_damage_area
from .windowbase import BAR_NAMESPACE, _bg_is_solid, _opaque


def placeholder_bar_state(now: datetime | None = None) -> BarState:
    """Clock only. Battery, hold, route, volume, radios and format stay
    empty until _start_rest() runs on the main loop."""
    return BarState(
        clock=clock_24h(now),
        format=None,
        route="none",
        volume=0,
        muted=False,
        hold=False,
        battery=None,
        charging=False,
    )


def draw_bar_window(cr, scale: float, state: BarState) -> None:
    """The bar window's paint. The window is round(60 x scale) logical px tall,
    which can be a fraction taller than the scaled bar (38 vs 37.5 at 1.6):
    fill it with the active theme's background first so the surface really is
    opaque and matches the theme even before style.retheme() runs."""
    from capstan_ui import style, theme

    style.set_source(cr, theme.current().color("bg"))
    cr.paint()
    if scale != 1.0:
        cr.scale(scale, scale)
    draw_status_bar(cr, state)


class BarWindow:
    def __init__(self, scale: float, logical_w: int, on_swipe_down, on_redraw=None) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.on_swipe_down = on_swipe_down
        self.on_pull = None  # (phase, x, y design px) -> shade sheet; set by ChromeApp
        self.on_activity = None
        self.state = placeholder_bar_state()
        self.swipe = SwipeTracker(threshold=36 * self.scale)
        ez = exclusive_zone_px(self.scale)
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_app_paintable(True)
        try:
            visual = win.get_screen().get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
        except Exception:
            pass
        win.set_default_size(logical_w, ez)
        win.set_size_request(logical_w, ez)
        if layer is not None:
            layer.init_for_window(win)
            layer.set_namespace(win, BAR_NAMESPACE)
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_STATUS_BAR))
            layer.set_anchor(win, layer.Edge.TOP, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.RIGHT, True)
            layer.set_exclusive_zone(win, ez)
            layer.set_keyboard_mode(win, layer.KeyboardMode.NONE)
        da = Gtk.DrawingArea()
        da.set_size_request(logical_w, ez)
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.TOUCH_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", self._on_press)
        da.connect("button-release-event", self._on_release)
        da.connect("motion-notify-event", self._on_motion)
        da.connect("touch-event", self._on_touch)
        win.add(da)
        self.win = win
        # Opaque when the theme bg is solid (sway+pixman blends otherwise).
        self.refresh_opaque = _opaque().track(win, _bg_is_solid)
        self.da = da

    def show(self) -> None:
        self.win.show_all()
        self.da.queue_draw()

    def redraw(self) -> None:
        """Repaint the full bar strip (used on live theme changes when BarState
        itself did not change)."""
        self.da.queue_draw()

    def set_state(self, state: BarState) -> None:
        """Update the bar. Identical state is a no-op (audio.json is rewritten
        unchanged every couple of seconds). A volume/route-only change damages
        just that cluster; anything else repaints the bar window (already a strip).
        """
        prev = self.state
        if state == prev:
            return
        self.state = state
        area = volume_route_damage_area(prev, state, self.logical_w)
        if area is None:
            self.da.queue_draw()
            return
        k = self.scale if self.scale > 0 else 1.0
        x, y, w, h = area
        self.da.queue_draw_area(int(x * k) - 1, int(y * k) - 1, int(w * k) + 3, int(h * k) + 3)

    def _on_draw(self, _w, cr) -> bool:
        draw_bar_window(cr, self.scale, self.state)
        return False

    def _on_press(self, _w, ev) -> bool:
        if self.on_activity:
            self.on_activity()
        from capstan_ui.edges import edge_band_px, in_system_edge_band

        # Bar events are logical px; the system band is 28 design/panel px.
        self._edge_start = in_system_edge_band(ev.y, self.logical_h if hasattr(self, "logical_h") else 1e9,
                                              band=edge_band_px(self.scale))
        # The bar window is only the top strip, so only the top band applies.
        self._edge_start = ev.y < edge_band_px(self.scale)
        self.swipe.start(ev.x, ev.y)
        if self.on_pull:
            self.on_pull("begin", ev.x / self.scale, ev.y / self.scale)
        return True

    def _on_motion(self, _w, ev) -> bool:
        self.swipe.move(ev.x, ev.y)
        if self.on_pull:
            self.on_pull("move", ev.x / self.scale, ev.y / self.scale)
        return True

    def _on_release(self, _w, ev) -> bool:
        self.swipe.move(ev.x, ev.y)
        direction = self.swipe.end()
        if self.on_pull:
            # The shade sheet follows the finger from the first pixel, also from
            # the top edge band: no edge swipe is ignored any more.
            self.on_pull("end", ev.x / self.scale, ev.y / self.scale)
            return True
        if getattr(self, "_edge_start", False):
            return True  # ignore the system-edge swipe; taps have no swipe result
        if direction == "down" and self.on_swipe_down:
            self.on_swipe_down()
        return True

    def _on_touch(self, _w, ev) -> bool:
        try:
            from gi.repository import Gdk as _Gdk
        except Exception:
            return False
        t = ev.get_event_type()
        if t == _Gdk.EventType.TOUCH_BEGIN:
            return self._on_press(_w, ev)
        if t == _Gdk.EventType.TOUCH_UPDATE:
            return self._on_motion(_w, ev)
        if t == _Gdk.EventType.TOUCH_END:
            return self._on_release(_w, ev)
        if t == _Gdk.EventType.TOUCH_CANCEL:
            if self.swipe.active:
                self.swipe.end()
            if self.on_pull:
                self.on_pull("end", self.swipe.last_x / self.scale, self.swipe.last_y / self.scale)
            return True
        return False
