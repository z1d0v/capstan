"""One home tile window's state and input: draw, tap and drag."""
from __future__ import annotations

import sys
from typing import Any, Callable

from .data import NowPlaying
from .draw import draw_library_tile, draw_nowplaying_tile, draw_tile_toast
from .launch import dispatch_tile_action, is_drag, route_tile_tap
from .sources import SourceState


def _gi():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk

    layer = None
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell as layer
    except (ValueError, ImportError):
        layer = None
    return Gtk, Gdk, GLib, Gio, layer


class Tile(object):
    """Gtk.DrawingArea that redraws only when its model changes."""

    def __init__(self, kind: str, width: int, height: int, scale: float = 1.0) -> None:
        Gtk, Gdk, GLib, Gio, layer = _gi()
        self.kind = kind
        # Tiles are designed at 720x1280. `scale` maps design px to the
        # compositor's logical px (e.g. 2/3 with Hyprland scale 1.5).
        self.scale = scale if scale > 0 else 1.0
        self.stats: dict[str, Any] | None = None
        self.nowplaying = NowPlaying()
        self.toast = ""
        self._toast_id = 0
        da = Gtk.DrawingArea()
        da.set_size_request(round(width * self.scale), round(height * self.scale))
        da.set_app_paintable(True)
        da.connect("draw", self._on_draw)
        self.widget = da
        self._width = width
        self._height = height
        self.on_open: Callable[[str], None] | None = None
        self.on_play_pause: Callable[[], None] | None = None
        self.on_stream: Callable[[], None] | None = None
        # Home windows (capstan_widgets.draw): this window's band y, whether the
        # Now playing block shows, the sources and the streaming source line.
        self.top = 0
        self.show_nowplaying = True
        self.sources = SourceState()
        self.source_line = ""
        self._press: tuple[float, float] | None = None
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.TOUCH_MASK
            | Gdk.EventMask.BUTTON_MOTION_MASK
        )
        da.connect("motion-notify-event", self._on_motion)
        da.connect("button-press-event", self._on_press)
        da.connect("button-release-event", self._on_release)
        da.connect("touch-event", self._on_touch)

    def _on_draw(self, widget, cr) -> bool:  # noqa: ANN001
        # A draw handler must never raise (GTK would log a traceback on every
        # frame and leave the tile half painted): log once per tile instead.
        try:
            self._draw(cr)
            if getattr(self, "_pressed_tile", False):
                from capstan_ui.controls import paint_press_wash

                paint_press_wash(cr, self._press_rect())
        except Exception as exc:
            if not getattr(self, "_draw_error_logged", False):
                self._draw_error_logged = True
                print(f"capstan-widgets: {self.kind} tile draw failed, skipped ({type(exc).__name__}: {exc})",
                      file=sys.stderr, flush=True)
        return False

    def _draw(self, cr) -> None:  # noqa: ANN001
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        if self.kind in ("nowplaying", "sources"):
            from capstan_player import audio_status

            from .draw import draw_home_window

            draw_home_window(cr, self.kind, top=self.top, nowplaying=self.show_nowplaying, np=self.nowplaying,
                             stats=self.stats, src=self.sources, source=self.source_line,
                             audio=audio_status.read() if self.kind == "nowplaying" else None)
            if self.toast:
                draw_tile_toast(cr, self.toast, self._width, self._height)
            return
        if self.kind == "library":
            draw_library_tile(cr, self.stats, self._width, self._height)
        elif self.kind == "launcher":
            from .draw import draw_player_launcher

            draw_player_launcher(cr, self._width, self._height, variant=getattr(self, "variant", "gold-1"))
        else:
            from capstan_player import audio_status
            draw_nowplaying_tile(cr, self.nowplaying, self._width, self._height, audio=audio_status.read())
            if self.toast:
                draw_tile_toast(cr, self.toast, self._width, self._height)

    def _press_rect(self) -> tuple[float, float, float, float]:
        """The pressed element: a home row or the Now playing block, else the whole tile."""
        if self.kind in ("nowplaying", "sources") and self._press is not None:
            from .draw import press_rect

            rect = press_rect(self.kind, *self._press, top=self.top, nowplaying=self.show_nowplaying,
                              np=self.nowplaying, src=self.sources)
            if rect is not None:
                return rect
        return (0.0, 0.0, float(self._width), float(self._height))

    def _event_xy(self, event) -> tuple[float, float]:  # noqa: ANN001
        return event.x / self.scale, event.y / self.scale

    def _on_press(self, widget, event) -> bool:  # noqa: ANN001
        if getattr(event, "button", 1) != 1:
            return False
        self._press = self._event_xy(event)
        self._set_tile_pressed(True)
        return True

    def _on_motion(self, widget, event) -> bool:  # noqa: ANN001
        if self._press is not None and is_drag(*self._press, *self._event_xy(event)):
            self._set_tile_pressed(False)  # a mouse drag cancels the wash like a touch drag
        return False

    def _set_tile_pressed(self, on: bool) -> None:
        """Touch-down wash over a tappable tile (the shared accent wash), off again on
        release, cancel or once the touch turns into a drag."""
        if on:
            on = self._route(*self._press) is not None
        if on != getattr(self, "_pressed_tile", False):
            self._pressed_tile = on
            self.widget.queue_draw()

    def _on_release(self, widget, event) -> bool:  # noqa: ANN001
        if getattr(event, "button", 1) != 1 or self._press is None:
            return False
        x0, y0 = self._press
        self._press = None
        self._set_tile_pressed(False)
        x, y = self._event_xy(event)
        if is_drag(x0, y0, x, y):
            return False
        return self._route_tap(x, y)

    def _on_touch(self, widget, event) -> bool:  # noqa: ANN001
        typ = event.get_event_type()
        from gi.repository import Gdk

        if typ == Gdk.EventType.TOUCH_BEGIN:
            self._press = self._event_xy(event)
            self._set_tile_pressed(True)
            return True
        if typ == Gdk.EventType.TOUCH_UPDATE and self._press is not None:
            if is_drag(*self._press, *self._event_xy(event)):
                self._set_tile_pressed(False)
        if typ == Gdk.EventType.TOUCH_CANCEL:
            self._press = None
            self._set_tile_pressed(False)
        if typ == Gdk.EventType.TOUCH_END:
            if self._press is None:
                return False
            x0, y0 = self._press
            self._press = None
            self._set_tile_pressed(False)
            x, y = self._event_xy(event)
            if is_drag(x0, y0, x, y):
                return False
            return self._route_tap(x, y)
        return typ in (Gdk.EventType.TOUCH_UPDATE, Gdk.EventType.TOUCH_CANCEL)

    def _route(self, x: float, y: float) -> tuple[str, str] | None:
        return route_tile_tap(
            self.kind,
            x,
            y,
            self._width,
            self._height,
            np=self.nowplaying if self.kind in ("nowplaying", "sources") else None,
            top=self.top,
            show_nowplaying=self.show_nowplaying,
            src=self.sources,
        )

    def _route_tap(self, x: float, y: float) -> bool:
        return dispatch_tile_action(
            self._route(x, y),
            on_open=self.on_open,
            on_play_pause=self.on_play_pause,
            on_stream=self.on_stream,
        )

    def set_stats(self, stats: dict[str, Any] | None) -> None:
        self.stats = stats
        self.widget.queue_draw()

    def set_nowplaying(self, np: NowPlaying) -> None:
        self.nowplaying = np
        self.widget.queue_draw()

    def set_home(self, np: NowPlaying, src: SourceState, source_line: str = "") -> bool:
        """The home windows' model (Now playing track, sources, source line).
        Redraws only on a change; True when it changed."""
        if (np, src, source_line) == (self.nowplaying, self.sources, self.source_line):
            return False
        self.nowplaying, self.sources, self.source_line = np, src, source_line
        self.widget.queue_draw()
        return True

    def show_toast(self, text: str, ms: int = 2000) -> None:
        """Short opaque toast on this tile. Empty text clears it."""
        Gtk, Gdk, GLib, Gio, layer = _gi()
        if self._toast_id and GLib is not None:
            try:
                GLib.source_remove(self._toast_id)
            except Exception:
                pass
            self._toast_id = 0
        self.toast = (text or "").strip()
        self.widget.queue_draw()
        if self.toast and GLib is not None:
            def _clear() -> bool:
                self.toast = ""
                self._toast_id = 0
                self.widget.queue_draw()
                return False
            self._toast_id = GLib.timeout_add(int(ms), _clear)

    def resize(self, width: int, height: int) -> tuple[int, int]:
        """Update the design size and GTK request after a live theme switch."""
        self._width = int(width)
        self._height = int(height)
        lw = round(self._width * self.scale)
        lh = round(self._height * self.scale)
        widget = getattr(self, "widget", None)
        if widget is not None and hasattr(widget, "set_size_request"):
            widget.set_size_request(lw, lh)
            if hasattr(widget, "queue_draw"):
                widget.queue_draw()
        return (lw, lh)
