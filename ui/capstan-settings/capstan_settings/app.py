"""capstan-settings: fullscreen Hyprland window (GTK3 + Cairo).

Single instance: Gtk.Application with id org.capstan.Settings owns that
bus name and exports OpenView / Hide at /org/capstan/Settings. A second
`capstan-settings theme` forwards the page to the running process
and exits. The window starts hidden when the user unit launches it;
OpenView (or an explicit page on the command line) shows it. Hide and
the W logo go home; the process stays so the next tap is instant.

Pages form a stack (hub -> page -> subpage): back chevron or an in-content
right swipe goes back. Hiding (home, another app) unwinds the stack, and
every plain open starts at the hub. The hub and recent pages stay
pre-rendered while hidden. Backend state comes from a cache fed by a
worker that re-reads the status files whenever their directory changes.

Touch only. No Back key. Drags that start in the 28 px system edge
bands are ignored so capstan-input can see OpenShade / GoHome.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from typing import Any

from . import layout as L
from .launch import (
    SETTINGS_APP_ID,
    SETTINGS_BUS,
    SETTINGS_IFACE,
    SETTINGS_INTROSPECTION_XML,
    SETTINGS_PATH,
)
from .pages import DEFAULT_PAGE, HUB, PAGES, normalize_page
from .render import (
    FramePool,
    _retheme,
    capture_settings_frame,
    draw_settings,
    paint_settings_frame,
    settings_frame_key,
)
from .state import RESET_AFTER_S, SettingsState, fetch_themes_async

from capstan_ui.style import SCREEN_W as DESIGN_WIDTH
from capstan_ui import config as _config
from capstan_ui.mainloop import once
# Re-read system.json this often while visible (the directory watch is primary).
STATUS_POLL_MS = 30000
# Reply to OpenView after the first frame, or after this fallback.
OPEN_VIEW_REPLY_TIMEOUT_MS = 3000
# Hub plus this many recent pages stay pre-rendered (about 3.7 MB each).
FRAME_RECENT = 3
FLASH_MS = 1200
TAP_SLOP = 24
# In-content right swipe = back (not from the 28 px system edge bands).
BACK_SWIPE_PX = 96
# The player's sound page: org.capstan.Player.OpenView("sound").
PLAYER_BUS = "org.mpris.MediaPlayer2.capstan"
PLAYER_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.capstan.Player"
# Keep our frame up briefly after the player answers so home never flashes.
PLAYER_HANDOFF_MS = 400
# After apply: let the reload stamp re-theme the shell and the player (their
# watch waits 150 ms) before going to the new theme's default page.
APPLY_HANDOFF_MS = 450


def is_back_swipe(start: tuple[float, float], end: tuple[float, float]) -> bool:
    """A mostly horizontal drag to the right of at least BACK_SWIPE_PX."""
    dx = end[0] - start[0]
    dy = abs(end[1] - start[1])
    return dx >= BACK_SWIPE_PX and dy <= dx * 0.6


def _idle_once(GLib):  # noqa: ANN001, N803
    def add(fn) -> int:  # noqa: ANN001
        return GLib.idle_add(fn)

    return add


def _spawn_worker(target) -> None:  # noqa: ANN001
    import threading

    threading.Thread(target=target, daemon=True, name="capstan-settings-sources").start()


def ui_scale(logical_width: int | None) -> float:
    """Design px -> logical px before the window has a size (capstan_ui.uiscale);
    _on_alloc then follows the real allocation."""
    from capstan_ui.uiscale import design_scale

    return design_scale(logical_width, DESIGN_WIDTH)


def parse_startup(argv: list[str] | None) -> tuple[bool, str | None, bool]:
    """Return (hidden, page, hide). page is None when the command line named none."""
    p = argparse.ArgumentParser(prog="capstan-settings", description="Capstan full-screen settings")
    p.add_argument("page", nargs="?", default=None, help="page path: " + ", ".join(PAGES))
    p.add_argument("--windowed", action="store_true", help="regular window, not fullscreen (development)")
    p.add_argument("--hidden", action="store_true",
                   help="start without showing a window (used by the user unit)")
    p.add_argument("--hide", action="store_true",
                   help="hide the running full-screen UI (go home)")
    args, _ = p.parse_known_args(list(argv or []))
    if args.windowed:
        os.environ["CAPSTAN_UI_WINDOWED"] = "1"
    page = (args.page or "").strip().lower() or None
    hidden = bool(args.hidden) or bool(args.hide)
    return hidden, page, bool(args.hide)


def should_present(*, hidden: bool, page: str | None, already_visible: bool,
                   hide: bool = False) -> bool:
    if hide:
        return False
    if already_visible:
        return True
    if page:
        return True
    return not hidden


class OpenViewReply:
    """Hold a D-Bus OpenView invocation until the first frame after show, or timeout."""

    def __init__(
        self,
        invocation: Any,
        timeout_ms: int = OPEN_VIEW_REPLY_TIMEOUT_MS,
        timeout_add: Callable[[int, Callable[[], bool]], Any] | None = None,
        source_remove: Callable[[Any], None] | None = None,
    ) -> None:
        self._invocation = invocation
        self._replied = False
        self._mapped = False
        self._drawn = False
        self._timeout_id: Any = 0
        self._source_remove = source_remove
        if timeout_add is not None:
            self._timeout_id = timeout_add(timeout_ms, self._on_timeout)

    @property
    def replied(self) -> bool:
        return self._replied

    def on_mapped(self) -> None:
        self._mapped = True
        self._maybe_reply()

    def on_drawn(self) -> None:
        self._drawn = True
        self._maybe_reply()

    def _on_timeout(self) -> bool:
        self.reply()
        return False

    def _maybe_reply(self) -> None:
        if self._mapped and self._drawn:
            self.reply()

    def reply(self) -> None:
        if self._replied:
            return
        self._replied = True
        self._cancel_timeout()
        inv = self._invocation
        self._invocation = None
        if inv is None:
            return
        try:
            inv.return_value(None)
        except Exception:
            pass

    def _cancel_timeout(self) -> None:
        token, self._timeout_id = self._timeout_id, 0
        if token and self._source_remove is not None:
            try:
                self._source_remove(token)
            except Exception:
                pass


def dispatch_settings_method(
    method: str,
    page: str,
    invocation: Any,
    *,
    hide: Callable[[], None],
    begin_open: Callable[[str, Any], None],
    idle_add: Callable,
) -> None:
    """Route a D-Bus method. Hide replies at once; OpenView does not."""
    if method == "Hide":
        idle_add(once(hide))
        invocation.return_value(None)
        return
    if method == "OpenView":
        def run(page: str = page, invocation: Any = invocation) -> bool:
            begin_open(page, invocation)
            return False

        idle_add(run)
        return
    invocation.return_error_literal(
        "org.freedesktop.DBus.Error.UnknownMethod",
        f"unknown method {method}",
    )


class SettingsWindow:
    def __init__(self, app) -> None:  # noqa: ANN001
        from gi.repository import Gdk, GLib, Gtk

        self.Gtk, self.Gdk, self.GLib = Gtk, Gdk, GLib
        self.app = app
        self.st = SettingsState(idle_add=_idle_once(GLib))
        self.st.on_theme_applied = self.after_theme_apply
        self.st.on_wallpaper_saved = self._on_wallpaper_saved
        self.st.writes.timeout_add = GLib.timeout_add
        self.st.stream_timeout_add = GLib.timeout_add   # the TIDAL code screen's 1 s countdown
        self.st.writes.on_change = self._on_state_change
        try:
            self.st.load_display()
        except Exception:
            pass
        try:
            self.st.load_home()
        except Exception:
            pass
        try:
            self.st.load_player()
        except Exception:
            pass
        self.scale = 1.0
        self._pressed = False
        self._drag_from: tuple[float, float] | None = None
        self._drag_last: tuple[float, float] | None = None
        self._edge_drag = False
        self._slider_row = None
        self._help_drag = False
        self._page_drag = False
        from capstan_ui.scroll import PointerScroll, RubberDrag
        from capstan_ui.sheet import SheetDrag

        self._rubber = RubberDrag()   # settings lists: rubber band + spring-back
        self._scroller = PointerScroll(get_range=self._scroll_range)
        self._fling_id = 0
        self._spring_id = 0
        self._caret_id = 0
        self._pulse_id = 0
        self._home_sheet = SheetDrag(travel=float(L.H))
        self._home_sheet_on = False
        self._home_sheet_cand = False
        self._home_sheet_front = None
        self._home_sheet_tick = 0
        self._carousel_drag = False
        self._tick_id = 0
        self._reset_id = 0
        self._flash_id = 0
        self._prerender_id = 0
        self._status_poll_id = 0
        self._theme_watch: list = []
        self._monitors: list = []
        self._pending_open: list[OpenViewReply] = []
        self.frames = FramePool(recent=FRAME_RECENT)

        win = Gtk.ApplicationWindow(application=app)
        win.set_title("Capstan settings")
        win.set_decorated(False)
        win.set_app_paintable(True)
        try:
            visual = win.get_screen().get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
        except Exception:
            pass
        da = Gtk.DrawingArea()
        da.set_can_focus(True)
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.TOUCH_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", lambda w, e: self._press(e))
        da.connect("motion-notify-event", lambda w, e: self._motion(e))
        da.connect("button-release-event", lambda w, e: self._release(e))
        da.connect("touch-event", self._touch)
        # No Back / Escape handling: the AM2 has no Back key, and this app
        # must not steal the system edge gestures or close on a key.
        win.connect("key-press-event", self._key)
        win.connect("delete-event", lambda *a: self.hide() or True)
        win.add(da)
        self.win, self.da = win, da
        from gi.repository import GLib as _GLib
        from capstan_ui.presstime import MinPress

        self._minpress = MinPress(schedule=lambda ms, cb: _GLib.timeout_add(int(ms), cb))  # 90 ms minimum press
        from capstan_ui import opaque, style as _style

        # Full-screen and opaque (except while sliding upward during home swipe).
        self._set_opaque = opaque.track(win, lambda: (not self._home_sheet_on) and opaque.solid(_style.FULL_BG))
        da.connect("size-allocate", self._on_alloc)
        self._watch_theme()
        self._register_bus()
        self._register_home()
        self._watch_status()
        self._watch_stream()
        self._refresh_sources(full=True)
        self.st.refresh_stream(force=True)
        self._refresh_themes()

    # --- background data --------------------------------------------------

    def _refresh_themes(self) -> None:
        """Reload the theme list off the UI thread; apply via idle_add."""
        from gi.repository import GLib

        gen = self.st.begin_theme_load()

        def on_main(result, gen: int = gen) -> None:
            if not self.st.apply_theme_list(result, gen):
                return
            self._schedule_prerender()
            if self.st.visible:
                self.da.queue_draw()
            # Player thumbnails for the theme page: drawn once in a worker, cached.
            self.st.generate_theme_thumbs_async(on_done=self._thumbs_ready)

        fetch_themes_async(self.st.runner, idle_add=GLib.idle_add, on_main=on_main)

    def _thumbs_ready(self) -> None:
        self._schedule_prerender()
        if self.st.visible:
            self.da.queue_draw()

    def _refresh_sources(self, *, full: bool = False, system_only: bool = False) -> None:
        """Read system.json / dsp status (and about, storage, display probe
        when full) in a worker; apply on the main loop."""
        from . import sources

        def work() -> None:
            data: dict[str, Any] = {"system": sources.read_system()}
            from .pages import radio_settings_enabled
            if radio_settings_enabled():
                data["radio"] = sources.read_radio()
                from . import autooff
                data["autooff"] = autooff.read_status()
            data["audio"] = sources.read_audio()
            if not system_only:
                data["dsp"] = sources.read_dsp()
            if full:
                data["_probe_usb"] = True
                data["about"] = sources.read_about()
                data["storage"] = sources.read_storage()
                data["lowpower"] = sources.read_lowpower()
                if self.st.display_available is None:
                    data["display_available"] = sources.probe_display()
                try:
                    from capstan_shell.aod import load_always_on

                    data["always_on"] = load_always_on(self.st.pref_path)
                except Exception:
                    pass

            def deliver(data: dict = data) -> bool:
                self._apply_sources(data)
                return False

            self.GLib.idle_add(deliver)

        _spawn_worker(work)

    def _apply_sources(self, data: dict) -> None:
        """Apply watched status files. Identical rewrites (audio.json every
        couple of seconds) must not queue_draw or prerender the window."""
        changed = False
        if "system" in data:
            raw = data["system"]
            last = getattr(self, "_last_system_raw", object())
            if raw != last:
                self._last_system_raw = raw
                self.st.apply_system(raw)
                changed = True
        if "radio" in data:
            raw = data["radio"]
            last = getattr(self, "_last_radio_raw", object())
            if raw != last:
                self._last_radio_raw = raw
                self.st.apply_radio(raw)
                changed = True
        if "autooff" in data:
            raw = data["autooff"]
            last = getattr(self, "_last_autooff_raw", object())
            if raw != last:
                self._last_autooff_raw = raw
                self.st.apply_autooff(raw)
                changed = True
        if "audio" in data:
            raw = data["audio"]
            last = getattr(self, "_last_audio_raw", object())
            if raw != last:
                self._last_audio_raw = raw
                self.st.apply_audio(raw)
                changed = True
        for key in ("dsp", "about", "storage", "display_available", "lowpower"):
            if key in data and data[key] != getattr(self.st, key, object()):
                setattr(self.st, key, data[key])
                changed = True
        if "always_on" in data and "always-on" not in self.st.writes.pending:
            flag = bool(data["always_on"])
            if flag != bool(self.st.always_on_screen):
                self.st.always_on_screen = flag
                changed = True
        if data.get("_probe_usb"):
            self.st.probe_usb()
            self.st.probe_wifi_join()
            changed = True
        if changed:
            self._on_state_change()

    def _watch_status(self) -> None:
        """Watch the status DIRECTORIES: capstan-sys and capstan-dsp replace
        their files atomically (tmp + rename), so a file watch would go stale."""
        from gi.repository import Gio

        from . import sources

        for directory, name, system_only in (
            (sources.run_dir(), sources.SYSTEM_NAME, True),
            (sources.dsp_dir(), sources.DSP_NAME, False),
        ):
            try:
                mon = Gio.File.new_for_path(str(directory)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            except Exception as exc:
                print(f"capstan-settings: no watch on {directory} ({exc})", file=sys.stderr)
                continue

            def changed(_m, f, other, event, name=name, system_only=system_only) -> None:  # noqa: ANN001
                names = {x.get_basename() for x in (f, other) if x is not None}
                radio_changed = name == sources.SYSTEM_NAME and sources.RADIO_NAME in names
                audio_changed = name == sources.SYSTEM_NAME and sources.AUDIO_NAME in names
                autooff_changed = name == sources.SYSTEM_NAME and "radio-autooff.json" in names
                if name in names or radio_changed or audio_changed or autooff_changed:
                    self._refresh_sources(system_only=system_only)

            mon.connect("changed", changed)
            self._monitors.append(mon)

    def _watch_stream(self) -> None:
        """Watch capstan-stream's runtime directory (stream.json / stream.sock)."""
        from capstan_ui.filewatch import DirFileWatcher

        from . import stream

        def _on_change() -> None:
            if self.st.visible:
                self.st.refresh_stream()

        def _on_appeared() -> None:
            if self.st.visible:
                self.st.refresh_stream(force=True)

        w = DirFileWatcher(
            stream.run_dir(),
            (stream.status_path().name, stream.socket_path().name),
            _on_change,
            watch_moves=True,
            on_dir_appeared=_on_appeared,
        )
        w.start()
        self._monitors.append(w)

    # --- frames -----------------------------------------------------------

    def _on_state_change(self) -> None:
        self._sync_pulse()
        self._schedule_prerender()
        if self.st.visible:
            self.da.queue_draw()

    def _schedule_prerender(self) -> None:
        if self._prerender_id:
            return
        self._prerender_id = self.GLib.idle_add(self._prerender, priority=self.GLib.PRIORITY_LOW)

    def _prerender(self) -> bool:
        """Keep the hub, the top page and the recent pages drawn while hidden,
        so OpenView and back only blit."""
        self._prerender_id = 0
        try:
            from capstan_ui import theme

            theme.register_fonts()
        except Exception:
            pass
        pages = [HUB] + [p for p in self.frames.pages() if p != HUB]
        if self.st.page not in pages:
            pages.append(self.st.page)
        for page in pages:
            try:
                cache = self.frames.get(page)
                if not cache.valid(settings_frame_key(self.st, page=page)):
                    capture_settings_frame(self.st, cache, page=page)
            except Exception as exc:
                print(f"capstan-settings: prerender {page} failed ({exc})", file=sys.stderr)
        # Touch the top page last so it is the most recent in the pool.
        self.frames.get(self.st.page)
        return False

    def cache_theme_frame(self) -> None:
        """Pre-render the pages (kept for callers of the old name)."""
        self._prerender()

    # --- bus and home -----------------------------------------------------

    def _watch_theme(self) -> None:
        from capstan_ui import style, theme

        def on_theme(th) -> None:  # noqa: ANN001
            style.retheme(th)
            _retheme()
            from capstan_settings import layout as settings_layout

            settings_layout._retheme()
            self._set_opaque()
            self.frames.clear()
            self._refresh_themes()
            if self.st.visible:
                self.da.queue_draw()
            self._schedule_prerender()

        try:
            self._theme_watch = theme.watch(on_theme)
        except Exception as exc:
            print(f"capstan-settings: theme watch unavailable ({exc})", file=sys.stderr)

    def _register_bus(self) -> None:
        try:
            from gi.repository import Gio, GLib

            conn = self.app.get_dbus_connection()
            if conn is None:
                return
            info = Gio.DBusNodeInfo.new_for_xml(SETTINGS_INTROSPECTION_XML)

            def on_method(connection, sender, path, iface, method, params, invocation):  # noqa: ANN001
                page = DEFAULT_PAGE
                if method == "OpenView":
                    try:
                        page = str(params.unpack()[0])
                    except Exception:
                        page = DEFAULT_PAGE
                dispatch_settings_method(
                    method,
                    page,
                    invocation,
                    hide=self.hide,
                    begin_open=self._begin_open_view,
                    idle_add=GLib.idle_add,
                )

            conn.register_object(SETTINGS_PATH, info.interfaces[0], on_method, None, None)
        except Exception as exc:
            print(f"capstan-settings: could not register D-Bus ({exc})", file=sys.stderr)

    def _begin_open_view(self, page: str, invocation: Any) -> None:
        from gi.repository import GLib

        pending = OpenViewReply(
            invocation,
            timeout_ms=OPEN_VIEW_REPLY_TIMEOUT_MS,
            timeout_add=GLib.timeout_add,
            source_remove=GLib.source_remove,
        )
        self._pending_open.append(pending)
        self.show(page)
        if not self.st.visible:
            pending.reply()
            self._pending_open = [p for p in self._pending_open if not p.replied]
            return
        self._arm_open_view_reply(pending)

    def _arm_open_view_reply(self, pending: OpenViewReply) -> None:
        try:
            if self.win.get_mapped():
                pending.on_mapped()
            else:
                def on_map(*_a, pending: OpenViewReply = pending) -> bool:
                    pending.on_mapped()
                    return False

                self.win.connect("map-event", on_map)
        except Exception:
            pending.on_mapped()
        # Prefer the frame clock; fall back to an idle after the draw handler.
        armed = False
        try:
            clock = self.da.get_frame_clock() or self.win.get_frame_clock()
        except Exception:
            clock = None
        if clock is not None:
            hid = [0]

            def after_paint(_clock, pending: OpenViewReply = pending) -> None:
                pending.on_drawn()
                try:
                    clock.disconnect(hid[0])
                except Exception:
                    pass

            try:
                hid[0] = clock.connect("after-paint", after_paint)
                armed = True
            except Exception:
                armed = False
        if not armed:
            from gi.repository import GLib

            def after_draw(pending: OpenViewReply = pending) -> bool:
                pending.on_drawn()
                return False

            pending._fallback_idle = True  # noqa: SLF001
            GLib.idle_add(after_draw)
        self.da.queue_draw()

    def _register_home(self) -> None:
        try:
            from capstan_shell.home import SETTINGS_WINDOW_CLASS, register_app

            for cls in (SETTINGS_WINDOW_CLASS, SETTINGS_APP_ID):
                register_app(cls, SETTINGS_BUS, SETTINGS_PATH, SETTINGS_IFACE, "Hide")
        except Exception as exc:
            print(f"capstan-settings: could not register GoHome ({exc})", file=sys.stderr)

    def is_visible(self) -> bool:
        try:
            return bool(self.st.visible) and bool(self.win.get_visible())
        except Exception:
            return bool(self.st.visible)

    # --- show / hide ------------------------------------------------------

    def show(self, page: str = DEFAULT_PAGE) -> None:
        if not self.st.open_view(page):
            if not self.st.visible:
                return
        self._cancel_reset()
        try:
            self.st.load_home()  # small local file; picks up edits made elsewhere
        except Exception:
            pass
        try:
            self.st.load_player()
        except Exception:
            pass
        # Cached data is already on the state; refresh it off this thread.
        self._refresh_themes()
        self._refresh_sources(full=True)
        self.st.refresh_stream(force=True)
        if self.st.flash:
            self._arm_flash()
        mon_w = None
        try:
            disp = self.Gdk.Display.get_default()
            mon = disp.get_primary_monitor() or disp.get_monitor(0)
            mon_w = int(mon.get_geometry().width)
        except Exception:
            pass
        self.scale = ui_scale(mon_w)
        self.win.set_default_size(round(L.W * self.scale), round(L.H * self.scale))
        if not _config.get("CAPSTAN_UI_WINDOWED"):
            self.win.fullscreen()
            from gi.repository import GLib

            GLib.timeout_add(400, self._ensure_fullscreen)
        self.win.show_all()
        self.win.present()
        self.da.grab_focus()
        self._update_tick()
        self.da.queue_draw()

    def hide(self) -> None:
        self._stop_caret()
        self._stop_pulse()
        self._stop_fling()
        self._stop_home_sheet(restore_opaque=False)
        self.st.hide()
        self._stop_tick()
        self.win.hide()
        if hasattr(self, "_set_opaque"):
            self._set_opaque()
        self._arm_reset()
        self._schedule_prerender()

    def _arm_reset(self) -> None:
        """Home keeps the stack; after RESET_AFTER_S away it resets to the hub
        (and the hub frame is the one kept warm)."""
        self._cancel_reset()

        def reset() -> bool:
            self._reset_id = 0
            if not self.st.visible and self.st.stale():
                self.st.nav = [HUB]
                self._schedule_prerender()
            return False

        self._reset_id = self.GLib.timeout_add_seconds(RESET_AFTER_S + 1, reset)

    def _cancel_reset(self) -> None:
        if self._reset_id:
            try:
                self.GLib.source_remove(self._reset_id)
            except Exception:
                pass
            self._reset_id = 0

    def _arm_flash(self) -> None:
        if self._flash_id:
            try:
                self.GLib.source_remove(self._flash_id)
            except Exception:
                pass

        def clear() -> bool:
            self._flash_id = 0
            self.st.flash = None
            if self.st.visible:
                self.da.queue_draw()
            return False

        self._flash_id = self.GLib.timeout_add(FLASH_MS, clear)

    def go_home(self) -> None:
        try:
            from capstan_shell.home import request_go_home

            if request_go_home():
                return
        except Exception:
            pass
        self.hide()

    def _open_player_sound(self) -> None:
        """Sound lives in the player: ask org.capstan.Player for its sound
        page without blocking, then hide once it has answered."""
        from gi.repository import Gio, GLib

        def hide_later(*_a) -> None:
            GLib.timeout_add(PLAYER_HANDOFF_MS, lambda: (self.hide(), False)[1])

        def on_call(src, res) -> None:  # noqa: ANN001
            try:
                src.call_finish(res)
            except Exception as exc:
                print(f"capstan-settings: player sound page failed ({exc})", file=sys.stderr)
                return
            hide_later()

        def on_bus(_src, res) -> None:  # noqa: ANN001
            try:
                bus = Gio.bus_get_finish(res)
            except Exception:
                return
            bus.call(
                PLAYER_BUS, PLAYER_PATH, PLAYER_IFACE, "OpenView",
                GLib.Variant("(s)", ("sound",)), None, Gio.DBusCallFlags.NONE,
                OPEN_VIEW_REPLY_TIMEOUT_MS, None, on_call,
            )

        Gio.bus_get(Gio.BusType.SESSION, None, on_bus)

    def _update_tick(self) -> None:
        """While visible, re-read system.json every 30 s in a worker (the
        directory watch is the main signal; this covers a missing watch)."""
        from gi.repository import GLib

        if self.st.visible and not self._tick_id:
            self._tick_id = GLib.timeout_add(STATUS_POLL_MS, self._tick)
        elif not self.st.visible:
            self._stop_tick()

    def _stop_tick(self) -> None:
        from gi.repository import GLib

        if self._tick_id:
            try:
                GLib.source_remove(self._tick_id)
            except Exception:
                pass
            self._tick_id = 0

    def _tick(self) -> bool:
        if not self.st.visible:
            self._tick_id = 0
            return False
        self._refresh_sources()
        return True

    def _on_alloc(self, _w, alloc) -> None:  # noqa: ANN001
        """Design canvas follows the real width (360 logical at scale 2, 450 at 1.6)."""
        from capstan_ui.uiscale import from_allocation

        k = from_allocation(alloc.width, self.scale, DESIGN_WIDTH)
        if abs(k - self.scale) > 1e-6:
            self.scale = k
            self.da.queue_draw()

    def _ensure_fullscreen(self) -> bool:
        """Full screen, status bar hidden: ask sway directly if GTK's request was ignored."""
        try:
            gw = self.win.get_window()
            if gw is None or (gw.get_state() & self.Gdk.WindowState.FULLSCREEN):
                return False
            from capstan_ui import compositor

            compositor.fullscreen(SETTINGS_APP_ID)
        except Exception:
            pass
        return False

    # --- input ------------------------------------------------------------

    def _xy(self, e) -> tuple[float, float]:  # noqa: ANN001
        scale = self.scale or 1.0
        return float(e.x) / scale, float(e.y) / scale

    def _hit(self, x: float, y: float) -> str | None:
        st = self.st
        rows = st.rows() if st.page != "theme" else []
        return L.hit_at(st.themes, x, y, page=st.page, rows=rows, back=st.can_go_back,
                        help_open=bool(st.help_topic), scroll=float(st.page_scroll or 0.0),
                        state=st)

    # Pressed state from touch-down (shared wash: capstan_ui.controls.paint_press_wash).
    _press_rid: str | None = None
    _press_rect = None

    def _press_set(self, rid, rect) -> None:  # noqa: ANN001
        if (rid, rect) == (self._press_rid, self._press_rect):
            return
        old = self._press_rect
        self._press_rid, self._press_rect = rid, rect
        for r in (old, rect):
            if r is not None:
                x, y, w, h = r
                k = self.scale
                self.da.queue_draw_area(int(x * k) - 1, int(y * k) - 1, int(w * k) + 3, int(h * k) + 3)

    def _paint_pressed_pad(self, cr) -> bool:  # noqa: ANN001
        """Form buttons and pad-theme action buttons take the accent fill while
        pressed; an already-lit button gets the press ring. List rows in list-style
        themes (Modern, Washi, etc.) never pop a giant pad over a flat card row."""
        rid = self._press_rid or ""
        if rid in ("theme-apply", "theme-options", "action:theme-apply"):
            return self._paint_pressed_theme_pad(cr, rid)
        if not rid.startswith("action:"):
            return False
        from capstan_ui.controls import PAD_RADIUS, draw_named_pad, paint_press_ring, uses_pads
        st = self.st
        want = rid.split(":", 1)[1]
        for row, box in L.row_boxes(st.rows(), scroll=float(st.page_scroll or 0.0)):
            if row.kind == "action" and row.id == want:
                if L.form_action_row(row):
                    from .render import _label, draw_theme_pad

                    cr.save()
                    x, y, w, h = self._press_rect
                    cr.rectangle(x - 6, y - 6, w + 12, h + 12)
                    cr.clip()
                    draw_theme_pad(cr, box, _label(row), primary=bool(row.selected),
                                   disabled=bool(getattr(row, "disabled", False)), pressed=True)
                    cr.restore()
                    return True
                if L.list_style() or not uses_pads():
                    return False
                cr.save()
                x, y, w, h = self._press_rect
                cr.rectangle(x - 6, y - 6, w + 12, h + 12)
                cr.clip()
                lit = bool(row.selected)
                from .render import _label
                draw_named_pad(cr, box, _label(row), True)
                if lit:
                    paint_press_ring(cr, box, min(float(PAD_RADIUS), box[3] / 2))
                cr.restore()
                return True
        return False

    def _paint_pressed_theme_pad(self, cr, rid: str) -> bool:  # noqa: ANN001
        """Theme page pads from touch-down: options fills gold, the gold apply
        pad gets the ring (render.draw_theme_pad). A disabled apply shows nothing."""
        from .render import draw_theme_pad

        st = self.st
        if rid in ("theme-apply", "action:theme-apply"):
            box = L.theme_apply_rect(st.themes, st.theme_index())   # same rect on both pages
        else:
            box = L.theme_geometry(st.themes, st.theme_index())["options"]
        if box is None:
            return True
        primary = rid != "theme-options"
        if primary and not st.theme_pending():
            return True
        cr.save()
        x, y, w, h = self._press_rect
        cr.rectangle(x - 6, y - 6, w + 12, h + 12)
        cr.clip()
        draw_theme_pad(cr, box, "options" if not primary else "apply", primary=primary, pressed=True)
        cr.restore()
        return True

    def _on_wallpaper_saved(self) -> None:
        """A wallpaper pick was written (the reload stamp re-themes us too):
        redraw the picker with the new marker."""
        self.frames.clear()
        if self.st.visible:
            self.da.queue_draw()

    def after_theme_apply(self, page: str) -> None:
        """Apply finished: go straight to the default page of the new theme (the
        player for modern, else home or player per the start page setting),
        not back through the menus. Waits APPLY_HANDOFF_MS so the shell and the
        player have re-themed from the reload stamp first."""
        from gi.repository import GLib

        def go() -> bool:
            if page == "player":
                try:
                    from capstan_shell.home import request_open_player

                    if request_open_player():
                        GLib.timeout_add(PLAYER_HANDOFF_MS, lambda: (self.hide(), False)[1])
                        return False
                except Exception:
                    pass
            self.go_home()
            return False

        GLib.timeout_add(APPLY_HANDOFF_MS, go)

    # --- blinking caret, kinetic fling, and finger-following bottom home swipe ---

    def _has_focused_field(self) -> bool:
        st = self.st
        return bool(
            st.visible
            and (getattr(st, "search_focused", False) or getattr(st, "wifi_field", "")
                 or getattr(st, "bt_field", "") or getattr(st, "qobuz_field", ""))
        )

    def _stop_caret(self) -> None:
        if getattr(self, "_caret_id", 0):
            try:
                self.GLib.source_remove(self._caret_id)
            except Exception:
                pass
            self._caret_id = 0

    def _sync_caret(self, *, reset_on: bool = False) -> None:
        if reset_on:
            self.st.caret_on = True
            self._stop_caret()
        if not self._has_focused_field():
            self._stop_caret()
            self.st.caret_on = True
            return
        if self._caret_id:
            return

        def tick() -> bool:
            if not self._has_focused_field():
                self._caret_id = 0
                self.st.caret_on = True
                return False
            self.st.caret_on = not bool(getattr(self.st, "caret_on", True))
            self.da.queue_draw()
            return True

        self._caret_id = self.GLib.timeout_add(530, tick)

    def _stop_pulse(self) -> None:
        if getattr(self, "_pulse_id", 0):
            try:
                self.GLib.source_remove(self._pulse_id)
            except Exception:
                pass
            self._pulse_id = 0
        self.st.pulse_phase = 0

    def _sync_pulse(self) -> None:
        active = bool(self.st.visible and hasattr(self.st, "pending_action_label") and self.st.pending_action_label())
        if not active:
            self._stop_pulse()
            return
        if getattr(self, "_pulse_id", 0):
            return

        def tick() -> bool:
            if not (self.st.visible and self.st.pending_action_label()):
                self._pulse_id = 0
                self.st.pulse_phase = 0
                return False
            self.st.pulse_phase = (int(getattr(self.st, "pulse_phase", 0)) + 1) % 6
            self.da.queue_draw()
            return True

        self._pulse_id = self.GLib.timeout_add(220, tick)

    def _scroll_range(self) -> tuple[float, float]:
        rows = self.st.rows() if self.st.page != "theme" else []
        if self.st.page == L.COUNTRY_PAGE:
            hi = L.country_max_scroll(self.st, rows)
        else:
            hi = L.max_scroll(rows)
        return (0.0, max(0.0, float(hi)))

    def _stop_fling(self) -> None:
        fid = getattr(self, "_fling_id", 0)
        if fid:
            try:
                self.da.remove_tick_callback(fid)
            except Exception:
                try:
                    self.GLib.source_remove(fid)
                except Exception:
                    pass
            self._fling_id = 0
        sc = getattr(self, "_scroller", None)
        if sc is not None:
            sc.stop()

    def _start_fling(self) -> None:
        sc = getattr(self, "_scroller", None)
        if sc is None or not sc.animating or getattr(self, "_fling_id", 0):
            return

        def step(*_a) -> bool:
            if not sc.animating:
                self._fling_id = 0
                return False
            prev = sc.pos
            moved = sc.advance()
            if moved and sc.pos != prev:
                self.st.page_scroll = sc.pos
                self.da.queue_draw()
            if not sc.animating:
                self._fling_id = 0
                return False
            return True

        try:
            self._fling_id = self.da.add_tick_callback(step)
        except Exception:
            self._fling_id = self.GLib.timeout_add(16, step)

    def _stop_home_sheet(self, *, restore_opaque: bool = True) -> None:
        tid = getattr(self, "_home_sheet_tick", 0)
        if tid:
            try:
                self.da.remove_tick_callback(tid)
            except Exception:
                try:
                    self.GLib.source_remove(tid)
                except Exception:
                    pass
            self._home_sheet_tick = 0
        was = getattr(self, "_home_sheet_on", False)
        self._home_sheet_on = False
        self._home_sheet_cand = False
        self._home_sheet_front = None
        if was and restore_opaque and hasattr(self, "_set_opaque"):
            self._set_opaque()

    def _engage_home_sheet(self, y0: float) -> bool:
        import cairo

        try:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
            cache = self.frames.get(self.st.page)
            if not paint_settings_frame(cairo.Context(surf), self.st, cache):
                draw_settings(cairo.Context(surf), self.st)
            surf.flush()
        except Exception:
            return False
        self._press_set(None, None)
        self._stop_fling()
        self._home_sheet_front = surf
        self._home_sheet_on = True
        self._home_sheet.travel = float(L.H)
        self._home_sheet.set_rest(1)
        self._home_sheet.begin(y0, rest=1)
        if hasattr(self, "_set_opaque"):
            self._set_opaque()
        return True

    def _start_home_settle(self) -> None:
        if getattr(self, "_home_sheet_tick", 0):
            return

        def step(*_a) -> bool:
            if not self._home_sheet_on:
                self._home_sheet_tick = 0
                return False
            self._home_sheet.advance()
            self.da.queue_draw()
            if not self._home_sheet.active:
                committed = self._home_sheet.target == 0
                self._home_sheet_tick = 0
                if committed:
                    # Hide BEFORE restoring opaque region so sway never flashes an opaque frame.
                    self._stop_home_sheet(restore_opaque=False)
                    self.go_home()
                    if hasattr(self, "_set_opaque"):
                        self._set_opaque()
                else:
                    self._stop_home_sheet(restore_opaque=True)
                    self.da.queue_draw()
                return False
            return True

        try:
            self._home_sheet_tick = self.da.add_tick_callback(step)
        except Exception:
            self._home_sheet_tick = self.GLib.timeout_add(16, step)

    def _press_begin(self, rid, x: float, y: float) -> None:  # noqa: ANN001
        """Wash actual tappable rows/buttons under the finger (skip non-button areas
        like back header, help strips, input fields, eye glyphs, and carousel cards)."""
        if (not rid
                or rid in ("back", "help-sheet", "help-scrim", "rail", "search-field",
                           "search-clear", "wifi-eye", "bt-eye", "qobuz-eye")
                or rid.startswith(("slider:", "rail:", "field:", "help:", "theme:"))):
            return
        st = self.st
        rows = st.rows() if st.page != "theme" else []
        for hid, rect in L.page_hits(st.page, rows, st.themes, back=st.can_go_back,
                                      help_open=bool(st.help_topic), scroll=float(st.page_scroll or 0.0),
                                      state=st):
            if hid == rid:
                if L.list_style() and rid not in ("theme-apply", "theme-options", "action:theme-apply", "help-close"):
                    # Keep form action buttons exact; align list-card rows cleanly to card edges.
                    is_form_btn = rid.startswith("action:") and any(
                        r.kind == "action" and r.id == rid.split(":", 1)[1] and L.form_action_row(r)
                        for r in rows
                    )
                    if not is_form_btn:
                        rect = (float(L.LEFT0), rect[1], float(L.INNER0), rect[3])
                self._press_set(rid, rect)
                return

    def _press_check(self, x: float, y: float) -> None:
        if self._press_rid is None or self._drag_from is None:
            return
        x0, y0 = self._drag_from
        if (abs(x - x0) > TAP_SLOP or abs(y - y0) > TAP_SLOP or self._hit(x, y) != self._press_rid):
            self._press_set(None, None)  # scroll, swipe or slid off

    def _press(self, e) -> bool:  # noqa: ANN001
        from capstan_ui.edges import in_home_zone

        x, y = self._xy(e)
        self._stop_fling()
        if getattr(self, "_home_sheet_on", False) and self._home_sheet.settling:
            self._stop_home_sheet(restore_opaque=False)
        mp = getattr(self, "_minpress", None)
        if mp is not None:
            mp.down()   # a release still waiting for its 90 ms runs first
        self._pressed = True
        self._drag_from = (x, y)
        self._drag_last = (x, y)
        self._home_sheet_cand = in_home_zone(y, L.H) and not self.st.help_topic
        self._edge_drag = L.in_edge_band(y) and not self._home_sheet_cand
        self._slider_row = None
        self._help_drag = False
        self._page_drag = False
        self._rail_drag = False
        self._carousel_drag = False
        self._press_set(None, None)
        if self._edge_drag:
            return True
        rid = self._hit(x, y)
        self._press_begin(rid, x, y)
        if rid == "rail" or (rid and rid.startswith("rail:")):
            self._rail_drag = True
            self.st.jump_to_letter(L.country_letter_at(self.st, y))
            self.da.queue_draw()
            return True
        if rid and rid.startswith("slider:"):
            row = next((r for r in self.st.rows() if f"slider:{r.id}" == rid), None)
            if row is not None:
                self._slider_row = row
                self.st.brightness_drag = L.slider_pct_at(row, x)
                self.da.queue_draw()
        elif rid in ("help-sheet",):
            self._help_drag = True
        elif rid in ("search-field", "search-clear"):
            self._page_drag = False
        elif not self.st.help_topic and self.st.page != "theme":
            self._page_drag = True
            # rubber band (2026-11-23): a touch catches a running spring-back
            self.st.page_overscroll = self._rubber.press(float(self.st.page_scroll or 0.0),
                                                         float(self.st.page_overscroll or 0.0))
            if getattr(self, "_scroller", None) is not None:
                self._scroller.press(y, float(self.st.page_scroll or 0.0))
        elif (not self.st.help_topic and self.st.page == "theme"
              and L.rect_contains(L.theme_geometry(self.st.themes, self.st.theme_index())["carousel_band"], x, y)):
            # Horizontal swipe over the preview carousel (not the page back-swipe).
            self._carousel_drag = True
        return True

    def _motion(self, e) -> bool:  # noqa: ANN001
        from capstan_ui.sheet import ENGAGE_PX

        if not self._pressed or self._drag_from is None:
            return True
        x, y = self._xy(e)
        if self._edge_drag:
            return True
        self._press_check(x, y)
        if getattr(self, "_home_sheet_on", False):
            self._home_sheet.move(y)
            self.da.queue_draw()
            self._drag_last = (x, y)
            return True
        if getattr(self, "_home_sheet_cand", False):
            dx = x - self._drag_from[0]
            dy = y - self._drag_from[1]
            if dy <= -ENGAGE_PX and abs(dy) >= abs(dx):
                if self._engage_home_sheet(self._drag_from[1]):
                    self._page_drag = False
                    self._home_sheet.move(y)
                    self.da.queue_draw()
                    self._drag_last = (x, y)
                    return True
            elif dy >= ENGAGE_PX or abs(dx) > ENGAGE_PX:
                self._home_sheet_cand = False
        if getattr(self, "_carousel_drag", False):
            self.st.theme_drag = x - self._drag_from[0]
            self.da.queue_draw()
        elif getattr(self, "_rail_drag", False):
            self.st.jump_to_letter(L.country_letter_at(self.st, y))
            self.da.queue_draw()
        elif self._slider_row is not None:
            # Live preview only; the write happens once, on release.
            self.st.brightness_drag = L.slider_pct_at(self._slider_row, x)
            self.da.queue_draw()
        elif self._help_drag and self._drag_last is not None:
            self.st.help_scroll = max(0.0, float(self.st.help_scroll) + (self._drag_last[1] - y))
            self.da.queue_draw()
        elif self._page_drag and self._drag_last is not None:
            rows = self.st.rows() if self.st.page != "theme" else []
            if self.st.page == L.COUNTRY_PAGE:
                max_s = L.country_max_scroll(self.st, rows)
            else:
                max_s = L.max_scroll(rows)
            # Content follows the finger past either edge with rubber-band
            # resistance (capstan_ui.scroll), short pages included.
            scroll, over = self._rubber.drag(self._drag_last[1] - y, 0.0, max(0.0, max_s))
            if getattr(self, "_scroller", None) is not None and self._scroller.dragging:
                self._scroller.move(y)
            armed = False
            radio = self.st.can_pull_refresh() if hasattr(self.st, "can_pull_refresh") else None
            if radio and over < 0.0 and not self.st.scanning.get(radio):
                from capstan_ui.scroll import rubber_band_inverse
                armed = rubber_band_inverse(-over) >= float(getattr(self.st, "PULL_REFRESH_PX", 90.0))
            if (scroll != self.st.page_scroll or over != self.st.page_overscroll
                    or armed != bool(getattr(self.st, "pull_refresh_armed", False))):
                self.st.page_scroll = scroll
                self.st.page_overscroll = over
                self.st.pull_refresh_armed = armed
                self.da.queue_draw()
        self._drag_last = (x, y)
        return True

    def _release(self, e) -> bool:  # noqa: ANN001
        if not self._pressed:
            return True
        self._pressed = False
        x, y = self._xy(e)
        if getattr(self, "_home_sheet_on", False):
            self._drag_from = None
            self._home_sheet_cand = False
            self._home_sheet.move(y)
            self._home_sheet.release()
            self._start_home_settle()
            return True
        self._home_sheet_cand = False
        mp = getattr(self, "_minpress", None)
        if mp is not None:
            # 90 ms minimum press: a shown press keeps its look, then acts
            mp.up(lambda: self._release_at(x, y), visible=self._press_rect is not None)
            return True
        return self._release_at(x, y)

    def _spring_back(self) -> None:
        """Ease the page back from an overscroll synced to the display frame clock."""
        if not self._rubber.release(float(self.st.page_overscroll or 0.0)):
            self.st.page_overscroll = 0.0
            return
        if getattr(self, "_spring_id", 0):
            return

        def tick(*_a) -> bool:
            o, done = self._rubber.step()
            self.st.page_overscroll = o
            self.da.queue_draw()
            if done or not self._rubber.active:
                self._spring_id = 0
                self.st.page_overscroll = 0.0
                return False
            return True

        try:
            self._spring_id = self.da.add_tick_callback(tick)
        except Exception:
            self._spring_id = self.GLib.timeout_add(16, tick)

    def _release_at(self, x: float, y: float) -> bool:
        self._press_set(None, None)
        armed_pull = bool(getattr(self.st, "pull_refresh_armed", False)) and float(self.st.page_overscroll or 0.0) < 0.0
        self.st.pull_refresh_armed = False
        if armed_pull and hasattr(self.st, "pull_refresh"):
            self.st.pull_refresh()
        if self.st.page_overscroll:
            self._spring_back()
        start = self._drag_from
        self._drag_from = None
        if self._edge_drag:
            self._edge_drag = False
            return True
        if start is None:
            return True
        if getattr(self, "_carousel_drag", False):
            self._carousel_drag = False
            dx = x - start[0]
            self.st.theme_drag = 0.0
            if abs(dx) > TAP_SLOP:
                self.st.theme_swipe(dx)
                self.da.queue_draw()
                return True
        if getattr(self, "_rail_drag", False):
            self._rail_drag = False
            self.st.rail_letter = ""
            self.da.queue_draw()
            return True
        if self._slider_row is not None:
            pct = L.slider_pct_at(self._slider_row, x)
            self._slider_row = None
            self.st.set_brightness_pct(pct)
            self.da.queue_draw()
            return True
        if self._help_drag and (abs(y - start[1]) > TAP_SLOP):
            self._help_drag = False
            self._page_drag = False
            return True
        if self._page_drag and (abs(y - start[1]) > TAP_SLOP):
            self._page_drag = False
            self._help_drag = False
            sc = getattr(self, "_scroller", None)
            if sc is not None and sc.dragging and not self.st.page_overscroll:
                sc.pos = float(self.st.page_scroll or 0.0)
                sc.release(y)
                self._start_fling()
            return True
        self._help_drag = False
        self._page_drag = False
        if is_back_swipe(start, (x, y)) and not self.st.help_topic:
            if self.st.go_back():
                self._sync_caret()
                self.da.queue_draw()
            return True
        # A tap, not a swipe: the finger stayed close to the press point.
        if abs(x - start[0]) > TAP_SLOP or abs(y - start[1]) > TAP_SLOP:
            return True
        result = self.st.handle_hit(self._hit(start[0], start[1]))
        self._sync_caret(reset_on=True)
        if result == "home":
            self.go_home()
            return True
        if result == "player-sound":
            self._open_player_sound()
            return True
        if self.st.visible:
            self.da.queue_draw()
        return True

    def _touch(self, w, e) -> bool:  # noqa: ANN001
        Gdk = self.Gdk
        t = e.get_event_type()
        if t == Gdk.EventType.TOUCH_BEGIN:
            self._press(e)
        elif t == Gdk.EventType.TOUCH_UPDATE:
            self._motion(e)
        elif t == Gdk.EventType.TOUCH_END:
            self._release(e)
        elif t == Gdk.EventType.TOUCH_CANCEL:
            self._press_set(None, None)
            self._pressed = False
            self._drag_from = None
            self._edge_drag = False
            self._stop_fling()
            if getattr(self, "_home_sheet_on", False) and self._home_sheet.dragging:
                self._home_sheet.release()
                self._start_home_settle()
            self._home_sheet_cand = False
            self._slider_row = None
            self._page_drag = False
            self._rail_drag = False
            self._carousel_drag = False
            self.st.theme_drag = 0.0
            self.st.brightness_drag = None
            if self.st.rail_letter:
                self.st.rail_letter = ""
        return True


    def _key(self, _w, e) -> bool:  # noqa: ANN001
        """Country search typing (capstan-osk or a physical keyboard).

        Other pages still swallow keys: this app must not close on Escape
        or steal system edge gestures.
        """
        st = self.st
        wifi_entry = st.page in {"wireless/wifi/join", "wireless/wifi/other"} or bool(st.wifi_field)
        bt_entry = st.page == "wireless/bluetooth/pair" or bool(st.bt_field)
        qobuz_entry = st.page == "streaming/qobuz/sign-in"
        if (st.page != L.COUNTRY_PAGE and not st.search_focused and not wifi_entry and not bt_entry
                and not qobuz_entry):
            return True
        Gdk = self.Gdk
        name = Gdk.keyval_name(e.keyval) or ""
        if name in {"Shift_L", "Shift_R", "Control_L", "Control_R",
                    "Alt_L", "Alt_R", "Meta_L", "Meta_R", "Super_L", "Super_R"}:
            return True
        try:
            if e.state & Gdk.ModifierType.CONTROL_MASK:
                return True
        except Exception:
            pass
        ch = chr(Gdk.keyval_to_unicode(e.keyval) or 0)
        if (len(name) != 1 and ch.isprintable() and ch
                and name not in {"BackSpace", "Return", "space", "Escape", "KP_Enter"}):
            name = ch
        result = st.search_key(name) if (st.page == L.COUNTRY_PAGE or st.search_focused) else ""
        if not result and wifi_entry:
            result = st.wifi_key(name)
        if not result and bt_entry:
            result = st.bt_key(name)
        if not result and qobuz_entry:
            result = st.qobuz_key(name)
        if result == "redraw" and st.visible:
            self._sync_caret(reset_on=True)
            self.da.queue_draw()
        return True

    def _on_draw(self, widget, cr) -> bool:  # noqa: ANN001
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        if getattr(self, "_home_sheet_on", False) and getattr(self, "_home_sheet_front", None) is not None:
            from capstan_ui.sheet import paint_home_surface

            paint_home_surface(cr, self._home_sheet_front, self._home_sheet.shown(), L.W, L.H)
            return False
        if abs(float(getattr(self.st, "page_overscroll", 0.0) or 0.0)) > 0.01:
            # Active rubber-band overscroll / pull-to-refresh: paint directly so the
            # steady-state resting frame cache stays intact and overscroll renders live.
            draw_settings(cr, self.st)
        else:
            cache = self.frames.get(self.st.page)
            if not paint_settings_frame(cr, self.st, cache):
                try:
                    capture_settings_frame(self.st, cache)
                    cache.paint(cr)
                except Exception:
                    draw_settings(cr, self.st)
        if self._press_rect is not None and not self._paint_pressed_pad(cr):
            from capstan_ui.controls import paint_press_wash

            if L.list_style():
                from capstan_ui import listskin as S

                paint_press_wash(cr, self._press_rect, radius=S.card_radius())
            else:
                paint_press_wash(cr, self._press_rect)
        waiting = [p for p in self._pending_open if not p.replied]
        if waiting:
            from gi.repository import GLib

            def after_paint() -> bool:
                for p in waiting:
                    p.on_drawn()
                self._pending_open = [p for p in self._pending_open if not p.replied]
                return False

            GLib.idle_add(after_paint)
        return False


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _hidden, requested, _hide = parse_startup(argv)
    if requested and normalize_page(requested) is None:
        print(f"capstan-settings: unknown page {requested!r} (use {', '.join(PAGES)})", file=sys.stderr)
        return 2
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gio, Gtk

    app = Gtk.Application(application_id=SETTINGS_APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    state: dict[str, SettingsWindow] = {}

    def on_command_line(application, cmdline) -> int:  # noqa: ANN001
        args = [a for a in cmdline.get_arguments()[1:]]
        hidden, requested, hide = parse_startup(args)
        v = requested or DEFAULT_PAGE
        if "win" not in state:
            state["win"] = SettingsWindow(application)
            application.hold()
        already = state["win"].is_visible()
        if hide:
            state["win"].hide()
        if should_present(hidden=hidden, page=requested, already_visible=already, hide=hide):
            if normalize_page(v) or not requested:
                state["win"].show(v)
            else:
                print(f"capstan-settings: unknown page {v!r} (use {', '.join(PAGES)})", file=sys.stderr)
        return 0

    app.connect("command-line", on_command_line)
    return app.run([sys.argv[0]] + argv)


if __name__ == "__main__":
    sys.exit(main())
