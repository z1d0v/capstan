"""Touch gestures and the controller that turns them into player actions.

Pure Python: the GTK app feeds press/move/release in design px, and the
controller calls an `api` object (see client.PlayerClient) that talks to
capstan-player over MPRIS and org.capstan.Player. No raw MPD here.
"""
from __future__ import annotations

from typing import Any, Callable

from capstan_ui.scroll import PointerScroll

from capstan_library.formats import is_playable

from . import layout as L
from .libctl import LibraryControls
from .sheetctl import SheetControls
from .model import UIState
from .dock import tab_for_screen
from .pages import (
    OVERLAY_NEW_PLAYLIST,
    OVERLAY_NONE,
    OVERLAY_PLAYLISTS,
    OVERLAY_PLUS,
    LIBRARY_SCREENS,
    SCREEN_ALBUM,
    SCREEN_LIBRARY,
    SCREEN_PLAYER,
    SCREEN_QUEUE,
    SCREEN_SOUND,
    SOUND_SCREENS,
)

TAP_SLOP = 16  # design px
SWIPE_MIN = 90  # design px
TAP = "tap"
SWIPES = ("left", "right", "up", "down")


def classify(x0: float, y0: float, x1: float, y1: float) -> str:
    dx, dy = x1 - x0, y1 - y0
    if dx * dx + dy * dy <= TAP_SLOP * TAP_SLOP:
        return TAP
    if abs(dx) >= abs(dy):
        return ("left" if dx < 0 else "right") if abs(dx) >= SWIPE_MIN else "drag"
    return ("up" if dy < 0 else "down") if abs(dy) >= SWIPE_MIN else "drag"


def in_box(x: float, y: float) -> bool:
    return L.rect_contains(L.BOX, x, y)


