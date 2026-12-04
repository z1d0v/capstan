"""The quick-settings shade's layer-shell window."""
from __future__ import annotations

import math
import sys
from typing import TYPE_CHECKING
from capstan_ui import config as _config

if TYPE_CHECKING:
    from .shade import ShadeModel

from capstan_ui import layers
from .display import _gi
from .statusbar import BarState, SwipeTracker
from .windowbase import ChromeAppT, SHADE_NAMESPACE, _DrawThenDispatch, _glib_of, _opaque, _shade, shade_layer_geometry


class ShadeWindow:
    def __init__(self, scale: float, logical_w: int, logical_h: int, bar_h: int, app: ChromeAppT) -> None:
        Gtk, Gdk, GLib, layer = _gi()
        self.scale = scale if scale > 0 else 1.0
        self.logical_w = logical_w
        self.logical_h = logical_h
        self.bar_h = bar_h
        self.app = app
        self.model = _shade().ShadeModel()
        self.bar = BarState()
        self._glib = GLib
        self._dispatch = _DrawThenDispatch()
        self.open = False
        from capstan_ui.framecache import FrameCache

        self.frames = FrameCache()
        self._drag_brightness = False
        self._edge_kind = None
        self.swipe = SwipeTracker(threshold=36)
        self.pull = _shade().ShadePull(self._pull_show, self._pull_hide, self._pull_travel)
        self._tick_id = 0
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
            layer.set_namespace(win, SHADE_NAMESPACE)
            layer.set_layer(win, layers.gtk_layer(layer, layers.LAYER_SHADE))
            layer.set_anchor(win, layer.Edge.TOP, True)
            layer.set_anchor(win, layer.Edge.LEFT, True)
            layer.set_anchor(win, layer.Edge.RIGHT, True)
            layer.set_anchor(win, layer.Edge.BOTTOM, True)
            top_margin, exclusive, _y = shade_layer_geometry(bar_h)
            layer.set_margin(win, layer.Edge.TOP, top_margin)
            layer.set_exclusive_zone(win, exclusive)
            try:
                layer.set_keyboard_mode(win, layer.KeyboardMode.ON_DEMAND)
            except Exception:
                pass
        da = Gtk.DrawingArea()
        da.set_size_request(logical_w, logical_h)
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.TOUCH_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", self._on_press)
        da.connect("button-release-event", self._on_release)
        da.connect("motion-notify-event", self._on_motion)
        da.connect("touch-event", self._on_touch)
        win.add(da)
        win.connect("key-press-event", self._on_key)
        self.win = win
        # Scrim is translucent: never claim an opaque region.
        self.refresh_opaque = _opaque().track(win, False)
        self.da = da
        from gi.repository import GLib as _GLib
        from capstan_ui.presstime import MinPress

        self._minpress = MinPress(schedule=lambda ms, cb: _GLib.timeout_add(int(ms), cb))  # 90 ms minimum press

    def _to_design(self, ev) -> tuple[float, float]:
        return _shade().shade_event_to_design(ev.x, ev.y, self.scale)

    def cache_frame(self, model: ShadeModel | None = None, bar: BarState | None = None) -> None:
        """Pre-render the shade into one 720x1280 ARGB surface."""
        if model is not None:
            self.model = model
        if bar is not None:
            self.bar = bar
        try:
            _shade().capture_shade_frame(self.model, self.bar, self.frames)
            self._opaque_runs = _shade().frame_opaque_runs(self.frames.surface) \
                if getattr(self.frames, "surface", None) is not None else []
        except Exception as exc:
            print(f"capstan-shell: shade frame cache off ({exc})", file=sys.stderr)
            try:
                self.frames.clear()
            except Exception:
                pass

    def ensure_frame(self) -> bool:
        """Capture the frame only when the cached one is stale (shade-fps
        2026-11-23: a swipe used to re-render the whole shade on touch-down,
        stalling the first frames of every pull). True when it re-rendered."""
        try:
            if self.frames.valid(_shade().shade_frame_key(self.model, self.bar)):
                return False
        except Exception:
            pass
        self.cache_frame()
        return True

    _prewarm_id = 0
    _prewarm_state = None

    def prewarm(self, model: ShadeModel, bar: BarState) -> None:
        """While closed, keep the frame current in an idle slot so the next
        swipe starts on an already-rendered sheet. Coalesced: one pending
        capture holding the newest state; nothing when the frame is current."""
        if self.open:
            return
        try:
            if self.frames.valid(_shade().shade_frame_key(model, bar)):
                return
        except Exception:
            return
        self._prewarm_state = (model, bar)
        if self._prewarm_id:
            return

        def run() -> bool:
            self._prewarm_id = 0
            st, self._prewarm_state = self._prewarm_state, None
            if st is not None and not self.open:
                self.model, self.bar = st
                self.ensure_frame()
            return False

        try:
            self._prewarm_id = self._glib.idle_add(run, priority=self._glib.PRIORITY_LOW)
        except Exception:
            self._prewarm_id = 0

    def present(self, model: ShadeModel, bar: BarState) -> None:
        """OpenShade (capstan-input edge swipe, D-Bus): ease the shade open.
        A pull already under the finger, or an open shade, is left alone."""
        if self.open and (self.pull.animating or self.pull.resting_open):
            return
        self.model = model
        self.bar = bar
        self.ensure_frame()
        if self.pull.open_animated():
            self._animate()
        else:
            self.open = True
            self.win.show_all()
        self.da.queue_draw()

    # --- sheet: the shade follows the finger like a piece of paper -----------

    def _pull_travel(self) -> float:
        return _shade().shade_travel(self.model)

    def _pull_show(self) -> None:
        """Map the window for a pull: cached frame only, translated per frame."""
        self.open = True
        if not self.frames.valid(_shade().shade_frame_key(self.model, self.bar)):
            self.cache_frame()
        if not self._map_hooked:
            try:
                self.win.connect("map-event", self._on_map)   # shadefix: first frame right after map
            except Exception:
                pass
            self._map_hooked = True
        self.win.show_all()

    _map_hooked = False

    def _pull_hide(self) -> None:
        self.withdraw()

    def _on_map(self, *_a) -> bool:  # noqa: ANN002
        """Mapped (configure back): paint the sheet where the finger is now,
        full frame, and let any held move run."""
        self._sheet_prev = None
        self._sheet_key = None
        if self._pending_move is not None:
            self._flush_move()
        self.da.queue_draw()
        return False

    def prepare(self, model: ShadeModel, bar: BarState) -> None:
        """Fresh model + frame before a pull maps the window."""
        self.model, self.bar = model, bar
        self.ensure_frame()

    def _animate(self) -> None:
        if self._tick_id or not self.pull.animating:
            return

        def tick(_w, _clock) -> bool:  # noqa: ANN001
            self.pull.advance()
            if not self._same_sheet_pixels():   # ease tails land on the same pixels: skip
                self._sheet_queue()
            if not self.pull.animating:
                self._tick_id = 0
                return False
            return True

        try:
            self._tick_id = self.da.add_tick_callback(tick)
        except Exception:
            self._tick_id = 0
            self.da.queue_draw()

    def pull_event(self, phase: str, x: float, y: float) -> bool:
        """Drive the sheet from design-px touch phases. True when it moved."""
        if phase == "begin":
            self.pull.begin(x, y, 1 if self.pull.visible else 0)
            self._animate()
            return False
        if phase == "move":
            return self._move_soon(x, y)
        self._flush_move()
        pulled = self.pull.end(y)
        if pulled:
            self._animate()
            self.da.queue_draw()
        return pulled

    # Motion coalescing: touch and D-Bus pull events arrive faster than the
    # display refreshes; only the newest point per frame moves the sheet, from
    # the frame clock, and that frame paints once.
    _pending_move = None
    _move_tick = 0

    MOVE_TICK_FALLBACK_MS = 50   # a tick that has not run by then: move from a timer

    def _mapped(self) -> bool:
        try:
            return bool(self.open and self.win.get_mapped())
        except Exception:
            return bool(self.open)

    def _move_soon(self, x: float, y: float) -> bool:
        self._pending_move = (x, y)
        # shadefix 2026-11-23 (first pull drew nothing until lift): the window
        # maps inside the move that engages the pull (_pull_show). A tick on a
        # window that was never shown waits for a frame clock that does not
        # run yet, so the move that would map it never came - until `end`
        # flushed it. While unmapped, move now; ticks only once mapped.
        if not self._mapped():
            return self._flush_move()
        if self._move_tick:
            return True

        def tick(_w, _clock) -> bool:  # noqa: ANN001
            self._move_tick = 0
            self._flush_move()
            return False

        try:
            self._move_tick = self.da.add_tick_callback(tick)
            self.da.queue_draw()   # wake the frame clock
        except Exception:
            self._move_tick = 0
            return self._flush_move()
        self._arm_move_fallback()
        return True

    _move_fallback_id = 0

    def _arm_move_fallback(self) -> None:
        """If the frame clock stalls (configure not back yet, a frozen clock),
        the newest move still lands within MOVE_TICK_FALLBACK_MS."""
        glib = getattr(self, "_glib", None)
        if glib is None or self._move_fallback_id:
            return

        def fire() -> bool:
            self._move_fallback_id = 0
            if self._pending_move is not None:
                self._flush_move()
            return False

        try:
            self._move_fallback_id = glib.timeout_add(self.MOVE_TICK_FALLBACK_MS, fire)
        except Exception:
            self._move_fallback_id = 0

    def _flush_move(self) -> bool:
        pend, self._pending_move = self._pending_move, None
        if self._move_fallback_id and pend is not None:
            try:
                self._glib.source_remove(self._move_fallback_id)
            except Exception:
                pass
            self._move_fallback_id = 0
        if self._move_tick:
            try:
                self.da.remove_tick_callback(self._move_tick)
            except Exception:
                pass
            self._move_tick = 0
        if pend is None:
            return False
        moved = self.pull.move(*pend)
        if moved and not self._same_sheet_pixels():
            self._sheet_queue()
        return moved

    _sheet_key = None   # (edge, offset) in buffer pixels of the last queued sheet frame

    def _same_sheet_pixels(self) -> bool:
        """True when this move lands on exactly the pixels already queued
        (sub-pixel finger jitter, a held finger): no repaint, no new buffer,
        no opaque-region update. Motion mode only (the dim follows progress
        otherwise); a resting sheet always repaints."""
        if not self.motion_lite() or self._sheet_resting():
            self._sheet_key = None
            return False
        sh = self.pull.sheet
        try:
            dev = float(self.da.get_scale_factor() or 1)
        except Exception:
            dev = 1.0
        k = (self.scale if self.scale > 0 else 1.0) * dev
        travel = sh.travel or self._pull_travel()
        key = (_shade().sheet_edge_px(sh.shown(), travel, k), _shade().sheet_offset_px(sh.shown(), travel, k))
        if key == self._sheet_key:
            return True
        self._sheet_key = key
        return False

    # --- motion mode (keeps the shade swipe at full frame rate) -------------
    # While the sheet moves there is no full-screen dim: below the sheet is
    # transparent, the sheet's solid parts are an opaque region (sway culls the
    # layers underneath) and only rows down to the sheet edge are damaged. The
    # dim appears once, when the sheet rests open. CAPSTAN_SHADE_MOTION_SCRIM=1
    # restores the old full-screen dim during motion.
    _opaque_runs: list = []
    _sheet_prev = None       # last damaged edge (logical px); None = full frame next
    _opaque_on = False
    _opaque_key = None

    @staticmethod
    def motion_lite() -> bool:
        return _config.get("CAPSTAN_SHADE_MOTION_SCRIM", "").strip().lower() not in ("1", "on", "yes", "true")

    def _sheet_resting(self) -> bool:
        sh = self.pull.sheet
        return sh.p == 1.0 and not sh.active

    def _sheet_queue(self) -> None:
        """Damage for one sheet frame: rows down to the lower of the old and
        new edge only, or the whole window when the dim has to change."""
        if not self.motion_lite() or self._sheet_resting() or self._sheet_prev is None:
            self._sheet_prev = None if self._sheet_resting() else self._sheet_edge_logical()
            self.da.queue_draw()
            return
        edge = self._sheet_edge_logical()
        rows = int(math.ceil(max(edge, self._sheet_prev))) + 2
        self._sheet_prev = edge
        try:
            w = int(self.da.get_allocated_width()) or 360
        except Exception:
            w = 360
        self.da.queue_draw_area(0, 0, w, rows)

    def _sheet_edge_logical(self) -> float:
        sh = self.pull.sheet
        k = self.scale if self.scale > 0 else 1.0
        return _shade().sheet_edge_px(sh.shown(), sh.travel or self._pull_travel()) * k

    def _set_sheet_opaque(self, rects) -> None:  # noqa: ANN001
        """Opaque region (logical px, rounded inwards) for the moving sheet."""
        gw = self.win.get_window() if getattr(self, "win", None) is not None else None
        if gw is None:
            return
        try:
            if not rects or not _opaque().enabled():
                if self._opaque_on:
                    gw.set_opaque_region(None)
                    self._opaque_on = False
                self._opaque_key = None
                return
            import cairo

            k = self.scale if self.scale > 0 else 1.0
            out = []
            for x, y, w, h in rects:
                x0, y0 = int(math.ceil(x * k)), int(math.ceil(y * k))
                x1, y1 = int(math.floor((x + w) * k)), int(math.floor((y + h) * k))
                if x1 > x0 and y1 > y0:
                    out.append((x0, y0, x1 - x0, y1 - y0))
            key = tuple(out)
            if key == self._opaque_key and self._opaque_on == bool(out):
                return   # same region as the last frame: no request, no region rebuild in sway
            self._opaque_key = key
            gw.set_opaque_region(cairo.Region([cairo.RectangleInt(*r) for r in out]) if out else None)
            self._opaque_on = bool(out)
        except Exception:
            pass

    def redraw_sheet(self) -> None:
        self.da.queue_draw()

    def redraw(self, model: ShadeModel | None = None, bar: BarState | None = None) -> None:
        if model is not None:
            self.model = model
        if bar is not None:
            self.bar = bar
        if self.open:
            self.da.queue_draw()

    def withdraw(self) -> None:
        self.open = False
        self._sheet_prev = None
        self._sheet_key = None
        if self._opaque_on:
            self._set_sheet_opaque([])
        self.pull.reset()
        self._drag_brightness = False
        from dataclasses import replace
        self.model = replace(self.model, confirm=None)
        self.win.hide()

    def _on_draw(self, _w, cr) -> bool:
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        sh = self.pull.sheet
        if self.open and not (sh.p == 1.0 and not sh.active):
            lite = self.motion_lite()
            travel = sh.travel or self._pull_travel()
            if _shade().paint_shade_sheet(cr, self.frames, sh.shown(), travel, scrim=not lite):
                if lite:
                    self._set_sheet_opaque(_shade().sheet_opaque_rects(self._opaque_runs, sh.shown(), travel))
                return False
        if self._opaque_on:
            self._set_sheet_opaque([])   # resting open: translucent dim, claim nothing
        paint = getattr(_shade(), "paint_shade_frame", None)
        if callable(paint) and paint(cr, self.model, self.bar, getattr(self, "frames", None)):
            self._paint_press(cr)
            self._drawn()
            return False
        draw_shade = _shade().draw_shade
        draw_shade(cr, self.bar, self.model)
        self._paint_press(cr)
        self._drawn()
        return False

    def _drawn(self) -> None:
        d = getattr(self, "_dispatch", None)
        if d is not None:
            d.drawn()   # a pending power action may start now

    # Pressed state from touch-down: the shared accent wash over the tapped tile/button.
    _press_rid = None
    _press_rect = None
    _press_xy = (0.0, 0.0)

    def _paint_press(self, cr) -> None:
        if self._press_rect is None:
            return
        # Every shade button (power trio, confirm, settings, gain and timeout
        # chips, section links) fills with the accent from touch-down.
        if not _shade().paint_pressed_button(cr, self.model, self._press_rid, self._press_rect):
            from capstan_ui.controls import paint_press_wash

            paint_press_wash(cr, self._press_rect)

    def _press_set(self, rid, rect) -> None:
        if (rid, rect) == (self._press_rid, self._press_rect):
            return
        old = self._press_rect
        self._press_rid, self._press_rect = rid, rect
        k = self.scale if self.scale > 0 else 1.0
        for r in (old, rect):
            if r is not None:
                x, y, w, h = r
                self.da.queue_draw_area(int(x * k) - 1, int(y * k) - 1, int(w * k) + 3, int(h * k) + 3)

    def _press_begin(self, x: float, y: float) -> None:
        self._press_xy = (x, y)
        self._press_set(None, None)
        if self._edge_kind:
            return
        for rid, rect in _shade().layout_shade(self.model).hits:
            if rid not in ("brightness", "panel", "scrim") and rect[0] <= x <= rect[0] + rect[2] \
                    and rect[1] <= y <= rect[1] + rect[3]:
                self._press_set(rid, rect)
                return

    def _press_check(self, x: float, y: float) -> None:
        if self._press_rid is None:
            return
        x0, y0 = self._press_xy
        slop = 16.0
        if abs(x - x0) > slop or abs(y - y0) > slop or _shade().layout_shade(self.model).hit(x, y) != self._press_rid:
            self._press_set(None, None)

    def _on_key(self, _w, ev) -> bool:
        if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
            self.app.note_activity()
        key = getattr(ev, "keyval", 0)
        if _shade().is_shade_close_key(key):
            self.app.close_shade()
            return True
        return False

    def _edge_kind_at(self, y: float) -> str | None:
        from capstan_ui.edges import EDGE_BAND_PX, in_system_edge_band

        design_h = (self.logical_h / self.scale) if self.scale else self.logical_h
        if not in_system_edge_band(y, design_h, band=EDGE_BAND_PX):
            return None
        return "top" if y < EDGE_BAND_PX else "bottom"

    def _on_press(self, _w, ev) -> bool:
        if getattr(self, "app", None) is not None and hasattr(self.app, "note_activity"):
            self.app.note_activity()
        d = getattr(self, "_dispatch", None)
        if d is not None and d.pending:
            return True   # a power action is starting: its button stays pressed
        x, y = self._to_design(ev)
        mp = getattr(self, "_minpress", None)
        if mp is not None:
            mp.down()   # a release still waiting for its 90 ms runs first
        self._edge_kind = self._edge_kind_at(y)
        self.swipe.start(x, y)
        self._press_begin(x, y)
        rid = _shade().layout_shade(self.model).hit(x, y)
        if rid != "brightness":
            self.pull_event("begin", x, y)
        # A tap or drag on the brightness track (40 design-px hit) starts a
        # live change even if the press is in an edge band — the slider is
        # not in the band, but be explicit: brightness hits always win.
        if rid == "brightness":
            self._drag_brightness = True
            self.app.drag_brightness(x)
            return True
        return True

    def _on_motion(self, _w, ev) -> bool:
        x, y = self._to_design(ev)
        self.swipe.move(x, y)
        self._press_check(x, y)
        if self._drag_brightness:
            self.app.drag_brightness(x)
        else:
            self.pull_event("move", x, y)
        return True

    def _on_release(self, _w, ev) -> bool:
        x, y = self._to_design(ev)
        d = getattr(self, "_dispatch", None)
        if d is not None and d.pending:
            return True
        mp = getattr(self, "_minpress", None)
        if mp is not None and self._press_rid is not None:
            # 90 ms minimum press: the gold button stays, then the tap acts
            mp.up(lambda: self._release_at(x, y), visible=True)
            return True
        return self._release_at(x, y)

    def _release_at(self, x: float, y: float) -> bool:
        d = getattr(self, "_dispatch", None)
        self.swipe.move(x, y)
        direction = self.swipe.end()
        keep = self._press_rid
        self._press_set(None, None)
        if not self._drag_brightness and self.pull_event("end", x, y):
            self._edge_kind = None
            return True  # a pull: the sheet settles open or closed on its own
        rid = _shade().layout_shade(self.model).hit(x, y)
        action = _shade().shade_release_action(
            direction=direction,
            rid=rid,
            dragging=self._drag_brightness,
            edge=self._edge_kind,
        )
        self._drag_brightness = False
        self._edge_kind = None
        if action == "commit-brightness":
            self.app.commit_brightness(x)
            return True
        if action == "close":
            self.app.close_shade_animated()
            return True
        if action == "tap" and d is not None and keep == rid and _shade().starts_power_action(self.model, rid):
            # Keep the confirm button gold: repaint with the highlight, then start the action.
            for hid, rect in _shade().layout_shade(self.model).hits:
                if hid == rid:
                    self._press_set(rid, rect)
                    break
            d.arm(_glib_of(self), self.da.queue_draw, lambda: self.app.handle_shade_tap(rid))
            return True
        if action == "tap":
            self.app.handle_shade_tap(rid)
        return True

    def _on_touch(self, _w, ev) -> bool:
        Gdk = ev.__class__.__module__  # noqa: F841 — type comes from gi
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
            self._drag_brightness = False
            self._edge_kind = None
            d = getattr(self, "_dispatch", None)
            if d is None or not d.pending:
                self._press_set(None, None)
            if self.swipe.active:
                self.swipe.end()
            return True
        return False
