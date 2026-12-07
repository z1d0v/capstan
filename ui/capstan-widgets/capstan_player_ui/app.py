"""capstan-player-ui: fullscreen window for the player (GTK3 + Cairo; sway, Hyprland fallback).

Single instance: Gtk.Application with id org.capstan.PlayerUI owns that
bus name. A second `capstan-player-ui player` forwards its view to the running
one and exits; capstan-player's OpenView also emits ViewRequested, which the
running UI answers by raising itself. Closing (swipe down on the cover,
or Escape) hides the window back to home; the process stays so the next
tap is instant.

CPU budget (llvmpipe): no animation loop. While visible and playing, a
1 s tick redraws only the seek strip (plus the track-list box on that
page). The VHS-style cover intro is 4 frames, about 200 ms, cover only
(CAPSTAN_UI_FADE=0 turns it off).
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any

from . import layout as L
from .client import UI_APP_ID, PlayerClient
from .gestures import Controller
from .model import UIState
from .pages import KNOWN_VIEWS, LIBRARY_SCREENS, route_view
from .render import art_file, draw_screen, seek_rect

from capstan_ui.style import SCREEN_W as DESIGN_WIDTH
from capstan_ui import config as _config
from capstan_ui.mainloop import once
FADE_STEPS = (0.25, 0.5, 0.75, 1.0)
FADE_MS = 50
TOAST_MS = 2000


def ui_scale(logical_width: int | None) -> float:
    """Design px -> logical px before the window has a size (capstan_ui.uiscale);
    _on_alloc then follows the real allocation."""
    from capstan_ui.uiscale import design_scale

    return design_scale(logical_width, DESIGN_WIDTH)


def fade_enabled() -> bool:
    return _config.get("CAPSTAN_UI_FADE", "1") not in ("0", "off", "no")


def parse_startup(argv: list[str] | None) -> tuple[bool, str | None, bool]:
    """Return (hidden, view, hide). view is None when the command line named none."""
    import argparse

    p = argparse.ArgumentParser(prog="capstan-player-ui", description="Capstan full-screen player")
    p.add_argument("view", nargs="?", default=None, help="player | library | eq | sound")
    p.add_argument("--windowed", action="store_true", help="regular window, not fullscreen (development)")
    p.add_argument("--hidden", action="store_true",
                   help="start without showing a window (used by the user unit)")
    p.add_argument("--hide", action="store_true",
                   help="hide the running full-screen UI (go home)")
    args, _ = p.parse_known_args(list(argv or []))
    if args.windowed:
        os.environ["CAPSTAN_UI_WINDOWED"] = "1"
    view = (args.view or "").strip().lower() or None
    hidden = bool(args.hidden) or bool(args.hide)
    return hidden, view, bool(args.hide)


def boot_to_player_start(*, hidden: bool, view: str | None, hide: bool = False,
                         check=None) -> bool:
    """A fresh `--hidden` start (the session's user unit) shows the player when
    home.boot_to_player is on and this is the session's first start. An
    explicit view or --hide is handled by should_present() as before.
    `check` defaults to homeprefs.boot_to_player_now (reads home.json and
    claims the once-per-session marker)."""
    if not hidden or hide or view:
        return False
    if check is None:
        from capstan_ui.homeprefs import boot_to_player_now as check
    try:
        return bool(check())
    except Exception as exc:  # a broken prefs file must never block startup
        print(f"capstan-player-ui: boot_to_player check failed ({exc})", file=sys.stderr)
        return False


def parse_view(argv: list[str]) -> str:
    _hidden, view, _hide = parse_startup(argv)
    return view or "player"


def should_present(*, hidden: bool, view: str | None, already_visible: bool,
                   hide: bool = False) -> bool:
    """Whether the player window should be shown after this start or command line.

    --hidden keeps a freshly started process in the background so a service
    restart does not pop the full player. An explicit view (OpenView /
    `capstan-player-ui player`) still shows the window. --hidden is ignored
    once the window is already visible so a later flag cannot hide it.
    --hide always hides the running window (used by GoHome).
    """
    if hide:
        return False
    if already_visible:
        return True
    if view:
        return True
    return not hidden


class PlayerWindow:
    def __init__(self, app, existing: tuple | None = None) -> None:  # noqa: ANN001
        from gi.repository import Gdk, Gtk

        self.Gtk, self.Gdk = Gtk, Gdk
        self.app = app
        self.st = UIState()
        self.st.nav.visible = False  # stay hidden until show(); --hidden must not present
        from capstan_ui.framecache import FrameCache

        self.frames = FrameCache()
        self.client = PlayerClient(self._on_client)
        self.ctl = Controller(self.st, self.client, on_close=self.close_or_stay, toast=self.show_toast)
        self.ctl.on_library_applied = self._prefetch_covers
        # pull-to-refresh waits for an in-flight library reload before it counts new albums
        self.ctl.reload_busy = lambda: bool(getattr(self, "_lib_fetching", False)) or self.st.lib.refresh_pending
        # Top-zone drags feed the shell's shade sheet (fire-and-forget D-Bus),
        # off the UI thread. Import lazily so cold boot never talks to the session
        # bus (or starts a worker) before frame 1; the gesture itself is unchanged.
        def _lazy_shade_pull(*args, **kwargs):  # noqa: ANN002, ANN003
            try:
                from capstan_ui.shadepull import default_feed

                feed = default_feed()
            except Exception:
                feed = None
            self.ctl.on_shade_pull = feed
            if feed is None:
                return None
            return feed(*args, **kwargs)

        self.ctl.on_shade_pull = _lazy_shade_pull
        # Sound pages: a busy (exit 3) revert, a dropped capability or a late
        # `dsp status` answer repaints at once; status is read off the UI thread.
        self.ctl.on_redraw = self._redraw_soon
        self.ctl.on_library_retry = self._reload_library_bg
        self.ctl.on_mode_change = self._on_mode_change
        self.ctl.on_stream_load = self._load_stream_bg
        self.ctl.on_stream_album = self._load_stream_album_bg
        self.ctl.on_stream_playlist = self._load_stream_playlist_bg
        self.ctl.on_stream_play = self._play_stream_bg
        self.ctl.on_stream_seek = self._seek_stream_bg
        self.ctl.on_stream_search = self._search_stream_bg
        self._stream_client = None
        self._stream_search_timer = 0
        self._stream_search_gen = 0
        self._sync_stream_availability()
        self.ctl.status_async = True
        # Timers for the keyboard idle hide and the search-pick fade (presstime),
        # the 90 ms minimum press and the long-press on track rows.
        from gi.repository import GLib
        from capstan_ui.presstime import MinPress

        self.ctl.schedule = lambda ms, cb: GLib.timeout_add(int(ms), cb)
        self._minpress = MinPress(schedule=self.ctl.schedule)
        self._press_serial = 0
        self._tick_id = 0
        self._fade_id = 0
        self._toast_id = 0
        self._last_file = None
        self._reveal_key = None    # covermatch.cover_key of the cover last revealed
        self._last_album_key = None
        from .covermatch import CoverFollower

        self._cover = CoverFollower()  # keyed on the cover identity, not the track
        self._cover_gap_id = 0
        self._cover_anim_id = 0
        self._cover_worker = None  # capstan_ui.covercolor.Worker, started on first use

        if existing is not None:
            win, da = existing
        else:
            win = Gtk.ApplicationWindow(application=app)
            win.set_title("Capstan player")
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
            win.add(da)
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.TOUCH_MASK | Gdk.EventMask.KEY_PRESS_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", lambda w, e: self._press(e))
        da.connect("motion-notify-event", lambda w, e: self._motion(e))
        da.connect("button-release-event", lambda w, e: self._release(e))
        da.connect("touch-event", self._touch)
        win.connect("key-press-event", self._key)
        win.connect("delete-event", lambda *a: self.hide() or True)
        self.win, self.da = win, da
        self.scale = 1.0
        self._pressed = False
        self._draw_dirty = False
        self._scroll_dirty = False  # only a library list's offset changed
        self._frame_tick = 0
        from . import listcache

        self.lists = listcache.ListCache()  # pre-rendered list tiles (scrolling)
        self._build_id = 0
        self._last_input = 0.0
        from capstan_ui import opaque, style as _style

        # Opaque surface (sway+pixman: 12-15 fps without the region, ~57 with it).
        # During a bottom swipe-up to home, _update_home_opaque() trims the region
        # to the sliding player strip, and _on_sheet_state restores full opaque.
        self._set_opaque = opaque.track(win, lambda: opaque.solid(_style.FULL_BG))
        self.ctl.on_sheet_state = self._on_sheet_state
        self.ctl.on_redraw = self._redraw_soon
        da.connect("size-allocate", self._on_alloc)
        self._keep_fullscreen()
        self._watch_audio()
        self._watch_theme()
        self._watch_panel()
        self._register_hide()

    def adopt_visible(self, surface=None) -> None:  # noqa: ANN001
        """Take over the full-screen window fastboot.py already presented (cached
        first-frame PNG, READY=1 and capstan-player-ui.shown already sent).

        The first-frame marker is pre-set to done, so the first live draw does not
        signal or run the after-first-frame work twice. The PNG stays the frame
        only when its tag still matches the primed track with the full theme key
        (the same check as _load_disk_first_frame); otherwise the next draw is live."""
        self.st.nav.visible = True
        self.st.nav.screen = "player"
        self._drew_once = True
        self._shown_once = True
        self._first_frame().state = "done"
        try:
            alloc = self.da.get_allocation()
            if alloc.width > 1:
                self._on_alloc(self.da, alloc)   # already allocated: size-allocate will not fire again
        except Exception:
            pass
        self.start(presenting=True)
        if surface is not None:
            try:
                from . import laststate
                from .render import player_frame_key

                data = getattr(self, "_primed_data", None)
                if data and laststate.frame_saved(laststate.frame_tag(data, self._theme_frame_key()),
                                                  self._theme_frame_key()):
                    self.frames.surface = surface
                    self.frames.key = player_frame_key(self.st)
                    _boot("fastboot-frame-adopted")
            except Exception:
                pass
        self._after_first_frame()
        self.da.grab_focus()
        self.da.queue_draw()

    def _watch_panel(self) -> None:
        """Panel off (/run/capstan/screen): the spectrum timer stops and the feed unsubscribes, so
        capstan-levels drops MPD's levels tap (which kept capstan-sys off the low-power output). Panel on
        with the page showing: reconnect and resume. Event-driven (GIO monitor), nothing runs while off."""
        from .panel import PanelWatch

        def changed(off: bool) -> None:
            print(f"capstan-player-ui: panel {'off' if off else 'on'}", file=sys.stderr, flush=True)
            self._update_tick()   # the 1 s time tick and the spectrum both follow the panel
            if not off and self._tick_id:
                self._tick()      # the time is current on the first lit frame, not a second later

        self._panel = PanelWatch(changed)
        self._panel.start()

    def _panel_off(self) -> bool:
        p = getattr(self, "_panel", None)
        return bool(p is not None and p.off)

    def _watch_theme(self) -> None:
        """`capstan-theme set` -> reload stamp / current symlink -> live re-theme."""
        from capstan_ui import style, theme

        def on_theme(th) -> None:  # noqa: ANN001
            style.retheme(th)
            from . import listcache

            listcache.invalidate()
            self.frames.clear()
            self._cover_update(animate=False)  # a theme without the option drops the tint
            self._set_opaque()
            if self.st.nav.visible:
                self.da.queue_draw()
            # Recapture off the current callback so the first frame can draw live.
            try:
                from gi.repository import GLib

                GLib.idle_add(self._cache_frame_idle)
            except Exception:
                pass

        try:
            self._theme_watch = theme.watch(on_theme)
        except Exception as exc:  # no GLib file monitor: themes apply on restart
            print(f"capstan-player-ui: theme watch unavailable ({exc})", file=sys.stderr)

    def handle_audio_update(self, status=None) -> bool:
        """Apply a parsed audio.json status. False if unchanged (no redraw).

        capstan-audio-route rewrites the file every couple of seconds with
        identical content; a full-window queue_draw here was a 50 ms hitch
        during library scroll. Unchanged status returns immediately. A real
        change damages only the quality line, mute/volume strip, play
        button and mini-player.
        """
        from capstan_player import audio_status

        new = audio_status.read() if status is None else status
        old = self.st.audio
        if new == old:
            return False
        self.st.audio = new
        self._update_tick()
        if self.st.nav.visible:
            for rect in L.audio_damage_rects():
                self._area(rect)
        elif hasattr(self, "frames"):
            self.frames.clear()
        return True

    def _apply_active_stream(self, stream: Any) -> None:
        """Overlay an active capstan-stream track onto UIState without leaking paused MPD data."""
        from .pages import sync_notes

        st = self.st
        st.stream = stream
        self._stream_read_at = time.monotonic()
        self._last_file = None
        self._last_album_key = None
        st.np = stream.to_now_playing()
        st.art_path = stream.cover_path or ""
        st.file = ""
        st.favorite = False
        st.bio = {}
        st.album = {}
        st.album_tracks = {"tracks": [], "current": ""}
        sync_notes(st)

    def handle_stream_update(self, status: Any = None) -> bool:
        """Apply capstan-stream's stream.json (optional package, read-only)."""
        from capstan_player import stream_status

        new = stream_status.read() if status is None else status
        local_np = getattr(getattr(self, "client", None), "np", None)
        effective = new if stream_status.takes_precedence(new, local_np) else stream_status.StreamStatus()
        old = getattr(self.st, "stream", None)
        if effective == old:
            return False
        if effective.active:
            self._apply_active_stream(effective)
            self._cover_update(animate=self.st.nav.visible)
        else:
            self.st.stream = effective
            self._last_file = None  # force full MPD restore now that stream ended or yielded
            self._last_album_key = None
            self._sync_body(full=True)
            return True
        self._update_tick()
        if self.st.nav.visible:
            self.da.queue_draw()
        return True

    def _watch_audio(self) -> None:
        """/run/capstan/audio.json (capstan-audio-route): read-only, for the
        "muted" line. The UI never writes it. Also starts the optional
        capstan-stream watch."""
        from capstan_player import audio_status

        self.st.audio = audio_status.read()
        try:
            from gi.repository import Gio

            f = Gio.File.new_for_path(str(audio_status.status_path()))
            self._audio_mon = f.get_parent().monitor_directory(Gio.FileMonitorFlags.NONE, None)

            def changed(_m, child, _o, _ev) -> None:  # noqa: ANN001
                if child is not None and child.get_basename() == f.get_basename():
                    self.handle_audio_update()

            self._audio_mon.connect("changed", changed)
        except Exception:
            self._audio_mon = None  # /run/capstan may not exist yet; re-read on every sync
        self._watch_stream()

    def _watch_stream(self) -> None:
        """Optional capstan-stream: watch its runtime dir for stream.json (no polling)."""
        from capstan_player import stream_status
        from capstan_ui.filewatch import DirFileWatcher

        self.st.stream = stream_status.read()
        self._stream_watcher = DirFileWatcher(
            stream_status.run_dir(),
            (stream_status.status_path().name,),
            self.handle_stream_update,
        )
        self._stream_watcher.start()

    # --- lifecycle ------------------------------------------------------------

    def start(self, presenting: bool = False) -> None:
        """Connect and take the first snapshot.

        presenting: this start shows the window at once (boot to player, a
        theme without home, an explicit view). Then nothing is pre-rendered
        while hidden (the window draws live or blits the disk-cached first
        frame a moment later), and when the player service is not up yet
        (cold boot, since capstan-player.service is ordered After=player-ui)
        the first frame shows the last track from laststate until MPRIS
        answers."""
        self._presenting = bool(presenting)
        self._primed = False
        self._primed_data = None
        self.client.start()
        if presenting and not self.client.answered and not self.client.np.has_track:
            self._prime_from_last()
        self._sync(full=True)

    # --- startup from the last shown track (laststate) -----------------------------

    PRIME_TIMEOUT_MS = 20000   # no service by then: show what it would have shown

    @staticmethod
    def _theme_frame_key() -> str:
        try:
            from capstan_ui import look, theme
            from capstan_ui.controls import layout_signature

            cur = theme.current()
            tid = str(cur.id or "")
            if getattr(cur, "mode_name", None):
                tid = f"{tid}:{cur.mode_name}"
            return f"{tid}|{layout_signature()}|{look.signature()}"
        except Exception:
            return ""

    def _load_disk_first_frame(self) -> bool:
        """Populate FrameCache from the persisted paused PNG when it matches
        the primed track and active theme (avoids Pango/Fontconfig + JPEG decode
        on frame 1)."""
        data = getattr(self, "_primed_data", None)
        if not data or not getattr(self, "_primed", False) or self.st.nav.screen != "player":
            return False
        try:
            from . import laststate
            from .render import player_frame_key

            tag = laststate.frame_tag(data, self._theme_frame_key())
            surf = laststate.load_frame(tag)
            if surf is None:
                return False
            self.frames.surface = surf
            self.frames.key = player_frame_key(self.st)
            _boot("disk-frame-loaded")
            return True
        except Exception:
            return False

    def _prime_from_last(self) -> bool:
        from . import laststate

        data = laststate.load()
        if not data:
            return False
        from capstan_player_ui.model import UIState

        tmp = UIState()
        if not laststate.prime(tmp, data):
            return False
        c = self.client
        c.np = tmp.np
        c.file = tmp.file
        c._set_pos(tmp.np.position_s)
        self._primed = True
        self._primed_data = data
        self._primed_extra = {"favorite": tmp.favorite, "queue": tmp.queue}
        try:
            from gi.repository import GLib

            self._prime_timer = GLib.timeout_add(self.PRIME_TIMEOUT_MS, self._prime_expired)
        except Exception:
            self._prime_timer = 0
        _boot("primed")
        return True

    def _prime_expired(self) -> bool:
        self._prime_timer = 0
        if self._primed:
            self.client.snapshot()
            self._unprime()
            self._sync(full=True)
        return False

    def _unprime(self) -> None:
        """MPRIS answered (or never did): drop the cached track; the next sync
        loads the live one exactly like a normal start (no reveal, fresh
        favourite / queue / album tracks)."""
        if not getattr(self, "_primed", False):
            return
        self._primed = False
        tid = getattr(self, "_prime_timer", 0)
        if tid:
            try:
                from gi.repository import GLib

                GLib.source_remove(tid)
            except Exception:
                pass
            self._prime_timer = 0
        self._last_file = None
        self._last_album_key = None
        self._reveal_key = None
        _boot("unprimed")
        st = self.st
        if not self.client.np.has_track and st.nav.visible and st.nav.screen == "player" \
                and not self._last_input and not st.nav.overlay:
            # Same landing as a start without the cache: no track -> the library.
            from .pages import player_landing_screen

            st.np = self.client.np
            st.nav.screen = player_landing_screen(False)
            if st.nav.screen in ("library", "search"):
                st.search.tracks_loaded = False
                self.ctl.load_library(force=True)

    def _save_last_soon(self) -> None:
        """Debounced (1 s) write of the shown track for the next start."""
        if getattr(self, "_primed", False) or getattr(self, "_last_save_id", 0):
            return
        try:
            from gi.repository import GLib
        except Exception:
            return

        def run() -> bool:
            self._last_save_id = 0
            if not getattr(self, "_primed", False):
                from . import laststate

                snap = laststate.snapshot(self.st)
                laststate.save(snap)
                if (
                    snap
                    and self.st.nav.screen == "player"
                    and not self.st.nav.overlay
                    and self.st.np.status != "Playing"
                ):
                    self._save_first_frame(snap)
                elif snap and not getattr(self, "_ff_skip_logged", False):
                    self._ff_skip_logged = True
                    print(f"capstan-player-ui: first frame not kept (screen={self.st.nav.screen} "
                          f"overlay={self.st.nav.overlay or '-'} status={self.st.np.status})", file=sys.stderr)
            return False

        self._last_save_id = GLib.timeout_add(1000, run)

    def _save_first_frame(self, snap: dict) -> None:
        """Keep the next cold boot's first frame (paused player view) on disk, PNG-encoded off the main loop.
        One stderr line per new frame tag says whether it was written (perf/boot-tier1)."""
        from . import laststate
        from .render import player_frame_key

        theme_key = self._theme_frame_key()
        tag = laststate.frame_tag(snap, theme_key)
        if laststate.frame_saved(tag, theme_key):
            return
        if self.st.nav.visible and getattr(self.frames, "key", None) != player_frame_key(self.st):
            # the cached frame predates the library/cover: draw the current view once (only when the track,
            # position or theme changed since the last saved frame)
            self.cache_frame()
        if getattr(self.frames, "key", None) == player_frame_key(self.st):
            why = "saving" if laststate.save_frame_async(self.frames.surface, tag, theme_key) else "busy"
        else:
            why = "frame key changed while drawing" if self.st.nav.visible else "window hidden"
        if getattr(self, "_ff_logged", None) != tag:
            self._ff_logged = tag
            print(f"capstan-player-ui: first frame {tag[:8]}: {why}", file=sys.stderr)

    def _after_first_frame(self) -> None:
        """Idle work moved behind the first presented frame (startup
        2026-11-23): capture the hidden landing frame and persist the next
        start's cached track + first-frame PNG. Live MPRIS replaces the primed
        track when capstan-player answers with one (_on_client)."""
        try:
            from gi.repository import GLib
        except Exception:
            return

        def run() -> bool:
            if not self.st.nav.visible:
                from .pages import player_landing_screen

                self.st.nav.screen = player_landing_screen(self.st.has_track)
            self.cache_frame()
            self._save_last_soon()
            _boot("idle-done")
            return False

        GLib.idle_add(run, priority=GLib.PRIORITY_LOW)

    def _cache_frame_idle(self) -> bool:
        self.cache_frame()
        return False

    def cache_frame(self) -> None:
        """Pre-render the current view into one 720x1280 ARGB surface."""
        try:
            from .render import capture_player_frame

            capture_player_frame(self.st, self.frames)
        except Exception as exc:
            print(f"capstan-player-ui: frame cache off ({exc})", file=sys.stderr)
            try:
                self.frames.clear()
            except Exception:
                pass

    def warm_hidden(self) -> None:
        """While --hidden, pre-render the landing view and warm fonts/icons.

        Reads the already-taken MPRIS snapshot only; never starts playback
        or writes MPD state. The window stays unmapped.
        """
        if self.st.nav.visible:
            return
        try:
            from capstan_ui import theme
            theme.register_fonts()
        except Exception:
            pass
        from .pages import player_landing_screen

        self.st.nav.screen = player_landing_screen(self.st.has_track)
        self.cache_frame()

    def show(self, view: str = "player") -> None:
        # Use the current snapshot so an empty player opens the library,
        # while an active stream opens the player even if MPD has no track.
        from capstan_player import stream_status

        stream = stream_status.read()
        local_np = getattr(getattr(self, "client", None), "np", None)
        if stream_status.takes_precedence(stream, local_np):
            self._apply_active_stream(stream)
        else:
            self.st.stream = stream_status.StreamStatus()
            if local_np is not None:
                self.st.np = local_np
        self._sync_stream_availability()
        norm_view = (view or "").strip().lower()
        if norm_view == "streaming":
            self.st.streaming.mode = "streaming"
            self._on_mode_change("streaming", auto_wifi=True)
        elif norm_view == "library":
            self.st.streaming.mode = "library"
            try:
                from capstan_ui import playermode

                playermode.save("library", self.st.streaming.service)
            except Exception:
                pass
        if not self.st.nav.open_view(view, has_track=self.st.has_track):
            return
        if self.st.nav.screen != "search" and self.st.search.focused:
            self.ctl.search_focus(False)
        if self.st.nav.screen in ("library", "search"):
            if self.st.streaming.is_streaming:
                self._load_stream_bg(force=False)
            else:
                self.st.search.tracks_loaded = False  # refresh the search catalog with the library
                self.ctl.load_library(force=True)
            if self.st.nav.screen == "search":
                self.ctl.open_search(push=False)  # field focused, capstan-osk shown
        elif self.st.nav.screen in ("eq", "eq-presets", "sound", "phase", "replaygain", "normalizer"):
            self.ctl.load_sound()
        mon_w = None
        try:
            disp = self.Gdk.Display.get_default()
            mon = disp.get_primary_monitor() or disp.get_monitor(0)
            mon_w = int(mon.get_geometry().width)
        except Exception:
            pass
        self.scale = ui_scale(mon_w)
        self.st.scale = self.scale
        self.win.set_default_size(round(L.W * self.scale), round(L.H * self.scale))
        if not _config.get("CAPSTAN_UI_WINDOWED"):
            self.win.fullscreen()
            from gi.repository import GLib

            GLib.timeout_add(400, self._ensure_fullscreen)
        self._frame_first = True   # the frame cached while hidden may paint the first frame only
        self._set_opaque()
        self.win.show_all()
        self.win.present()
        self.da.grab_focus()
        if getattr(self, "_presenting", False) and not getattr(self, "_shown_once", False):
            # The first start's state is already primed (or snapshotted) in start();
            # skip a duplicate GetAll and hydrate the disk-cached first frame PNG if valid.
            self._shown_once = True
            self._sync(full=True)
            self._load_disk_first_frame()
            return
        self._shown_once = True
        self.client.snapshot()
        self._sync(full=True)

    def close_or_stay(self) -> None:
        """Where the player used to go home (back from the first page, the
        W button): hide it, unless the theme has no home screen, in which
        case the player is the base and stays up."""
        from capstan_ui import theme

        if theme.has_home():
            self.hide()

    def hide(self) -> None:
        self.ctl.search_focus(False)  # puts capstan-osk away if the search field had it
        self.st.nav.visible = False
        self._stop_tick()
        self.win.hide()

    def _on_sheet_state(self, kind: str, active: bool) -> None:
        if kind != "home":
            return
        if active:
            self._update_home_opaque()
        else:
            self._set_opaque()

    def _update_home_opaque(self) -> None:
        """Keep the Wayland opaque region matching only the sliding player strip
        above the transparent lower reveal, so sway+pixman blends neither half."""
        gw = self.win.get_window() if self.win is not None else None
        if gw is None:
            return
        try:
            import cairo
            from capstan_ui import opaque

            if not opaque.enabled():
                gw.set_opaque_region(None)
                return
            w = int(self.win.get_allocated_width())
            h = int(self.win.get_allocated_height())
            p = max(0.0, min(1.0, float(self.ctl.sheet.shown())))
            edge = max(0, min(h, int(round(p * h))))
            if w > 0 and edge > 0:
                gw.set_opaque_region(cairo.Region([cairo.RectangleInt(0, 0, w, edge)]))
            else:
                gw.set_opaque_region(None)
        except Exception:
            pass

    def _register_hide(self) -> None:
        """org.capstan.PlayerUI.Hide at /org/capstan/PlayerUI (a hide target for Shell.GoHome)."""
        from capstan_shell.home import PLAYER_UI_INTROSPECTION_XML, PLAYER_UI_PATH

        try:
            from gi.repository import Gio

            conn = self.app.get_dbus_connection()
            if conn is None:
                return
            info = Gio.DBusNodeInfo.new_for_xml(PLAYER_UI_INTROSPECTION_XML)

            def on_method(connection, sender, path, iface, method, params, invocation):  # noqa: ANN001
                if method == "Hide":
                    if not getattr(self.ctl, "home_sheet_active", False):
                        from gi.repository import GLib

                        GLib.idle_add(once(self.hide))
                    invocation.return_value(None)
                    return
                invocation.return_error_literal(
                    "org.freedesktop.DBus.Error.UnknownMethod",
                    f"unknown method {method}",
                )

            conn.register_object(PLAYER_UI_PATH, info.interfaces[0], on_method, None, None)
        except Exception as exc:
            print(f"capstan-player-ui: could not register Hide ({exc})", file=sys.stderr)

    # --- client events ------------------------------------------------------------


    def is_visible(self) -> bool:
        try:
            return bool(self.st.nav.visible) and bool(self.win.get_visible())
        except Exception:
            return bool(self.st.nav.visible)


    def _redraw_soon(self) -> None:
        """Safe from any thread: repaint the full-screen page on the GLib main loop."""
        from gi.repository import GLib

        def run() -> bool:
            da = getattr(self, "da", None)
            if da is not None and self.st.nav.visible:
                da.queue_draw()
            return False

        GLib.idle_add(run)

    def _on_client(self, what: str) -> None:
        if what.startswith("view:"):
            view = what.split(":", 1)[1]
            if route_view(view):
                self.show(view)
            elif view in KNOWN_VIEWS:
                print(f"capstan-player-ui: view {view!r} is not built yet", file=sys.stderr)
            return
        if what.startswith("scan:"):
            self._on_scan(what)
            return
        if what == "library":
            self._reload_library_bg()
            return
        if what in ("owner", "props") and getattr(self, "_primed", False):
            # perf/boot-tier1: capstan-player now starts after the first frame and can own its bus name before it
            # has read MPD. Leave the primed last track only for a real answer with a track; an answer without
            # one waits for the next props change or PRIME_TIMEOUT_MS (which still lands on the library).
            if self.client.answered and self.client.np.has_track:
                self._unprime()
            else:
                return
        if what == "queue":
            self.st.queue = self.client.get_queue()
        elif what == "playlists":
            if self.st.lib.loaded:
                self.st.lib.playlists = list(self.client.playlists() or [])
            self.st.favorite = self.client.is_favorite(self.client.file) if self.client.file else False
        self._trace_src = f"client:{what}"
        self._sync(full=what in ("props", "owner"))

    # --- unified streaming mode (optional capstan-stream daemon) ------------------

    def _get_stream_client(self):
        if self._stream_client is None:
            from .stream_client import StreamBrowseClient

            self._stream_client = StreamBrowseClient()
        return self._stream_client

    def _sync_stream_availability(self) -> None:
        try:
            from capstan_ui import playermode

            avail = playermode.streaming_available()
            self.st.streaming.available = avail
            if avail:
                saved = playermode.load()
                self.st.streaming.service = saved.get("service") or self.st.streaming.service
            else:
                self.st.streaming.mode = "library"
        except Exception:
            self.st.streaming.available = False

    def _on_mode_change(self, mode: str, auto_wifi: bool = True) -> None:
        import threading

        sm = self.st.streaming
        sm.mode = "streaming" if mode == "streaming" else "library"
        if sm.mode == "library":
            sm.wifi_connecting = False
            if not self.st.lib.loaded:
                self.ctl.load_library(force=False)
            self._redraw_soon()
            return
        # Entering Streaming mode: show cached browse immediately, ensure Wi-Fi, then refresh live.
        self._hydrate_stream_cache()
        self._redraw_soon()
        if auto_wifi:
            def _wifi_and_load() -> None:
                from gi.repository import GLib

                need_wifi = False
                try:
                    from capstan_shell import sysctl

                    wst = sysctl.wifi_status(timeout=2.0)
                    need_wifi = wst.get("state") != "connected" or not wst.get("ip")
                except Exception:
                    need_wifi = False
                if need_wifi:
                    def _mark_conn() -> bool:
                        self.st.streaming.wifi_connecting = True
                        self._redraw_soon()
                        return False

                    GLib.idle_add(_mark_conn)
                    try:
                        from capstan_shell import sysctl

                        sysctl.wifi_reconnect(timeout=30.0)
                    except Exception:
                        pass

                def _done() -> bool:
                    self.st.streaming.wifi_connecting = False
                    self._load_stream_bg(force=True)
                    return False

                GLib.idle_add(_done)

            threading.Thread(target=_wifi_and_load, name="capstan-stream-wifi", daemon=True).start()
        else:
            self._load_stream_bg(force=True)

    def _hydrate_stream_cache(self) -> None:
        client = self._get_stream_client()
        sm = self.st.streaming
        svc = sm.service
        cached_albums = client.load_cache(svc, "albums")
        cached_playlists = client.load_cache(svc, "playlists")
        cached_tracks = client.load_cache(svc, "tracks")
        if cached_albums and not sm.albums:
            sm.albums = cached_albums
        if cached_playlists and not sm.playlists:
            sm.playlists = cached_playlists
        if cached_tracks and not sm.tracks:
            sm.tracks = cached_tracks

    def _load_stream_bg(self, force: bool = False) -> None:
        import threading

        from gi.repository import GLib

        sm = self.st.streaming
        svc = sm.service
        tab = sm.tab
        key = (svc, tab)
        if not force and sm.loaded_key == key and not sm.error:
            return
        self._hydrate_stream_cache()
        sm.loading = True
        sm.error = ""
        self._redraw_soon()

        def work() -> None:
            client = self._get_stream_client()
            svcs = client.services()
            items: list[dict] = []
            err = ""
            if svcs:
                # If the active service isn't signed in but the other is, keep user choice; report status.
                entry = svcs.get(svc)
                if isinstance(entry, dict) and entry.get("signed_in") is True:
                    if tab == "albums":
                        items, err = client.favorite_albums(svc)
                    elif tab == "playlists":
                        items, err = client.playlists(svc)
                    else:
                        items, err = client.favorite_tracks(svc)
            else:
                if tab == "albums":
                    items, err = client.favorite_albums(svc)
                elif tab == "playlists":
                    items, err = client.playlists(svc)
                else:
                    items, err = client.favorite_tracks(svc)

            def apply() -> bool:
                if sm.service != svc:
                    return False
                if svcs:
                    sm.services = svcs
                sm.loading = False
                sm.error = err
                if not err:
                    sm.loaded_key = key
                    if tab == "albums":
                        sm.albums = items
                    elif tab == "playlists":
                        sm.playlists = items
                    else:
                        sm.tracks = items
                    client.ensure_covers(items, on_ready=self._redraw_soon)
                self._redraw_soon()
                return False

            GLib.idle_add(apply)

        threading.Thread(target=work, name="capstan-stream-browse", daemon=True).start()

    def _load_stream_album_bg(self, album: dict) -> None:
        import threading

        from gi.repository import GLib

        svc = str(album.get("service") or self.st.streaming.service)
        aid = str(album.get("id") or "")
        if not aid:
            return

        def work() -> None:
            client = self._get_stream_client()
            tracks, err = client.album_tracks(svc, aid)

            def apply() -> bool:
                cur = self.st.lib.album
                if cur.get("_stream") and cur.get("id") == aid:
                    if tracks:
                        cur["tracks_list"] = tracks
                    elif err:
                        self.show_toast(err)
                    self._redraw_soon()
                return False

            GLib.idle_add(apply)

        threading.Thread(target=work, name="capstan-stream-album", daemon=True).start()

    def _load_stream_playlist_bg(self, playlist: dict) -> None:
        import threading

        from gi.repository import GLib

        svc = str(playlist.get("service") or self.st.streaming.service)
        pid = str(playlist.get("id") or "")
        if not pid:
            return

        def work() -> None:
            client = self._get_stream_client()
            tracks, err = client.playlist_tracks(svc, pid)

            def apply() -> bool:
                cur = self.st.lib.playlist
                if cur.get("_stream") and cur.get("id") == pid:
                    if tracks:
                        cur["tracks"] = tracks
                    elif err:
                        self.show_toast(err)
                    self._redraw_soon()
                return False

            GLib.idle_add(apply)

        threading.Thread(target=work, name="capstan-stream-playlist", daemon=True).start()

    def _play_stream_bg(self, service: str, tracks: list, index: int) -> None:
        import threading

        from gi.repository import GLib

        def work() -> None:
            client = self._get_stream_client()
            rep = client.play_tracks(service, tracks, index)

            def apply() -> bool:
                if not rep.get("ok"):
                    self.show_toast(str(rep.get("error") or "could not play stream"))
                else:
                    self.st.nav.push("player")
                    self.st.nav.page = "cover"
                    self._redraw_soon()
                return False

            GLib.idle_add(apply)

        threading.Thread(target=work, name="capstan-stream-play", daemon=True).start()

    def _seek_stream_bg(self, position_s: float) -> None:
        import threading

        def work() -> None:
            self._get_stream_client().seek(position_s)

        threading.Thread(target=work, name="capstan-stream-seek", daemon=True).start()

    def _search_stream_bg(self, query: str, immediate: bool = False) -> None:
        import threading

        from gi.repository import GLib

        q = (query or "").strip()
        sm = self.st.streaming
        if self._stream_search_timer:
            try:
                GLib.source_remove(self._stream_search_timer)
            except Exception:
                pass
            self._stream_search_timer = 0
        if not q:
            sm.search_query = ""
            sm.search_albums = []
            sm.search_tracks = []
            sm.search_loading = False
            self._redraw_soon()
            return
        self._stream_search_gen += 1
        gen = self._stream_search_gen
        svc = sm.service

        def _fire_search() -> bool:
            self._stream_search_timer = 0
            sm.search_query = q
            sm.search_loading = True
            sm.error = ""
            self._redraw_soon()

            def work() -> None:
                client = self._get_stream_client()
                albums, tracks, err = client.search(svc, q)

                def apply() -> bool:
                    if gen != self._stream_search_gen:
                        return False
                    sm.search_loading = False
                    sm.search_albums = albums
                    sm.search_tracks = tracks
                    sm.error = err
                    client.ensure_covers(albums + tracks, on_ready=self._redraw_soon)
                    self._redraw_soon()
                    return False

                GLib.idle_add(apply)

            threading.Thread(target=work, name="capstan-stream-search", daemon=True).start()
            return False

        if immediate:
            _fire_search()
        else:
            self._stream_search_timer = GLib.timeout_add(350, _fire_search)

    # --- library rescan (pull-to-refresh) ------------------------------------------

    def _on_scan(self, what: str) -> None:
        """ScanProgress(done, total, running): the thin bar under the tabs."""
        try:
            _k, done, total, running = what.split(":")
            scan = (int(done), int(total), running == "1")
        except ValueError:
            return
        if scan == self.st.lib.scan:
            return
        self.st.lib.scan = scan
        if self.st.nav.visible and self.st.nav.screen == "library":
            self._draw_dirty = True
            self._arm_frame_tick()

    def _reload_library_bg(self) -> None:
        """LibraryChanged: fetch the lists in a worker thread (D-Bus JSON can
        take a while on a big library), then swap them in on the GTK thread
        with the visible items kept in place. One fetch at a time; a change
        during a fetch queues exactly one more."""
        import threading

        from gi.repository import GLib

        lib = self.st.lib
        if not lib.loaded:
            return   # never opened: the next open loads it anyway
        if getattr(self, "_lib_fetching", False):
            lib.refresh_pending = True
            return
        self._lib_fetching = True
        lib.refresh_pending = False

        def work() -> None:
            try:
                data = self.ctl.library_fetch()
            except Exception as exc:  # noqa: BLE001
                print(f"capstan-player-ui: library reload failed ({exc})", file=sys.stderr)
                data = None
            GLib.idle_add(apply, data)

        def apply(data) -> bool:  # noqa: ANN001
            self._lib_fetching = False
            if data is None:
                self.ctl.library_retry_later()
            else:
                if self.ctl._kin.dragging or self.ctl._kin.animating:
                    # never swap lists under a moving finger / fling: retry shortly
                    self._lib_retry = data
                    GLib.timeout_add(150, lambda: apply(self._lib_retry) and False)
                    self._lib_fetching = True
                    return False
                if not self.ctl.library_apply(data):
                    self.ctl.library_retry_later()   # busy service: try again shortly
                if self.st.nav.visible and self.st.nav.screen in LIBRARY_SCREENS:
                    self._draw_dirty = True
                    self._arm_frame_tick()
                    self._schedule_build(120)
            if lib.refresh_pending:
                self._reload_library_bg()
            return False

        threading.Thread(target=work, name="capstan-lib-reload", daemon=True).start()

    def _sync(self, full: bool = False) -> None:
        self._sync_body(full)
        self._trace_play_state()

    # --- CAPSTAN_TRACE=1 diagnostics (capstan_ui.trace; off by default) --------------

    def _shows_playing(self) -> bool:
        try:
            return bool(self.st.audio.shows_playing(self.st.np.status, self.st.np.playing))
        except Exception:
            return bool(getattr(self.st.np, "playing", False))

    def _trace_ctx(self) -> dict:
        st = self.st
        album = st.lib.album or {}
        return {"screen": st.nav.screen or "-", "page": st.nav.page or "-",
                "overlay": st.nav.overlay or "-", "album": album.get("title") or "-"}

    def _trace_hit(self, x: float, y: float) -> str:
        try:
            if self.st.nav.screen in LIBRARY_SCREENS:
                from .libctl import lib_hit

                return lib_hit(self.st, x, y) or "-"
            return L.hit(self.st, x, y) or "-"
        except Exception:
            return "?"

    def _trace_play_state(self) -> None:
        from capstan_ui import trace

        if not trace.enabled():
            return
        np = self.st.np
        icon = "pause" if self._shows_playing() else "play"
        state = (icon, getattr(np, "status", None), bool(getattr(np, "playing", False)))
        if state == getattr(self, "_trace_last_play", None):
            return
        self._trace_last_play = state
        cstat = getattr(getattr(self.client, "np", None), "status", None)
        trace.log("play", icon=icon, src=getattr(self, "_trace_src", "") or "sync",
                  status=state[1] or "-", np_playing=int(state[2]), client=cstat or "-",
                  file=os.path.basename(self.st.file or "") or "-", **self._trace_ctx())
        self._trace_src = ""

    def _sync_body(self, full: bool = False) -> None:
        from capstan_player import audio_status, stream_status

        st, c = self.st, self.client
        st.audio = audio_status.read()
        raw_stream = stream_status.read()
        if stream_status.takes_precedence(raw_stream, c.np):
            self._apply_active_stream(raw_stream)
            self._cover_update(animate=st.nav.visible)
            self._update_tick()
            if st.nav.visible:
                self.da.queue_draw()
            return
        st.stream = stream_status.StreamStatus()
        st.np = c.np
        st.np.position_s = c.live_position(st.audio)
        if c.file != self._last_file:
            first = self._last_file is None
            self._last_file = c.file
            st.file = c.file
            st.art_path = art_file(st.np.art_url)
            st.page_scroll.clear()
            if getattr(self, "_primed", False):   # no service yet: the cached ones
                extra = getattr(self, "_primed_extra", {}) or {}
                st.favorite = bool(extra.get("favorite"))
                st.queue = extra.get("queue") or {"current": -1, "tracks": []}
                st.album_tracks = {"tracks": [], "current": ""}
            else:
                st.favorite = c.is_favorite(c.file) if c.file else False
                st.queue = c.get_queue()
                st.album_tracks = c.album_tracks() if c.file else {"tracks": [], "current": ""}
            key = (st.np.artist, st.np.album)
            if key != self._last_album_key and not getattr(self, "_primed", False):
                self._last_album_key = key
                from . import notes
                st.bio = notes.load_bio(st.np.artist)
                st.album = notes.load_album(st.np.artist, st.np.album)
            from .pages import sync_notes
            sync_notes(st)   # no bio / album notes: those pages are not in the rotation
            if self._reveal_due(first) and c.file and st.nav.visible:
                self._start_fade()
        elif full:
            art = art_file(st.np.art_url) or st.art_path
            if art != st.art_path:   # the picture arrived after the track: a real cover change
                st.art_path = art
                if self._reveal_due() and c.file and st.nav.visible:
                    self._start_fade()
        self._cover_update(animate=st.nav.visible)
        self._update_tick()
        self._save_last_soon()
        if st.nav.visible:
            self.da.queue_draw()
        elif getattr(self, "_presenting", False) and not getattr(self, "_drew_once", False):
            pass   # shown in a moment and drawn live; captured after the first frame
        else:
            from .render import player_frame_key

            if not self.frames.valid(player_frame_key(st)):
                self.cache_frame()

    # --- timers (cheap: partial redraws only) ----------------------------------------

    def _update_tick(self) -> None:
        from gi.repository import GLib

        want = (self.st.nav.visible and not self._panel_off()
                and self.st.audio.shows_playing(self.st.np.status, self.st.np.playing))
        if want and not self._tick_id:
            self._tick_id = GLib.timeout_add(1000, self._tick)
        elif not want:
            self._stop_tick()
        self._spectrum_sync()

    def _spectrum_visible(self) -> bool:
        from . import spectrum as SP

        st = self.st
        return (st.nav.visible and st.nav.screen == "player" and not st.nav.overlay
                and st.nav.page == "spectrum" and not self._panel_off() and SP.available())

    def _spectrum_sync(self) -> None:
        """Run the ~30 fps spectrum timer (and the feed connection) only while the page shows and the panel
        is on.

        0.8.0: the timer parks itself once the bars have settled
        (paused, or no frames arriving) and the levels connection stays OPEN:
        closing it on pause would make the daemon toggle MPD's "levels" output,
        an idle event every MPD client sees. A frame on the socket (io watch)
        or the next sync (play state changed, e.g. resume) starts it again."""
        from gi.repository import GLib
        from . import spectrum as SP

        if self._spectrum_visible():
            self._spectrum_wake()
            return
        if getattr(self, "_spec_id", 0):
            GLib.source_remove(self._spec_id)
            self._spec_id = 0
        self._spectrum_unwatch()
        SP.FEED.set_visible(False)  # disconnect = unsubscribe (page hidden, never on pause)

    def _spectrum_wake(self, *_args) -> bool:
        """(Re)start the 33 ms timer; also the one-shot io-watch / retry callback."""
        from gi.repository import GLib

        self._spectrum_unwatch()
        if not getattr(self, "_spec_id", 0):
            self._spec_id = GLib.timeout_add(33, self._spectrum_tick)
        return False

    def _spectrum_unwatch(self) -> None:
        from gi.repository import GLib

        wid = getattr(self, "_spec_watch", 0)
        if wid:
            GLib.source_remove(wid)
        self._spec_watch = 0

    def _spectrum_park(self) -> None:
        """Timer stopped with the page still showing: wait for data on the open
        socket, or (not connected: the daemon is away) for the reconnect time."""
        from gi.repository import GLib
        from . import spectrum as SP

        self._spectrum_unwatch()
        fd = SP.FEED.fileno()
        if fd is not None:
            cond = GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR
            self._spec_watch = GLib.io_add_watch(fd, GLib.PRIORITY_DEFAULT, cond, self._spectrum_wake)
        else:
            self._spec_watch = GLib.timeout_add(max(100, int(SP.FEED.retry_in() * 1000)), self._spectrum_wake)

    def _spectrum_tick(self) -> bool:
        from . import spectrum as SP

        if not self._spectrum_visible():
            self._spec_id = 0
            self._spectrum_unwatch()
            SP.FEED.set_visible(False)
            return False
        if SP.FEED.tick(True):
            self._spectrum_area()  # only the spectrum, never the whole window
            return True
        if SP.FEED.settled:
            # Paused / silent and the bars are down: stop the timer (~0 wakeups),
            # keep the connection open. Draw the settled state once.
            self._spec_id = 0
            self._spectrum_area()
            self._spectrum_park()
            return False
        return True

    def _spectrum_area(self) -> None:
        """Damage the spectrum panel plus its exact drawn extent (0.8.0: the
        columns / labels outside L.BOX froze when only the box was redrawn)."""
        from .render import spectrum_damage

        try:
            self._area(spectrum_damage(self.st))
        except Exception:
            self._area(L.BOX)

    def _stop_tick(self) -> None:
        from gi.repository import GLib

        if self._tick_id:
            GLib.source_remove(self._tick_id)
            self._tick_id = 0

    def _area(self, r) -> None:  # noqa: ANN001
        x, y, w, h = r
        k = self.scale
        self.da.queue_draw_area(int(x * k) - 1, int(y * k) - 1, int(w * k) + 3, int(h * k) + 3)

    def _list_area(self, r) -> None:  # noqa: ANN001
        """Damage just the scrolling list, rounded out to whole logical pixels (the
        list cache composes that frame from its tiles; see listcache.SLACK)."""
        import math

        x, y, w, h = r
        k = self.scale
        x0, y0 = math.floor(x * k), math.floor(y * k)
        self.da.queue_draw_area(x0, y0, math.ceil((x + w) * k) - x0, math.ceil((y + h) * k) - y0)

    def _on_alloc(self, _w, alloc) -> None:  # noqa: ANN001
        """Follow the real allocation: the design canvas (720 wide) must fill the
        window at output scale 1.6 (450 logical) and 2 (360 logical) alike, even
        when the pre-map guess (metrics.json) was stale."""
        from capstan_ui.uiscale import from_allocation

        keeper = getattr(self, "keeper", None)
        if keeper is not None:
            mw, mh = self._monitor_size()
            keeper.on_alloc(alloc.width, alloc.height, mw, mh)
        k = from_allocation(alloc.width, self.scale, DESIGN_WIDTH)
        if abs(k - self.scale) > 1e-6:
            self.scale = k
            self.st.scale = k
            self.da.queue_draw()

    def _keep_fullscreen(self) -> None:
        """Re-assert full screen after DPMS off/on or any output change (see
        fullscreen_keep). Logs 'geometry:' lines to the journal."""
        from gi.repository import GLib

        from .fullscreen_keep import FullscreenKeeper

        def is_fs() -> bool:
            gw = self.win.get_window()
            return bool(gw is not None and (gw.get_state() & self.Gdk.WindowState.FULLSCREEN))

        def request(_why: str) -> None:
            self.win.fullscreen()
            GLib.timeout_add(400, self._ensure_fullscreen)

        focus = {"seen": False}

        def is_focused() -> bool:
            # Another app (settings) in front: the player is not "activated". A
            # compositor that never sends the focused state counts as focused.
            if not focus["seen"]:
                return True
            gw = self.win.get_window()
            return bool(gw is not None and (gw.get_state() & self.Gdk.WindowState.FOCUSED))

        self.keeper = FullscreenKeeper(
            is_visible=self.is_visible, is_fullscreen=is_fs, request=request,
            schedule=lambda ms, cb: GLib.timeout_add(ms, cb), geometry=self.geometry_line,
            log=lambda m: print(f"capstan-player-ui: {m}", file=sys.stderr, flush=True),
            windowed=bool(_config.get("CAPSTAN_UI_WINDOWED")), is_focused=is_focused)

        def on_state(_w, ev) -> bool:  # noqa: ANN001
            focused_flag = self.Gdk.WindowState.FOCUSED
            if (ev.changed_mask | ev.new_window_state) & focused_flag:
                focus["seen"] = True
            if ev.changed_mask & self.Gdk.WindowState.FULLSCREEN:
                self.keeper.on_window_state(bool(ev.new_window_state & self.Gdk.WindowState.FULLSCREEN))
            if ev.changed_mask & focused_flag:
                self.keeper.on_focus(bool(ev.new_window_state & focused_flag))
            return False

        self.win.connect("window-state-event", on_state)
        try:  # read-only geometry dump: systemctl --user kill -s SIGUSR2 capstan-player-ui
            import signal

            def dump() -> bool:
                print(f"capstan-player-ui: geometry: dump; {self.geometry_line()}", file=sys.stderr, flush=True)
                return True

            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, dump)
        except Exception:
            pass
        try:
            disp = self.Gdk.Display.get_default()
            disp.connect("monitor-added", lambda *_a: self.keeper.on_output_change("monitor-added"))
            disp.connect("monitor-removed", lambda *_a: self.keeper.on_output_change("monitor-removed"))
        except Exception:
            pass

    def _monitor_size(self) -> tuple[int, int]:
        try:
            disp = self.Gdk.Display.get_default()
            gw = self.win.get_window()
            mon = (disp.get_monitor_at_window(gw) if gw is not None else None) or disp.get_primary_monitor() or disp.get_monitor(0)
            g = mon.get_geometry()
            return int(g.width), int(g.height)
        except Exception:
            return 0, 0

    def geometry_line(self) -> str:
        """Read-only geometry snapshot for the journal."""
        try:
            a = self.da.get_allocation()
            gw = self.win.get_window()
            fs = bool(gw is not None and (gw.get_state() & self.Gdk.WindowState.FULLSCREEN))
            mw, mh = self._monitor_size()
            return (f"alloc={a.width}x{a.height} monitor={mw}x{mh} fullscreen={fs} "
                    f"visible={self.is_visible()} ui_scale={self.scale:.4f} "
                    f"gdk_scale={self.win.get_scale_factor()}")
        except Exception as exc:
            return f"geometry unavailable ({exc})"

    def _ensure_fullscreen(self) -> bool:
        """Apps are full screen (the status bar shows on home only). If the
        compositor ignored GTK's request, ask sway directly (async)."""
        try:
            gw = self.win.get_window()
            if gw is None or (gw.get_state() & self.Gdk.WindowState.FULLSCREEN):
                return False
            from capstan_ui import compositor

            compositor.fullscreen(UI_APP_ID)
        except Exception:
            pass
        return False

    # --- list tiles (built at idle, never while a finger is down or a fling runs) ---

    def _list_scrolling(self) -> bool:
        return getattr(self.ctl, "_lib_mode", "") == "" and self.st.nav.screen in LIBRARY_SCREENS

    def _schedule_build(self, delay_ms: int = 0) -> None:
        from gi.repository import GLib

        if self._build_id or not self.st.nav.visible:
            return
        if delay_ms:
            self._build_id = GLib.timeout_add(delay_ms, self._build_step, priority=GLib.PRIORITY_LOW)
        else:
            self._build_id = GLib.idle_add(self._build_step, priority=GLib.PRIORITY_LOW)

    def _build_step(self) -> bool:
        import time

        self._build_id = 0
        if not self.st.nav.visible:
            return False
        quiet = time.monotonic() - self._last_input
        if self._pressed or self.ctl._kin.animating or quiet < 0.15:
            self._schedule_build(120)  # never mid-scroll: try again once input settles
            return False
        try:
            more = self.lists.build_step(self.st, self._pixel_scale())
        except Exception as exc:  # a tile failing must never take the UI down: draw normally
            print(f"capstan-player-ui: list tiles off ({exc})", file=sys.stderr)
            self.lists.disable()
            return False
        if more:
            self._schedule_build()
        return False

    def _prefetch_covers(self, albums) -> None:  # noqa: ANN001
        """Warm the album grid's first covers after a library (re)load, only while the grid is on screen and the
        screen is on (a reload with the screen off or elsewhere costs nothing), at the size the grid draws."""
        st = self.st
        if not (st.nav.visible and st.nav.screen == "library" and st.lib.tab == "albums"):
            return
        p = self._pixel_scale()
        if p <= 0:
            return
        from . import render as R
        from . import render_library as RL

        R.prefetch_art((a.get("art") or "" for a in albums), max(1, int(round(RL.COVER * p))),
                       active=lambda: bool(st.nav.visible and st.nav.screen == "library"))

    def _pixel_scale(self) -> float:
        try:
            return self.scale * float(self.da.get_scale_factor())
        except Exception:
            return self.scale

    def _tick(self) -> bool:
        st = self.st
        if getattr(st.stream, "active", False):
            pos = float(getattr(st.stream, "elapsed_s", 0.0) or 0.0)
            if getattr(st.stream, "state", "") == "playing":
                read_at = getattr(self, "_stream_read_at", None)
                if read_at is not None:
                    pos += max(0.0, time.monotonic() - read_at)
            dur = float(st.np.duration_s or 0.0)
            st.np.position_s = min(pos, dur) if dur > 0 else pos
        else:
            st.np.position_s = self.client.live_position(self.st.audio)
        if st.nav.screen in LIBRARY_SCREENS:
            from .render_library import MINI

            self._area(MINI)
        if st.nav.screen == "player" and not st.nav.overlay:
            self._area(seek_rect())
            if st.nav.page == "tracks":
                self._area(L.BOX)
        return True

    def _reveal_due(self, first: bool = False) -> bool:
        """The cover's scan-line reveal plays only when the picture changes
        (covermatch.cover_key, the same identity cover match uses): the next
        track of the same album, or any track with the same picture, shows the
        cover at once with no reveal and no cover repaint. All themes, cover
        match on or off. The first track after start is shown as before (no
        reveal at start-up); a real cover change after that reveals."""
        from . import covermatch

        key = covermatch.cover_key(covermatch.analysis_source(self.st.art_path)) if self.st.art_path else ""
        prev = getattr(self, "_reveal_key", None)
        self._reveal_key = key
        if first or not key:   # no picture (placeholder): nothing to reveal
            return False
        return key != prev

    def _start_fade(self) -> None:
        from gi.repository import GLib

        if not fade_enabled():
            self.st.fade = 1.0
            return
        if self._fade_id:
            GLib.source_remove(self._fade_id)
        steps = list(FADE_STEPS)
        self.st.fade = 0.0

        def step() -> bool:
            self.st.fade = steps.pop(0)
            if self.st.nav.page == "cover" and self.st.nav.screen == "player":
                self._area(L.BOX)
            if not steps:
                self._fade_id = 0
                return False
            return True

        self._fade_id = GLib.timeout_add(FADE_MS, step)

    # --- match background to cover (modern) -------------------------------------------

    def _cover_update(self, animate: bool = True) -> None:
        """Follow the option and the playing cover. Keyed on the cover, not the
        track (covermatch.CoverFollower): the next track of the same album (or
        any track with the same picture) changes nothing, so there is no fade,
        no recompute and no background repaint. A different cover is looked up
        in the cache synchronously; only an uncached one goes to the worker
        thread, and the current colour stays until it lands (no interim fade
        to the theme)."""
        import time

        from capstan_ui import playerprefs
        from capstan_ui.covercolor import resolve_tone

        from . import covermatch

        st = self.st
        on = playerprefs.cover_match_active()
        src = covermatch.analysis_source(st.art_path) if (on and st.has_track) else ""
        st.cover_match = on
        act = self._cover.decide(on, src, st.has_track, resolve_tone(), time.monotonic())
        kind = act[0]
        if kind == "same":
            return
        if kind == "off":
            st.cover_fade.set(None, time.monotonic(), animate=False)
            return
        if kind == "theme":
            self._cover_apply(None, animate)
            return
        if kind == "hold":
            if not self._cover_gap_id:
                from gi.repository import GLib

                def again() -> bool:
                    self._cover_gap_id = 0
                    self._cover_update(animate=self.st.nav.visible)
                    return False

                self._cover_gap_id = GLib.timeout_add(int(act[1] * 1000) + 20, again)
            return
        if self._cover_worker is None:
            from gi.repository import GLib

            from capstan_ui.covercolor import Worker

            self._cover_worker = Worker(lambda p, c: GLib.idle_add(self._on_cover_color, p, c))
        hit, color = self._cover_worker.lookup(src)
        if hit:
            self._cover_apply(color, animate)
        else:
            self._cover_worker.request(src)  # the current colour stays until it lands

    def _on_cover_color(self, path: str, color) -> bool:  # noqa: ANN001
        if self._cover.accepts(path):
            self._cover_apply(color, self.st.nav.visible)
        return False

    def _cover_apply(self, color, animate: bool) -> None:  # noqa: ANN001
        import time

        from gi.repository import GLib

        if not self.st.cover_fade.set(color, time.monotonic(), animate=animate):
            return
        if not animate or not self.st.nav.visible:
            if self.st.nav.visible:
                self.da.queue_draw()
            else:
                GLib.idle_add(self._cache_frame_idle)
            return
        if self._cover_anim_id:
            return

        def step() -> bool:
            # Full-window redraws at ~30 fps for the 300 ms cross-fade (about 10 frames).
            self.da.queue_draw()
            if self.st.cover_fade.running(time.monotonic()):
                return True
            self._cover_anim_id = 0
            self.da.queue_draw()
            GLib.idle_add(self._cache_frame_idle)
            return False

        self._cover_anim_id = GLib.timeout_add(33, step)
        self.da.queue_draw()

    def show_toast(self, msg: str) -> None:
        from gi.repository import GLib

        self.st.toast = msg
        if self._toast_id:
            GLib.source_remove(self._toast_id)

        def clear() -> bool:
            self.st.toast = ""
            self._toast_id = 0
            self.da.queue_draw()
            return False

        self._toast_id = GLib.timeout_add(TOAST_MS, clear)

    # --- input ----------------------------------------------------------------------

    def _xy(self, e) -> tuple[float, float]:  # noqa: ANN001
        return e.x / self.scale, e.y / self.scale

    def _press(self, e) -> bool:  # noqa: ANN001
        if getattr(e, "button", 1) != 1:
            return False
        import time

        self._last_input = time.monotonic()
        self._touch_down(*self._xy(e))
        return True

    def _touch_down(self, x: float, y: float) -> None:
        mp = getattr(self, "_minpress", None)
        if mp is not None:
            mp.down()   # runs a release still waiting for its 90 ms first
        self._pressed = True
        self.ctl.press(x, y)
        from capstan_ui import trace

        if trace.enabled():
            trace.log("touch-begin", x=round(x), y=round(y), hit=self._trace_hit(x, y),
                      pressed=self.st.lib.pressed or "-", **self._trace_ctx())
        self._damage_pressed()
        self._arm_frame_tick()
        self._arm_long_press()

    def _arm_long_press(self) -> None:
        """Track rows: LONG_PRESS_MS after touch-down open the "+" menu."""
        if not self.ctl.long_press_target():
            return
        from gi.repository import GLib
        from capstan_ui.presstime import LONG_PRESS_MS

        self._press_serial = getattr(self, "_press_serial", 0) + 1
        serial = self._press_serial

        def fire() -> bool:
            if serial == self._press_serial and self._pressed:
                before = self._pressed_rect()
                fired = self.ctl.long_press()
                from capstan_ui import trace

                trace.log("long-press", fired=int(bool(fired)), **self._trace_ctx())
                if fired:
                    self._damage_pressed(before)
                    self._draw_dirty = True
                    self.da.queue_draw()
            return False

        GLib.timeout_add(LONG_PRESS_MS, fire)

    def _pressed_rect(self):
        """Hit rect of the row showing the pressed wash, or None."""
        rid = self.st.lib.pressed
        if not rid:
            return None
        for hid, r in self.st.lib.hits:
            if hid == rid:
                return r
        return self.st.lib.pressed_rect

    def _damage_pressed(self, rect=None) -> None:
        """Repaint only the touched row (the wash is painted over the cached list)."""
        r = rect or self._pressed_rect()
        if r is not None:
            self._list_area(r)

    def _motion(self, e) -> bool:  # noqa: ANN001
        before = self._pressed_rect() if self.st.lib.pressed else None
        if before is not None:
            moved = self.ctl.move(*self._xy(e))
            if not self.st.lib.pressed:
                self._damage_pressed(before)  # the wash ends: it was a scroll or left the row
        else:
            moved = self._pressed and self.ctl.move(*self._xy(e))
        if self._pressed and moved:
            if self._list_scrolling() and self.ctl._kin.dragging:
                self._scroll_dirty = True
            else:
                self._draw_dirty = True
            self._arm_frame_tick()
        return True

    def _release(self, e) -> bool:  # noqa: ANN001
        if not self._pressed:
            return False
        self._pressed = False
        self._press_serial = getattr(self, "_press_serial", 0) + 1   # no long-press after lift
        x, y = self._xy(e)
        mp = getattr(self, "_minpress", None)
        if mp is not None:
            # 90 ms minimum press: a shown press keeps its look, then acts
            visible = self._pressed_rect() is not None
            held = mp.up(lambda: self._release_at(x, y), visible=visible)
        else:
            visible, held = self._pressed_rect() is not None, 0
            self._release_at(x, y)
        from capstan_ui import trace

        trace.log("touch-end", x=round(x), y=round(y), visible=int(visible), held_ms=held,
                  **self._trace_ctx())
        return True

    def _release_at(self, x: float, y: float) -> bool:
        before = self._pressed_rect() if self.st.lib.pressed else None
        from capstan_ui import trace

        hit = self.st.lib.pressed or "-"
        result = self.ctl.release(x, y)
        if trace.enabled():
            trace.log("touch-fired", result=result or "-", hit=hit, **self._trace_ctx())
        if before is not None and not self.st.lib.pressed:
            self._damage_pressed(before)
        if result in ("refresh", "refresh-busy", "refresh-none"):
            result = "fling"   # pull-to-refresh: the list springs back like any overscroll
        if result in ("fling", "scroll"):
            self.st.lib.pressed = ""
        self._arm_frame_tick()
        if result in ("fling", "scroll") and self._list_scrolling() and self.lists.viewport(self.st):
            self._scroll_dirty = True  # only the list moved: _on_frame damages just its rect
            self._update_tick()
            return True
        self._draw_dirty = True
        self._after(result)
        return True

    def _arm_frame_tick(self) -> None:
        """Draw at the display rate, coalescing pointer motion and fling frames."""
        if self._frame_tick:
            return
        try:
            self._frame_tick = self.da.add_tick_callback(self._on_frame)
        except Exception:
            from gi.repository import GLib
            self._frame_tick = GLib.timeout_add(16, self._on_frame_timeout)

    def _disarm_frame_tick(self) -> None:
        if not self._frame_tick:
            return
        try:
            self.da.remove_tick_callback(self._frame_tick)
        except Exception:
            try:
                from gi.repository import GLib
                GLib.source_remove(self._frame_tick)
            except Exception:
                pass
        self._frame_tick = 0

    def _on_frame(self, _widget=None, frame_clock=None) -> bool:
        t = None
        if frame_clock is not None:
            try:
                t = frame_clock.get_frame_time() / 1_000_000.0
            except Exception:
                t = None
        moved = self.ctl.advance(t)
        done = self.ctl.pop_sheet_done()
        if done:
            self._draw_dirty = True
            self._after(done)
        if moved or self._draw_dirty or self._scroll_dirty:
            import time

            self._last_input = time.monotonic()
            vp = None
            if not self._draw_dirty and self._list_scrolling():
                vp = self.lists.viewport(self.st)
            self._draw_dirty = self._scroll_dirty = False
            if self.st.nav.visible:
                if vp is not None:
                    self._list_area(vp)  # header, rail, mini player and dock stay as they are
                else:
                    self.da.queue_draw()
        if (not self._pressed and not self.ctl._kin.animating and not self._draw_dirty
                and not self.ctl.sheet.active and not self.ctl.ptr_active):
            self._disarm_frame_tick()
            return False
        return True

    def _on_frame_timeout(self) -> bool:
        keep = self._on_frame()
        if not keep:
            self._frame_tick = 0
        return keep

    def _touch(self, w, e) -> bool:  # noqa: ANN001
        Gdk = self.Gdk
        t = e.get_event_type()
        if t == Gdk.EventType.TOUCH_BEGIN:
            import time

            self._last_input = time.monotonic()
            self._touch_down(*self._xy(e))
        elif t == Gdk.EventType.TOUCH_UPDATE:
            self._motion(e)
        elif t == Gdk.EventType.TOUCH_END:
            self._release(e)
        elif t == Gdk.EventType.TOUCH_CANCEL:
            self._pressed = False
            self._press_serial = getattr(self, "_press_serial", 0) + 1
            before = self._pressed_rect()
            from capstan_ui import trace

            trace.log("touch-cancel", pressed=self.st.lib.pressed or "-", **self._trace_ctx())
            self.ctl.cancel()
            self._damage_pressed(before)
            self._arm_frame_tick()
        return True

    def _key(self, w, e) -> bool:  # noqa: ANN001
        name = self.Gdk.keyval_name(e.keyval) or ""
        if len(name) != 1:
            ch = chr(self.Gdk.keyval_to_unicode(e.keyval) or 0)
            typing = self.st.nav.overlay == "new-playlist" or self.st.nav.screen == "search"
            if ch.isprintable() and ch and typing and name not in ("BackSpace", "Return", "space"):
                name = ch
        result = self.ctl.key(name)
        self._after(result)
        return bool(result)

    def _after(self, result: str) -> None:
        if result:
            self._trace_src = f"after:{result}"
        if result in ("home", ""):
            return  # nothing changed, or the window is already hidden
        if result in ("playpause", "next", "prev", "seek", "play-queue"):
            self.client.snapshot()
            self._sync(full=True)
        self._update_tick()
        if self.st.nav.visible:
            self.da.queue_draw()

    def _paint_press(self, cr) -> None:  # noqa: ANN001
        if self.st.lib.pressed:
            from .render_library import paint_press

            paint_press(cr, self.st)

    def _first_frame(self):  # noqa: ANN202
        ff = getattr(self, "_ffp", None)
        if ff is None:
            from capstan_ui.startgate import FirstFramePresented

            def mark() -> None:
                _boot("presented")
                try:
                    from capstan_ui.homeprefs import mark_player_shown

                    mark_player_shown()
                except Exception:
                    pass
                _ready("presented")
                self._after_first_frame()

            ff = self._ffp = FirstFramePresented(mark, self._fullscreen_now)
        return ff

    def _fullscreen_now(self) -> bool:
        if _config.get("CAPSTAN_UI_WINDOWED"):
            return True
        gw = self.win.get_window()
        return gw is not None and bool(gw.get_state() & self.Gdk.WindowState.FULLSCREEN)

    def _mark_shown_once(self) -> None:
        """Boot to player: tell the shell and widgets that the player is on
        screen, so they may map the status bar / home tiles under it. Only
        after the first visible frame was committed (frame clock after-paint)
        AND presented (the next frame-clock tick, which on Wayland waits for
        the compositor's frame callback for that commit), and the window is
        full screen. Once per process; never raises."""
        ff = self._first_frame()
        if ff.state != "idle":
            return
        ff.draw(bool(self.st.nav.visible))
        if ff.state != "armed":
            return
        try:
            clock = self.da.get_frame_clock()
            if clock is None:
                raise RuntimeError("no frame clock")
            hid = {}

            def after_paint(fc) -> None:  # noqa: ANN001
                ff.after_paint()
                try:
                    fc.disconnect(hid["id"])
                except Exception:
                    pass

            hid["id"] = clock.connect("after-paint", after_paint)
            self.da.add_tick_callback(lambda _w, fc: ff.tick(fc.get_frame_time() / 1000.0))
        except Exception:
            # No frame clock (unusual): mark after two frame intervals.
            ff.after_paint()
            try:
                from gi.repository import GLib

                import time as _time
                GLib.timeout_add(34, lambda: ff.tick(_time.monotonic() * 1000.0))
            except Exception:
                ff.tick(0.0)
                ff.tick(1e12)

    def _on_draw(self, widget, cr) -> bool:  # noqa: ANN001
        from capstan_ui import trace

        if not trace.enabled():
            return self._on_draw_frame(widget, cr)
        import time

        t0 = time.monotonic()
        try:
            x0, y0, x1, y1 = cr.clip_extents()
            area = (round(x0), round(y0), round(x1 - x0), round(y1 - y0))
        except Exception:
            area = "?"
        self._draw_path = "full"
        out = self._on_draw_frame(widget, cr)
        trace.log("draw", ms=(time.monotonic() - t0) * 1000.0, area=area, path=self._draw_path,
                  icon="pause" if self._shows_playing() else "play",
                  pressed=self.st.lib.pressed or "-", **self._trace_ctx())
        return out

    def _clip_is_full(self, cr) -> bool:  # noqa: ANN001
        """The damaged area is the whole window (design units, after the scale)."""
        try:
            x0, y0, x1, y1 = cr.clip_extents()
        except Exception:
            return False
        return x0 <= 0.5 and y0 <= 0.5 and x1 >= L.W - 0.5 and y1 >= L.H - 0.5

    def _on_draw_frame(self, widget, cr) -> bool:  # noqa: ANN001
        if not getattr(self, "_drew_once", False):
            self._drew_once = True
            _boot("first-draw")
        self._mark_shown_once()
        if self.scale != 1.0:
            cr.scale(self.scale, self.scale)
        if self._caret_only_paint(cr):
            return False
        if getattr(self.ctl, "home_sheet_active", False):
            self._update_home_opaque()
        if self.ctl.paint_sheet(cr):  # a swipe in progress: translate cached surfaces only
            self._draw_path = "sheet"
            return False
        # The frame pre-rendered while hidden is a snapshot (its key has no
        # elapsed time, spectrum levels or press state). Only the first full
        # paint after show() may use it; every later paint, and any partial
        # one (the 1 s time tick, the spectrum box), draws live. Before this a
        # still-valid key let each partial repaint blit the snapshot: the time
        # and the spectrum stayed where they were when the frame was cached.
        first = getattr(self, "_frame_first", False)
        self._frame_first = False
        if first and self._clip_is_full(cr):
            try:
                from .render import paint_player_frame

                if paint_player_frame(cr, self.st, self.frames):
                    self._draw_path = "frame-cache"
                    self._paint_press(cr)
                    self.da.queue_draw()   # the live frame follows at once
                    return False
            except Exception:
                pass
        try:
            done = self.lists.draw(cr, self.st)
        except Exception as exc:  # never lose a frame to the cache
            print(f"capstan-player-ui: list tiles off ({exc})", file=sys.stderr)
            self.lists.disable()
            done = False
        if not done:
            draw_screen(cr, self.st)
        else:
            self._draw_path = "list-cache"
        if done and self.st.nav.overlay:   # cached library page under the "+" sheet (long-press)
            from .render import OVERLAY_DRAW

            if self.st.nav.overlay in OVERLAY_DRAW:
                OVERLAY_DRAW[self.st.nav.overlay](cr, self.st)
        self._paint_press(cr)
        if self.lists.needs_build(self.st, self._pixel_scale()):
            self._schedule_build(150)
        self._caret_arm()
        return False

    # --- search caret blink (capstan_player_ui.caret): caret-rect repaints only -----------

    def _caret_wanted(self) -> bool:
        st = self.st
        return bool(st.nav.visible and st.nav.screen == "search" and st.search.focused
                    and not st.nav.overlay and st.search.caret_rect)

    def _caret_arm(self) -> None:
        """After a full paint of the focused search field: schedule the next
        blink toggle (one timer; re-aimed at each toggle, so a keypress that
        restarted the cycle is honoured from the next tick)."""
        if getattr(self, "_caret_id", 0) or not self._caret_wanted():
            return
        from gi.repository import GLib

        from . import caret

        self._caret_id = GLib.timeout_add(caret.next_toggle_ms(self.st.search), self._caret_tick)

    def _caret_tick(self) -> bool:
        self._caret_id = 0
        if not self._caret_wanted():
            return False
        self._caret_dirty = True
        import math

        x, y, w, h = self.st.search.caret_rect   # exactly the caret's pixels, no margin
        k = self.scale
        x0, y0 = int(math.floor(x * k)), int(math.floor(y * k))
        self.da.queue_draw_area(x0, y0, int(math.ceil((x + w) * k)) - x0, int(math.ceil((y + h) * k)) - y0)
        self._caret_arm()
        return False

    def _caret_only_paint(self, cr) -> bool:  # noqa: ANN001
        """A blink toggle damaged only the caret: repaint that rectangle (page
        background + caret), not the screen. Anything else in the same frame
        widens the clip and takes the normal path."""
        if not getattr(self, "_caret_dirty", False):
            return False
        self._caret_dirty = False
        r = self.st.search.caret_rect
        if not r or not self._caret_wanted():
            return False
        try:
            x0, y0, x1, y1 = cr.clip_extents()
        except Exception:
            return False
        x, y, w, h = r
        if x0 < x - 1 or y0 < y - 1 or x1 > x + w + 1 or y1 > y + h + 1:
            return False
        from .render_search import paint_caret

        if not paint_caret(cr, self.st):
            return False
        self._draw_path = "caret"
        return True