class Controller(SheetControls, LibraryControls):
    """Owns the UIState navigation; calls `api` for anything that changes playback."""

    def __init__(self, st: UIState, api: Any, on_close: Callable[[], None] | None = None,
                 toast: Callable[[str], None] | None = None) -> None:
        self.st = st
        self.api = api
        self.on_close = on_close or (lambda: None)
        self.toast = toast or (lambda msg: setattr(st, "toast", msg))
        self._drag_from: tuple[float, float] | None = None
        self._scroll0 = 0.0
        self._kin = PointerScroll()
        self._scroll_apply = None
        self._sheet_init()

    # --- gesture entry points ------------------------------------------------

    def _lib_screen(self) -> bool:
        return self.st.nav.screen in LIBRARY_SCREENS or self.st.nav.screen in SOUND_SCREENS

    def press(self, x: float, y: float) -> None:
        self._long_fired = False
        if self._sheet_on and self._sheet_kind == "shade":
            self._sheet_on = False  # lost release: close the feed
            self._feed_shade("end", x, y, force=True)
        if self._sheet_press(x, y):
            return  # grabbed a settling sheet
        self._press_base(x, y)
        self._begin_press(x, y)
        self._sheet_candidate(x, y)

    # --- pressed state (shared by every screen) -----------------------------------

    def _press_target(self, x: float, y: float) -> tuple[str, tuple | None]:
        """The tappable element under (x, y): (id, rect) or ("", None). One resolver
        for list rows, buttons, transport, dock and sheets on every screen."""
        from .render_library import pressable

        st = self.st
        if getattr(st, "help_topic", "") or self._lib_mode in ("rail",) or self._lib_mode.startswith("band:"):
            return "", None
        if st.nav.overlay and self._lib_screen():
            return "", None   # the "+" sheet over a library page: no row wash behind it
        for rid, r in st.lib.hits if self._lib_screen() else ():
            if L.rect_contains(r, x, y):
                return (rid, r) if pressable(rid) else ("", None)
        if self._lib_screen():
            if L.dock_visible(st):
                for name, r in L.dock_tab_rects():
                    if L.rect_contains(r, x, y):
                        return f"dock:{name}", r
            return "", None
        for rid, r in L.hit_regions(st):
            if L.rect_contains(r, x, y):
                return (rid, r) if pressable(rid) else ("", None)
        return "", None

    def _begin_press(self, x: float, y: float) -> None:
        lib = self.st.lib
        rid, r = ("", None)
        if not getattr(self, "_press_was_fling", False) and not getattr(self, "_edge_drag", False):
            rid, r = self._press_target(x, y)
        self._set_pressed(rid)
        if rid and not any(h == rid for h, _ in lib.hits):
            lib.pressed_rect = r
        self._press_origin = (x, y)

    def _check_press(self, x: float, y: float) -> None:
        """Cancel the wash when the touch becomes a scroll/swipe (past the tap slop)
        or slides off the element."""
        lib = self.st.lib
        if not lib.pressed or lib.press_file:
            return
        x0, y0 = getattr(self, "_press_origin", (x, y))
        if (x - x0) ** 2 + (y - y0) ** 2 > TAP_SLOP ** 2 or self._press_target(x, y)[0] != lib.pressed:
            self._set_pressed("")

    def _press_base(self, x: float, y: float) -> None:
        from capstan_ui.edges import in_system_edge_band

        self._drag_from = (x, y)
        self._edge_drag = in_system_edge_band(y, L.H)
        self._dock_press = L.dock_visible(self.st) and L.in_dock(x, y)
        st = self.st
        # A touch during a list spring-back / bounce catches it where it is
        # (lib_press -> PointerScroll.press); anything else stops the motion.
        catching = (self._kin.overscroll and self._kin.anim is not None
                    and self._lib_screen() and not st.nav.overlay)
        self._press_was_fling = self._kin.flinging or catching  # a touch that only stops a fling is no row press
        if not catching:
            self._kin.stop()
            self._kin_o.clear()
            if st.lib.ptr_phase and self._lib_screen():
                self._ptr_apply(st.lib.ptr_tab)   # keep the refresh gap open under the finger
                for k in [k for k in st.lib.overscroll if k != st.lib.ptr_tab]:
                    del st.lib.overscroll[k]
            else:
                st.lib.overscroll.clear()
        self._mini_press = False
        if self._lib_screen() and st.nav.overlay:
            return   # taps go to the sheet (see _release_base)
        if self._lib_screen():
            self._mini_press = self._on_mini(x, y)
            self.lib_press(x, y)
            return
        if st.nav.screen == SCREEN_QUEUE:
            self._scroll0 = st.queue_scroll
            self._bind_queue_scroll()
            self._kin.press(y, self._scroll0)
        else:
            if (not st.nav.overlay and st.has_track and getattr(st.np, "duration_s", 0)
                    and not getattr(st.stream, "active", False)
                    and (L.hit(st, x, y) or "") == "seek"):
                st.seek_dragging = True
                st.seek_frac = max(0.0, min(1.0, (x - L.LEFT) / L.INNER_W))
                return
            self._scroll0 = st.page_scroll.get(st.nav.page, 0.0)
            if (not st.nav.overlay and st.nav.page != "cover"
                    and in_box(x, y) and self._page_scrollable()):
                self._bind_page_scroll()
                self._kin.press(y, self._scroll0)

    def move(self, x: float, y: float) -> bool:
        """Live 1:1 vertical scrolling of lists and sheet drags. Returns whether to redraw."""
        if self._drag_from is None:
            return False
        self._check_press(x, y)
        r = self._sheet_move(x, y)
        if r is not None:
            return r
        return self._move_base(x, y)

    def _move_base(self, x: float, y: float) -> bool:
        if self._drag_from is None:
            return False
        if getattr(self, "_edge_drag", False):
            return False
        st = self.st
        if getattr(st, "seek_dragging", False):
            st.seek_frac = max(0.0, min(1.0, (x - L.LEFT) / L.INNER_W))
            return True
        x0, y0 = self._drag_from
        dy = y - y0
        if self._lib_screen():
            if st.nav.overlay:
                return False  # nothing scrolls behind the "+" sheet
            if getattr(self, "_mini_press", False):
                return False  # a drag on the mini bar never scrolls the list behind it
            return self.lib_move(x, y, x0, y0)
        if abs(x - x0) > abs(dy):
            return False
        if self._kin.dragging:
            self._apply_scroll(self._kin.move(y))
            return True
        if st.nav.screen == SCREEN_QUEUE:
            st.queue_scroll = self._clamp_queue(self._scroll0 + dy)
            return True
        if not st.nav.overlay and st.nav.page != "cover" and in_box(x0, y0) and self._page_scrollable():
            st.page_scroll[st.nav.page] = max(0.0, self._scroll0 - dy)
            return True
        return False

    def release(self, x: float, y: float) -> str:
        if self._drag_from is None:
            return ""
        if getattr(self, "_long_fired", False):   # the long-press already opened "+"
            self._long_fired = False
            self._drag_from = None
            self._lib_mode = ""
            return "plus"
        if self._sheet_on and (self._sheet_kind == "shade" or self.sheet.dragging):
            self.st.lib.pressed = ""
            return self._sheet_release(x, y)
        self._cand = ""
        result = self._release_base(x, y)
        if not self.st.lib.press_file:  # a committed track tap keeps its wash for the hand-off
            self._set_pressed("")
        return result

    # --- long-press on a track row: the "+" menu (decided 2026-11-22) ----------

    LONG_PRESS_ROWS = ("track:", "pl-track:")

    def long_press_target(self) -> str:
        """The track row a long-press would act on: still pressed (not cancelled
        by a scroll or by sliding off), on a library page, no sheet open."""
        st = self.st
        rid = st.lib.pressed or ""
        if (self._drag_from is None or st.nav.overlay or not self._lib_screen()
                or not rid.startswith(self.LONG_PRESS_ROWS) or getattr(self, "_long_fired", False)):
            return ""
        return rid if self._long_press_track(rid) is not None else ""

    def _long_press_track(self, rid: str) -> dict | None:
        st = self.st
        kind, _, idx = rid.partition(":")
        try:
            k = int(idx)
        except ValueError:
            return None
        if kind == "track":
            tracks = (st.lib.album or {}).get("tracks_list") or []
        else:
            tracks = (st.lib.playlist or {}).get("tracks") or []
        return tracks[k] if 0 <= k < len(tracks) else None

    def long_press(self) -> str:
        """LONG_PRESS_MS after touch-down on a track row: open the "+" menu (play
        next, add to queue, add to playlist) for that track, on the long-press
        itself, not on release. The release that follows does nothing."""
        rid = self.long_press_target()
        if not rid:
            return ""
        t = self._long_press_track(rid) or {}
        st = self.st
        st.plus_target = dict(t)
        st.nav.overlay = OVERLAY_PLUS
        self._set_pressed("")
        self._kin.stop()
        self._lib_mode = ""
        self._long_fired = True
        return "plus"

    def cancel(self) -> None:
        """The touch was cancelled by the compositor."""
        if self._sheet_on and self._sheet_kind == "shade":
            self._sheet_on = False
            self._feed_shade("end", *(self._drag_from or (0.0, 0.0)), force=True)
        else:
            self._sheet_cancel()
        self._drag_from = None
        self._cand = ""
        self.st.seek_dragging = False
        self.st.seek_frac = None
        self._set_pressed("")

    def _release_base(self, x: float, y: float) -> str:
        x0, y0 = self._drag_from
        self._drag_from = None
        if getattr(self.st, "seek_dragging", False):
            self.st.seek_dragging = False
            frac = max(0.0, min(1.0, (x - L.LEFT) / L.INNER_W))
            self.st.seek_frac = None
            if self.st.has_track and self.st.np.duration_s:
                pos = frac * self.st.np.duration_s
                if getattr(self.st.stream, "active", False):
                    hook = getattr(self, "on_stream_seek", None)
                    if callable(hook):
                        hook(pos)
                else:
                    self.api.set_position(pos)
            return "seek"
        kind = classify(x0, y0, x, y)
        if getattr(self, "_edge_drag", False) and kind in SWIPES:
            self._edge_drag = False
            self._dock_press = False
            return ""
        self._edge_drag = False
        if getattr(self, "_dock_press", False):
            self._dock_press = False
            if kind == TAP:
                return self.dock_tap(x0, y0)
            return ""  # a swipe that starts on the dock is not a page/queue swipe
        mini, self._mini_press = getattr(self, "_mini_press", False), False
        if self._lib_screen() and self.st.nav.overlay:   # "+" sheet from a long-press
            if kind == TAP:
                return self._tap_overlay(L.hit(self.st, x, y) or "")
            if kind == "down":
                self.st.nav.back(has_track=self.st.has_track)
                return "overlay"
            return ""
        if self._lib_screen():
            if mini and kind == "up":
                self._kin.stop()
                self._lib_mode = ""
                return self.open_full_player()
            return self.lib_release(kind, x, y, x0, y0)
        if kind == TAP:
            self._kin.stop()
            return self.tap(x, y)
        if kind in ("left", "right"):
            self._kin.stop()
            return self.swipe(kind, x0, y0)
        if self._kin.dragging or self._kin.flinging:
            self._apply_scroll(self._kin.release(y))
            if self._kin.flinging:
                return "fling"
            return "scroll" if kind in ("up", "down", "drag") else kind
        if kind in SWIPES:
            return self.swipe(kind, x0, y0)
        return "drag"

    # --- swipes ----------------------------------------------------------------

    def _page_scrollable(self) -> bool:
        page = self.st.nav.page
        inner = L.BOX[3] - 2 * L.BOX_PAD
        return self.st.page_content_h.get(page, 0.0) > inner + 0.5

    def _clamp_queue(self, v: float) -> float:
        q = self.st.queue or {}
        lo, hi = L.queue_scroll_range(int(q.get("current", -1)), len(q.get("tracks") or []))
        return max(lo, min(hi, v))

    def _bind_queue_scroll(self) -> None:
        def rng() -> tuple[float, float]:
            q = self.st.queue or {}
            return L.queue_scroll_range(int(q.get("current", -1)), len(q.get("tracks") or []))

        self._kin.get_range = rng
        self._kin.sign = 1.0
        self._kin.overscroll = False
        self._scroll_apply = lambda v: setattr(self.st, "queue_scroll", self._clamp_queue(v))

    def _bind_page_scroll(self) -> None:
        page = self.st.nav.page

        def rng() -> tuple[float, float]:
            inner = L.BOX[3] - 2 * L.BOX_PAD
            return 0.0, max(0.0, self.st.page_content_h.get(page, 0.0) - inner)

        self._kin.get_range = rng
        self._kin.sign = -1.0
        self._kin.overscroll = False
        self._scroll_apply = lambda v, p=page: self.st.page_scroll.__setitem__(p, max(0.0, v))

    def _apply_scroll(self, v: float) -> None:
        if self._scroll_apply is not None:
            self._scroll_apply(v)

    def advance(self, t: float | None = None) -> bool:
        """Step a live fling or sheet settle. Returns True if something moved."""
        if self.sheet_advance(t):
            return True
        moved = False
        if self._kin.animating:
            moved = self._kin.advance(t)
            self._apply_scroll(self._kin.pos)
        if self.st.lib.ptr_phase:
            now = self._kin.clock() if t is None else t
            moved = self._ptr_step(now) or moved
        return moved

    def swipe(self, direction: str, x0: float, y0: float) -> str:
        st = self.st
        nav = st.nav
        if getattr(st, "help_topic", ""):
            if direction == "down":
                st.help_topic = ""
                st.help_scroll = 0.0
                return "help"
            return ""
        if nav.overlay:
            if direction == "down":
                nav.back(has_track=st.has_track)
                return "overlay"
            return ""
        if nav.screen == SCREEN_QUEUE:
            if direction in ("left", "right"):
                self.close_queue()
                return "queue-closed"
            if direction == "down":
                lo, hi = L.queue_scroll_range(int(st.queue.get("current", -1)), len(st.queue.get("tracks") or []))
                if self._scroll0 >= hi - 0.5:  # already showing the oldest played track
                    self.close_queue()
                    return "queue-closed"
            return "scroll"
        # Player screen
        if direction == "left":
            nav.next_page()
            return "page"
        if direction == "right":
            nav.prev_page()
            return "page"
        text_scroll = nav.page != "cover" and in_box(x0, y0) and self._page_scrollable()
        if direction == "up":
            if text_scroll:
                return "scroll"
            self.open_queue()
            return "queue"
        if direction == "down" and L.player_full_screen(st):
            # Full-screen player: swipe down shows the playing album's page
            # (dock + mini bar back). Not from the quick-settings pull zone,
            # and a scrollable bio / album text still scrolls.
            if y0 < L.PLAYER_PULL_TOP or text_scroll:
                return "scroll" if text_scroll else ""
            return self.minimize_player()
        if direction == "down":
            if nav.page == "cover":
                if nav.back(has_track=st.has_track) == "home":
                    self.on_close()
                    return "home"
                return "screen"  # opened from the library mini player: back there
            return "scroll" if text_scroll else ""
        return ""

    def open_queue(self) -> None:
        self.st.nav.open_queue()
        if getattr(self.st.stream, "active", False):
            from capstan_player import stream_status

            self.st.queue = {"current": -1, "tracks": []}

            def _apply(rep: dict[str, Any]) -> None:
                if not getattr(self.st.stream, "active", False):
                    return
                if rep.get("ok") and isinstance(rep.get("tracks"), list):
                    self.st.queue = {
                        "current": int(rep.get("index", 0)),
                        "tracks": [
                            {
                                "title": str(t.get("title") or t.get("id") or ""),
                                "artist": str(t.get("artist") or ""),
                                "album": str(t.get("album") or ""),
                                "duration_s": float(t.get("duration_s") or 0),
                                "pos": i,
                                "playable": True,
                                "stream": True,
                            }
                            for i, t in enumerate(rep["tracks"])
                        ],
                    }
                    redraw = getattr(self, "on_redraw", None)
                    if callable(redraw):
                        redraw()

            stream_status.send_command_async("get_queue", on_done=_apply)
        else:
            self.st.queue = self.api.get_queue()
        self.st.queue_scroll = 0.0  # current track at the top

    # --- keys --------------------------------------------------------------------

    def key(self, name: str) -> str:
        st = self.st
        nav = st.nav
        if getattr(st, "help_topic", ""):
            if name in ("Escape", "BackSpace"):
                st.help_topic = ""
                st.help_scroll = 0.0
                return "help"
        if self._lib_screen():
            return self.lib_key(name)
        if name == "Escape" or name == "BackSpace" and not nav.overlay:
            what = nav.back(has_track=st.has_track)
            if what == "home":
                self.on_close()
            return what
        if nav.overlay == OVERLAY_NEW_PLAYLIST:
            return self._type(name)
        if name == "Left":
            nav.prev_page()
            return "page"
        if name == "Right":
            nav.next_page()
            return "page"
        if name == "Up":
            self.open_queue()
            return "queue"
        if name == "space":
            return self.mini_play()
        return ""

    def _type(self, ch: str) -> str:
        st = self.st
        if ch in ("<", "BackSpace"):
            st.new_name = st.new_name[:-1]
            st.shift = not st.new_name
        elif ch == "^":
            st.shift = not st.shift
        elif ch in (" ", "space"):
            if st.new_name and not st.new_name.endswith(" "):
                st.new_name += " "
        elif ch in ("Return", "KP_Enter"):
            return self._create()
        elif len(ch) == 1 and len(st.new_name) < 64:
            st.new_name += ch.upper() if st.shift else ch
            st.shift = False
        return "type"

    # --- taps --------------------------------------------------------------------

    def dock_tap(self, x: float, y: float | None = None) -> str:
        """Switch to a dock tab. Tapping the active root is a no-op; tapping
        the active tab from a sub-page (album, queue, …) returns to the root."""
        tab = L.dock_tab_at(x, y)
        if not tab:
            return ""
        st = self.st
        if st.nav.overlay:
            return ""
        current = tab_for_screen(st.nav.screen)
        # Leave search: hide the keyboard.
        if current == "search" and tab != "search":
            self.search_focus(False)
        if getattr(st, "help_topic", ""):
            st.help_topic = ""
            st.help_scroll = 0.0
        if tab == current and tab != "player":
            if tab == "library":
                if st.nav.screen != SCREEN_LIBRARY:
                    st.nav.screen = SCREEN_LIBRARY
                    st.nav.stack = []
                    # An album page opened from the player (cover tap) can be the
                    # first library screen of this process: load the lists here
                    # too, or the tab stays on "library not ready yet" with no
                    # fetch and no retry (W3, 2026-11-29).
                    self.load_library()
                    return "dock"
                # Re-tapping Library at root jumps straight back to the top.
                self._kin.stop()
                k = st.lib.tab or "albums"
                st.lib.scroll[k] = 0.0
                st.lib.overscroll.pop(k, None)
                return "dock"
            if tab == "sound":
                if st.nav.screen != SCREEN_SOUND:
                    # Subpages (EQ, DC phase, vinyl type, …) return to the hub.
                    st.nav.screen = SCREEN_SOUND
                    st.nav.stack = []
                    return "dock"
                self._kin.stop()
                st.lib.scroll["sound"] = 0.0
                st.lib.overscroll.pop("sound", None)
                return "dock"
            if tab == "search":
                self._kin.stop()
                st.lib.scroll["search"] = 0.0
                st.lib.overscroll.pop("search", None)
                self.search_focus(True)
                return "dock"
            return "dock"
        if tab == "player":
            st.nav.open_view("player", has_track=st.has_track)
            if st.nav.screen == SCREEN_LIBRARY:
                self.load_library()
            return "dock"
        if tab == "library":
            st.nav.open_view("library")
            self.load_library()
            return "dock"
        if tab == "search":
            st.nav.open_view("search")
            self.open_search(push=False)
            return "dock"
        if tab == "sound":
            if st.nav.screen != SCREEN_SOUND:
                st.nav.open_view("sound")
                self.load_sound()
            else:
                st.nav.stack = []
            return "dock"
        return ""


    def close_queue(self) -> None:
        """Leave the queue via the same landing rule as opening the player."""
        st = self.st
        st.nav.close_queue(has_track=st.has_track)
        if st.nav.screen == SCREEN_LIBRARY:
            self.load_library()

    def go_home(self) -> str:
        """Hide the full-screen UI via org.capstan.Shell.GoHome (closes the shade too)."""
        from capstan_shell.home import request_go_home

        if not request_go_home() and self.on_close:
            self.on_close()
        return "home"

    def tap(self, x: float, y: float) -> str:
        st = self.st
        rid = L.hit(st, x, y) or ""
        if rid == "home-w":
            return self.go_home()
        if rid == "player-down":
            return self.minimize_player()
        if st.nav.screen == SCREEN_QUEUE:
            if rid == "queue-close":
                self.close_queue()
                return "queue-closed"
            if rid == "queue-clear":
                return self._clear_queue()
            return self._tap_queue_row(x, y)
        if st.nav.overlay:
            return self._tap_overlay(rid)
        if rid == "playpause" and st.has_track:
            if (st.audio.no_output or st.np.status != "Playing") and not self.audio_ok():
                return "blocked"
            if getattr(st.stream, "active", False):
                from capstan_player import stream_status

                stream_status.send_command("pause" if st.stream.is_playing else "resume")
            else:
                self.api.play_pause()
        elif rid == "prev" and st.has_track:
            if getattr(st.stream, "active", False):
                from capstan_player import stream_status

                stream_status.send_command("prev")
            else:
                self.api.previous()
        elif rid == "next" and st.has_track:
            if getattr(st.stream, "active", False):
                from capstan_player import stream_status

                stream_status.send_command("next")
            else:
                self.api.next()
        elif rid == "seek" and st.has_track and st.np.duration_s:
            frac = max(0.0, min(1.0, (x - L.LEFT) / L.INNER_W))
            pos = frac * st.np.duration_s
            if getattr(st.stream, "active", False):
                hook = getattr(self, "on_stream_seek", None)
                if callable(hook):
                    hook(pos)
            else:
                self.api.set_position(pos)
        elif rid.startswith("page:"):
            st.nav.go_page(rid.split(":", 1)[1])
        elif rid == "heart" and st.has_track:
            if getattr(st.stream, "active", False):
                return ""
            if not st.current_playable and not st.favorite:
                self.toast("unsupported format on this player")
                return "unsupported"
            fav = self.api.toggle_favorite(st.file)
            if fav is not None:
                st.favorite = bool(fav)
                self.toast("added to Favorites" if st.favorite else "removed from Favorites")
        elif rid == "plus" and st.has_track:
            if getattr(st.stream, "active", False):
                return ""
            st.plus_target = None   # the playing track
            st.nav.overlay = OVERLAY_PLUS
        elif rid == "upnext":
            self.open_queue()
            return "queue"
        elif rid == "box" and st.nav.page == "tracks":
            return self._tap_album_track(y)
        elif rid == "box" and st.nav.page == "cover":
            return self._tap_cover()
        else:
            return ""
        return rid

    def _tap_overlay(self, rid: str) -> str:
        st = self.st
        nav = st.nav
        if rid == "overlay-dismiss":
            nav.overlay = OVERLAY_NONE
            return "dismiss"
        if rid.startswith("plus:"):
            item = rid.split(":", 1)[1]
            if not st.plus_playable:
                self.toast("unsupported format on this player")
                nav.overlay = OVERLAY_NONE
                return "unsupported"
            if item == "play-next":
                self._result(self.api.enqueue(st.plus_file, "next"), "plays next")
                nav.overlay = OVERLAY_NONE
            elif item == "add-queue":
                self._result(self.api.enqueue(st.plus_file, "end"), "added to the queue")
                nav.overlay = OVERLAY_NONE
            elif item == "add-playlist":
                st.playlists = self.api.list_playlists()
                nav.overlay = OVERLAY_PLAYLISTS
            elif item == "new-playlist":
                st.new_name, st.shift = "", True
                nav.overlay = OVERLAY_NEW_PLAYLIST
            return rid
        if rid == "picker:new":
            st.new_name, st.shift = "", True
            nav.overlay = OVERLAY_NEW_PLAYLIST
            return rid
        if rid.startswith("picker:"):
            name = rid.split(":", 1)[1]
            self._result(self.api.add_to_playlist(name, st.plus_file), f"added to {name}")
            if name == "Favorites" and st.plus_file == st.file:
                st.favorite = True
            nav.overlay = OVERLAY_NONE
            return rid
        if rid == "new:cancel":
            nav.overlay = OVERLAY_PLUS
            return rid
        if rid == "new:create":
            return self._create()
        if rid.startswith("key:"):
            return self._type(rid[4:])
        return ""

    def _create(self) -> str:
        st = self.st
        name = st.new_name.strip()
        if not name:
            return ""
        if self._result(self.api.new_playlist(name, st.plus_file), f"added to {name}"):
            st.nav.overlay = OVERLAY_NONE
            st.new_name = ""
        return "create"

    def _result(self, status: Any, ok_msg: str) -> bool:
        s = str(status or "")
        if s == "ok":
            self.toast(ok_msg)
            return True
        self.toast(s[len("error: "):] if s.startswith("error: ") else (s or "something went wrong"))
        return False

    def _clear_queue(self) -> str:
        st = self.st
        q = st.queue or {}
        tracks = list(q.get("tracks") or [])
        if not tracks:
            return ""
        is_stream = any(t.get("stream") for t in tracks) or getattr(st.stream, "active", False)
        st.queue = {"current": -1, "tracks": []}
        st.queue_scroll = 0.0
        if is_stream:
            from capstan_player import stream_status

            stream_status.send_command_async("clear_queue")
        elif hasattr(self.api, "clear_queue"):
            self.api.clear_queue()
        self.toast("queue cleared")
        return "queue-clear"

    def _tap_queue_row(self, x: float, y: float) -> str:
        st = self.st
        q = st.queue or {}
        tracks = list(q.get("tracks") or [])
        cur = int(q.get("current", -1))
        i = L.queue_index_at(y, cur, st.queue_scroll, len(tracks))
        if i is None:
            return ""
        t = tracks[i]
        # Right 56 px hit zone removes the row inline without leaving Queue.
        if x >= L.RIGHT - 56.0:
            is_stream = bool(t.get("stream")) or getattr(st.stream, "active", False)
            pos = int(t.get("pos", i))
            new_tracks = [row for idx, row in enumerate(tracks) if idx != i]
            new_cur = cur
            if not new_tracks:
                new_cur = -1
            elif i < cur:
                new_cur = cur - 1
            elif i == cur:
                new_cur = min(cur, len(new_tracks) - 1)
            st.queue = {"current": new_cur, "tracks": new_tracks}
            if is_stream:
                from capstan_player import stream_status

                stream_status.send_command_async("remove_queue_index", index=pos)
            elif hasattr(self.api, "remove_queue_position"):
                self.api.remove_queue_position(pos)
            return "queue-remove"
        if t.get("stream") or getattr(st.stream, "active", False):
            from capstan_player import stream_status

            stream_status.send_command_async("play_index", index=int(t.get("pos", i)))
            self.close_queue()
            return "play-queue"
        if not t.get("playable", is_playable(t.get("file", ""))):
            self.toast("unsupported format on this player")
            return "unsupported"
        # Tapping a played (or any) track plays from there; the queue stays.
        self.api.play_queue_position(int(t.get("pos", i)))
        self.close_queue()
        return "play-queue"

    # --- full-screen player <-> album page + mini bar ---------------------------

    def _on_mini(self, x: float, y: float) -> bool:
        """Press on the mini now-playing bar (as last drawn on this screen)."""
        st = self.st
        if not st.has_track or st.nav.overlay or getattr(st, "help_topic", ""):
            return False
        for rid, r in getattr(st.lib, "hits", None) or ():
            if rid in ("mini", "mini-play") and L.rect_contains(r, x, y):
                return True
        return False

    def _playing_album(self) -> dict | None:
        """Album data (capstan-player Album) for the current track, or None."""
        st = self.st
        if not st.has_track or getattr(st.stream, "active", False):
            return None
        np = st.np
        album = (getattr(np, "album", "") or "").strip()
        if not album:
            return None
        cur = next((q for q in (st.queue or {}).get("tracks") or []
                    if st.file and q.get("file") == st.file), {})
        artists: list[str] = []
        for a in (cur.get("album_artist"), cur.get("albumartist"), getattr(np, "artist", "")):
            a = (a or "").strip()
            if a and a not in artists:
                artists.append(a)
        for artist in artists:
            data = self.api.album(artist, album)
            if data:
                return data
        return None

    def minimize_player(self) -> str:
        """Full player -> the playing album's page in the library, with the dock
        and the mini bar docked above it. Back from there is the library. With
        no album to show (nothing playing, unknown album) it lands on the
        library itself, which has the dock and mini bar too."""
        st = self.st
        nav = st.nav
        data = self._playing_album()
        while nav.stack and nav.stack[-1] in (SCREEN_PLAYER, SCREEN_QUEUE):
            nav.stack.pop()
        nav.overlay = OVERLAY_NONE
        if data is None:
            nav.screen = SCREEN_LIBRARY
            nav.stack = []
            self.load_library()
            return "library"
        st.lib.album = data  # the playing track already shows in gold on the page
        st.lib.scroll["album"] = 0.0
        if nav.stack and nav.stack[-1] == SCREEN_ALBUM:
            nav.screen = nav.stack.pop()  # came up from this album's mini bar
        else:
            nav.screen = SCREEN_ALBUM
            nav.stack = [SCREEN_LIBRARY]
        return "album"

    def open_full_player(self) -> str:
        """Mini bar tap / swipe up: the full player over the current page."""
        st = self.st
        if not st.has_track:
            return ""
        st.nav.push(SCREEN_PLAYER)
        st.nav.page = "cover"
        return "player"

    def _tap_cover(self) -> str:
        """A tap (never a swipe: classify() gates on TAP_SLOP) on the cover opens
        the playing track's album page, the same page the library uses. The album
        screen is pushed over the player, so the dock shows the library tab and
        back returns to the player. Nothing playing or an unknown album: no-op,
        no toast."""
        st = self.st
        if not st.has_track or getattr(st.stream, "active", False):
            return ""
        np = st.np
        album = (getattr(np, "album", "") or "").strip()
        if not album:
            return ""
        cur = next((q for q in (st.queue or {}).get("tracks") or []
                    if st.file and q.get("file") == st.file), {})
        artists: list[str] = []
        for a in (cur.get("album_artist"), cur.get("albumartist"), getattr(np, "artist", "")):
            a = (a or "").strip()
            if a and a not in artists:
                artists.append(a)
        for artist in artists:
            data = self.api.album(artist, album)
            if data:
                st.lib.album = data
                st.lib.scroll["album"] = 0.0
                st.nav.push(SCREEN_ALBUM)
                return "album"
        return ""

    def _tap_album_track(self, y: float) -> str:
        """A tap on a track-list row plays it when that track is in the queue."""
        st = self.st
        tracks = (st.album_tracks or {}).get("tracks") or []
        top = L.BOX[1] + L.BOX_PAD + 40 - st.page_scroll.get("tracks", 0.0)
        cur_file = st.file
        yy = top
        for t in tracks:
            h = 54 + (24 if t.get("file") == cur_file else 0)
            if yy <= y < yy + h:
                if not t.get("playable", True):
                    self.toast("unsupported format on this player")
                    return "unsupported"
                for q in (st.queue or {}).get("tracks") or []:
                    if q.get("file") == t.get("file"):
                        self.api.play_queue_position(int(q.get("pos", 0)))
                        return "play-queue"
                return ""
            yy += h
        return ""