READY_FALLBACK_MS = 4000


def _ready(why: str) -> None:
    """systemd READY=1 once per process ($NOTIFY_SOCKET; a no-op without it)."""
    try:
        from capstan_player_ui import sdnotify

        sdnotify.ready(f"player-ui {why}")
    except Exception:
        pass


def _boot(phase: str) -> None:
    """CAPSTAN_TRACE=1: one `startup` line per startup phase (perf/startup).
    "presented" also says how many modules were loaded and whether the heavy
    ones (PIL, sqlite3) were needed for the first frame."""
    from capstan_ui import trace

    if trace.enabled():
        if phase in ("presented", "idle-done"):
            mods = sys.modules
            trace.log("startup", phase=phase, modules=len(mods), pil=int("PIL" in mods),
                      sqlite=int("sqlite3" in mods), render_library=int("capstan_player_ui.render_library" in mods))
        else:
            trace.log("startup", phase=phase)


def main(argv: list[str] | None = None) -> int:
    _boot("main")
    argv = list(sys.argv[1:] if argv is None else argv)
    _hidden, requested, _hide = parse_startup(argv)
    view = requested or "player"
    if view not in KNOWN_VIEWS:
        print(f"capstan-player-ui: unknown view {view!r} (use player)", file=sys.stderr)
        return 2
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gio, Gtk

    _boot("gtk-imported")
    app = Gtk.Application(application_id=UI_APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    state: dict[str, PlayerWindow] = {}
    pending_views: list[str] = []

    def on_startup(application) -> None:  # noqa: ANN001
        # hold() is refcounted; a --hidden primary must stay alive even
        # before the window exists, and nothing else should release this.
        application.hold()
        _boot("app-startup")
        def stash(view_name: str) -> None:
            win = state.get("win")
            if win is not None:
                win._on_client(f"view:{view_name}")
            else:
                pending_views.append(view_name)

        try:
            from .client import subscribe_view_requested

            state["view_listen"] = subscribe_view_requested(stash)
        except Exception as exc:
            print(f"capstan-player-ui: early ViewRequested listen failed ({exc})", file=sys.stderr)

    def on_command_line(application, cmdline) -> int:  # noqa: ANN001
        args = [a for a in cmdline.get_arguments()[1:]]
        hidden, requested, hide = parse_startup(args)
        v = requested or "player"
        boot = False
        if "win" not in state:
            # First command line of this process: home.boot_to_player may turn
            # a --hidden session start into the same show as tapping open player.
            boot = boot_to_player_start(hidden=hidden, view=requested, hide=hide)
            _boot("cmdline")
            presenting = bool(boot or should_present(hidden=hidden, view=requested,
                                                     already_visible=False, hide=hide)) \
                and route_view(v) is not None
            if not presenting:
                # Signal READY=1 before hidden window construction so Home, Shell,
                # Settings, and library-sync never wait behind a hidden preload.
                _ready("hidden")
            state["win"] = PlayerWindow(application)
            _boot("window-built")
            state["win"].start(presenting=presenting)
            _boot("client-started")
            application.hold()  # stay alive while hidden
            for name in pending_views:
                state["win"]._on_client(f"view:{name}")
            pending_views.clear()
            if presenting:
                # Shown below and drawn live; the hidden landing frame and the
                # font warm-up wait for the first frame (_after_first_frame).
                # READY=1 follows the first presented frame; should that never
                # come (no frame callbacks), a Type=notify unit is not left
                # waiting: READY=1 anyway after READY_FALLBACK_MS.
                from gi.repository import GLib

                GLib.timeout_add(READY_FALLBACK_MS, lambda: _ready("fallback") and False)
            else:
                try:
                    from gi.repository import GLib

                    GLib.idle_add(lambda: state["win"].warm_hidden() or False, priority=GLib.PRIORITY_LOW)
                except Exception:
                    state["win"].warm_hidden()
            _boot("warmed")
        already = state["win"].is_visible()
        if hide:
            # A theme without home (modern) never hides its base surface, or the
            # widgets home page would show (same rule as the W / back button).
            state["win"].close_or_stay()
        if boot or should_present(hidden=hidden, view=requested, already_visible=already, hide=hide):
            if route_view(v):
                state["win"].show(v)
                _boot("shown")
            else:
                print(f"capstan-player-ui: view {v!r} is not built yet", file=sys.stderr)
        return 0

    app.connect("startup", on_startup)
    app.connect("command-line", on_command_line)
    return app.run([sys.argv[0]] + argv)


if __name__ == "__main__":
    sys.exit(main())
