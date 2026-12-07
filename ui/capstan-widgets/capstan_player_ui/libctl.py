"""Gestures for the library screens and the eq page (mixed into Controller).

Every tappable region is recorded while drawing (st.lib.hits, first match
wins). Data comes from the player service through `api` (client.py); the
eq / sound pages edit sound.json and push the choices through
`capstan-sys dsp` via apply_audio_route(), off the UI thread.
"""
from __future__ import annotations

import sys
from typing import Any

from capstan_widgets import sound

from capstan_ui.scroll import rubber_band_inverse as rubber_travel

from capstan_ui import osk

from . import prefs, ptr
from .eq import BANDS, EQ_FLAT_OFF_MS, PRESETS, EqState, curve_is_flat, eq_layout, snap, y_to_db
from .library import SORTS, TABS, first_index
from .normalizer import NormalizerState
from .phase import PhaseState
from .replaygain import ReplayGainState
from .pages import (
    LIBRARY_SCREENS,
    SCREEN_ALBUM,
    SCREEN_ARTIST,
    SCREEN_EQ,
    SCREEN_EQ_PRESETS,
    SCREEN_LIBRARY,
    SCREEN_PHASE,
    SCREEN_PLAYER,
    SCREEN_PLAYLIST,
    SCREEN_SEARCH,
    SCREEN_SOUND,
)
from .search import SECTIONS

PRESS_SLOP = 16.0        # design px: same as gestures.TAP_SLOP (a test keeps them equal)
PRESS_HANDOFF_S = 1.5    # longest a committed track tap keeps its wash waiting for the now-playing mark

UNSUPPORTED = "unsupported format on this player"

# Pull-to-refresh (library tabs only, 2026-11-23): finger travel past the top
# that arms a rescan (the visual gap is the damped rubber band, ~38 px here).
PULL_REFRESH_PX = 90.0
LIB_TABS = ("albums", "artists", "playlists")

SCROLL_KEYS = {SCREEN_ARTIST: "artist", SCREEN_ALBUM: "album", SCREEN_PLAYLIST: "playlist", SCREEN_SEARCH: "search", "vinyl": "vinyl",
               SCREEN_SOUND: "sound", SCREEN_PHASE: "phase", SCREEN_EQ_PRESETS: "eq-presets"}


def lib_hit(st, x: float, y: float) -> str:
    from . import layout as _L
    for rid, (rx, ry, rw, rh) in st.lib.hits:
        if rid == "home-w" and not _L.HEADER_W:
            continue   # no header W on player-ui pages: no invisible go-home target
        if rx <= x < rx + rw and ry <= y < ry + rh:
            return rid
    return ""


def scroll_key(st) -> str:
    if st.nav.screen == SCREEN_LIBRARY:
        if getattr(st, "streaming", None) and st.streaming.is_streaming:
            return f"s-{st.streaming.tab}"
        return st.lib.tab
    return SCROLL_KEYS.get(st.nav.screen, "")


class LibraryControls:
    """Uses self.st, self.api, self.toast, self.on_close, self._result."""

    _lib_mode = ""       # "", "rail", "band:<i>", "scroll"
    _lib_scroll0 = 0.0
    _eq_flat_off_id = None
    _eq_flat_off_gen = 0

    # --- data -------------------------------------------------------------------

    LIBRARY_RETRY_MS = 2000   # service busy (a scan holding the index) or not up yet
    LIBRARY_RETRIES = 15      # about 30 s, then the next LibraryChanged / open retries

    def load_library(self, force: bool = False) -> None:
        """Fill the library lists (first open, or a forced reload on show).

        A failed fetch (player service not up yet, or busy past the D-Bus
        timeout) never replaces lists already shown, and never counts as an
        empty library: with nothing loaded yet the tabs say "library not
        ready yet" and a reload is retried until the service answers."""
        lib = self.st.lib
        if lib.loaded and not force:
            if lib.available:
                return
            # A "not ready" tab opened again (W3, 2026-11-29: cover tap, then the
            # Library tab) retries now, not only on LibraryChanged, but in the
            # app's reload worker: three D-Bus calls of up to 5 s each against an
            # absent or busy service must not run on the GTK thread on every tap.
            if self.library_reload_bg():
                return
        if self.library_apply(self.library_fetch()):
            return
        if not lib.loaded:
            lib.available = False
            lib.loaded = True   # a LibraryChanged now reloads in place
        self.library_retry_later()

    def library_reload_bg(self) -> bool:
        """Retry a "not ready" library in the background (the app's worker,
        one fetch at a time). A user open restarts the bounded retry budget.
        False when there is no worker (tests, previews): fetch inline then."""
        reload = getattr(self, "on_library_retry", None)
        if not callable(reload):
            return False
        if not getattr(self, "_lib_retry_armed", False):
            self._lib_retries = 0
        reload()
        return True

    def library_retry_later(self) -> None:
        """Ask the app for a background reload in LIBRARY_RETRY_MS (bounded)."""
        reload = getattr(self, "on_library_retry", None)
        schedule = getattr(self, "schedule", None)
        if not callable(reload) or not callable(schedule):
            return
        n = getattr(self, "_lib_retries", 0)
        if n >= self.LIBRARY_RETRIES or getattr(self, "_lib_retry_armed", False):
            return
        self._lib_retries = n + 1
        self._lib_retry_armed = True

        def fire() -> bool:
            self._lib_retry_armed = False
            reload()
            return False

        schedule(self.LIBRARY_RETRY_MS, fire)

    # --- library reload in place (pull-to-refresh, LibraryChanged) -------------

    def library_fetch(self) -> dict[str, Any]:
        """The three library lists from the player service. Safe off the GTK
        thread (the app runs it in a worker so a reload never freezes the UI)."""
        return {
            "albums": self.api.library_albums() or {},
            "artists": (self.api.library_artists() or {}),
            "playlists": list(self.api.playlists() or []),
        }

    @staticmethod
    def _item_key(tab: str, it: dict) -> tuple:
        if tab == "albums":
            return (it.get("artist") or "", it.get("title") or "")
        return (it.get("name") or "",)

    @staticmethod
    def _item_y(tab: str, i: int) -> float:
        from .geometry_library import GRID_COLS, album_cell_h, artist_row_h, playlist_cell_h

        if tab == "albums":
            return (i // GRID_COLS) * album_cell_h()
        if tab == "artists":
            return i * artist_row_h()
        return (i // 2) * playlist_cell_h()

    def _anchor(self, tab: str) -> tuple[tuple, float] | None:
        """(key of the first item at or below the top of the view, its offset
        from the scroll position), so a reload keeps that item where it is."""
        lib = self.st.lib
        items = getattr(lib, tab)
        off = lib.scroll.get(tab, 0.0)
        if not items or off <= 0.0:
            return None
        for i, it in enumerate(items):
            y = self._item_y(tab, i)
            if y >= off - 0.5:
                return self._item_key(tab, it), y - off
        return None

    def library_apply(self, data: dict[str, Any] | None) -> bool:
        """Swap in freshly fetched lists (GTK thread). Items already on screen
        stay put: each tab's scroll follows its top visible item, so albums
        added above it do not make the list jump; a list at the top stays at
        the top (new items appear there).

        Returns False, changing nothing, when the albums or the artists did
        not come back (service away, or busy past the timeout): a failed call
        must not turn into an empty tab ("no tracks indexed yet")."""
        from capstan_library.browser import sort_letter, sort_name

        lib = self.st.lib
        data = data or {}
        albums = data.get("albums") or {"unavailable": True}
        artists_data = data.get("artists") or {"unavailable": True}
        if albums.get("unavailable") or artists_data.get("unavailable"):
            return False   # service away or busy: keep what is shown
        anchors = {t: self._anchor(t) for t in LIB_TABS}
        self._lib_retries = 0
        lib.available = True
        lib.albums = list(albums.get("albums") or [])
        lib.apply_sort(prefs.load_album_sort())
        artists = list(artists_data.get("artists") or [])
        for a in artists:
            a["letter"] = sort_letter(a.get("name") or "")
        lib.artists = sorted(artists, key=lambda a: (a["letter"] == "#", sort_name(a.get("name") or "")))
        lib.playlists = list(data.get("playlists") or [])
        lib.loaded = True
        self.st.search.tracks_loaded = False   # the search catalog follows on its next open
        for tab, anc in anchors.items():
            if anc is None:
                continue
            key, dy = anc
            for i, it in enumerate(getattr(lib, tab)):
                if self._item_key(tab, it) == key:
                    lib.scroll[tab] = max(0.0, self._item_y(tab, i) - dy)
                    break
        try:
            from capstan_widgets.data import load_stats

            lib.stats = load_stats()
        except Exception:
            pass
        hook = getattr(self, "on_library_applied", None)
        if hook is not None:   # the app warms the cover cache here (libctl sits below the painters)
            try:
                hook(lib.albums)
            except Exception:
                pass
        return True

    def load_search(self) -> None:
        """Recent searches and the slim track list (once; refreshed with the library)."""
        se = self.st.search
        se.recent = prefs.load_recent()
        if not se.tracks_loaded:
            fetch = getattr(self.api, "library_tracks", None)
            se.tracks = list(((fetch() if fetch else None) or {}).get("tracks") or [])
            se.tracks_loaded = True

    def open_search(self, push: bool = True) -> str:
        st = self.st
        self.load_library()
        self.load_search()
        st.search.expanded = ""
        st.lib.scroll["search"] = 0.0
        if push:
            st.nav.push(SCREEN_SEARCH)
        self.search_focus(True)
        return "search"

    def search_focus(self, on: bool) -> None:
        se = self.st.search
        if on:
            osk.show()  # always (re)show: focus is set on open, and a missed show is retried
            from capstan_ui import presstime

            se.focus_at = presstime.now()
            se.touched = False
            from . import caret

            caret.reset(se, se.focus_at)
            self._schedule(presstime.SEARCH_KEYBOARD_IDLE_MS, self._search_idle_timer)
        elif se.focused:
            osk.hide()
        se.focused = on

    def _schedule(self, ms: int, cb) -> bool:  # noqa: ANN001
        """Run cb after ms on the app's main loop (GLib.timeout_add in the app);
        tests and previews have no scheduler and call the checks directly."""
        schedule = getattr(self, "schedule", None)
        if not callable(schedule):
            return False
        schedule(int(ms), cb)
        return True

    def search_idle_check(self, now: float | None = None) -> bool:
        """Auto-hide (decided 2026-11-22): the keyboard goes away by itself
        SEARCH_KEYBOARD_IDLE_MS after it came up, only if the field is still
        empty and untouched. Returns whether it hid."""
        from capstan_ui import presstime

        se = self.st.search
        if not se.focused or se.query or se.touched:
            return False
        now = presstime.now() if now is None else now
        if (now - se.focus_at) * 1000.0 < presstime.SEARCH_KEYBOARD_IDLE_MS - 5:
            return False
        if self.st.nav.screen != SCREEN_SEARCH:
            return False
        self.search_focus(False)
        return True

    def _search_idle_timer(self) -> bool:
        if self.search_idle_check():
            self._redraw()
        return False

    # --- search-pick frame: 2 s, then a short fade ------------------------------

    def pick_fade_step(self, now: float | None = None) -> bool:
        """One step of the search-pick frame fade. Returns True while it still
        fades (call again in FADE_FRAME_MS). When done the highlight is dropped."""
        from capstan_ui import presstime

        a = self.st.lib.album or {}
        if not a.get("highlight"):
            return False
        now = presstime.now() if now is None else now
        alpha = presstime.pick_frame_alpha(a.get("highlight_t0"), now)
        if alpha <= 0.0:
            a.pop("highlight", None)
            a.pop("highlight_t0", None)
        self._redraw()
        return alpha > 0.0

    def _pick_fade_start(self) -> bool:
        from capstan_ui import presstime

        if self.pick_fade_step():
            self._schedule(presstime.FADE_FRAME_MS, self._pick_fade_tick)
        return False

    def _pick_fade_tick(self) -> bool:
        return self.pick_fade_step()

    def set_album_sort(self, sort: str) -> str:
        lib = self.st.lib
        if sort not in SORTS:
            return ""
        if sort != lib.sort:
            lib.apply_sort(sort)
            prefs.save_album_sort(sort)
            lib.scroll["albums"] = 0.0
        return "sort"

    def load_sound(self, path=None) -> None:
        """Load sound.json and the current dsp status capabilities.

        With `status_async` set (the running app), the page opens at once from
        sound.json plus the last known capabilities, and `capstan-sys dsp
        status` (2 s timeout) runs on a worker thread; its answer is merged on
        the GLib main loop and `on_redraw` repaints. Without it (tests,
        previews) the status is read inline as before.
        """
        state = sound.load(path)
        self._eq_path = path
        if not getattr(self, "status_async", False):
            from capstan_widgets.dsp import dsp_status

            self._apply_sound_state(self._with_status(state, dsp_status()))
            self._ensure_vinyl_available()
            return
        self._sound_flags(self.st.sound or {}, state)  # last known flags until status arrives
        self._apply_sound_state(state)
        self._status_gen = getattr(self, "_status_gen", 0) + 1
        self._fetch_status_async(self._status_gen)

    @staticmethod
    def _with_status(state, status):
        if status.get("unavailable"):
            state["dsp_unavailable"] = True
            state["dsp_capabilities"] = []
            state["remaster_available"] = False
        else:
            caps = list(status.get("capabilities") or sound.DEFAULT_CAPABILITIES)
            state["dsp_capabilities"] = caps
            state["dsp_unavailable"] = False
            # remaster DSD stays disabled until status advertises it.
            state["remaster_available"] = "dsd_remaster" in caps or "remaster" in caps
        sound.apply_vinyl_status(state, status)
        sound.apply_eq_status(state, status)
        return state

    def _fetch_status_async(self, gen: int) -> None:
        import threading

        def work() -> None:
            from capstan_widgets.dsp import dsp_status

            try:
                status = dsp_status()  # STATUS_TIMEOUT (2 s) inside
            except Exception:
                return
            self._post_ui(lambda: self._on_status(gen, status))

        threading.Thread(target=work, name="capstan-dsp-status", daemon=True).start()

    def _on_status(self, gen: int, status) -> bool:
        """UI thread: merge a status answer into the current sound state."""
        if gen != getattr(self, "_status_gen", 0):
            return False  # a newer load_sound is in flight
        # Capability flags always merge. EQ preset/bands from the backend
        # also merge, unless a slider is currently held (do not rebuild
        # st.eq under a drag).
        flags = self._with_status({}, status)
        mid_eq_edit = (
            str(getattr(self, "_lib_mode", "") or "").startswith("band:")
            or int(getattr(getattr(self.st, "eq", None), "drag_band", -1) or -1) >= 0
        )
        if mid_eq_edit:
            for key in ("eq", "eq_last", "eq_bands", "user_presets"):
                flags.pop(key, None)
        if self.st.sound is None:
            self._apply_sound_state(sound._normalize(None) | flags)
        else:
            self.st.sound.update(flags)
            if not mid_eq_edit and any(k in flags for k in ("eq", "eq_last", "eq_bands")):
                self.st.eq = EqState.from_sound(self.st.sound)
        self._ensure_vinyl_available()
        self._redraw()
        return False

    def _post_ui(self, fn) -> None:
        try:
            from gi.repository import GLib

            GLib.idle_add(fn)
        except Exception:
            fn()

    def _redraw(self) -> None:
        redraw = getattr(self, "on_redraw", None)
        if callable(redraw):
            redraw()

    def load_eq(self, path=None) -> None:
        self.load_sound(path)

    def _apply_sound_state(self, state) -> None:
        self.st.sound = state
        self.st.eq = EqState.from_sound(state)
        self.st.phase = PhaseState.from_sound(state)
        self.st.replaygain = ReplayGainState.from_sound(state)
        dsd = bool(getattr(self.st.np, "dsd", "") if getattr(self.st, "np", None) else "")
        self.st.normalizer = NormalizerState.from_sound(state, dsd=dsd)

    def _sound_flags(self, src, dest):
        if "dsp_capabilities" in (src or {}):
            dest["dsp_capabilities"] = list(src["dsp_capabilities"])
        if (src or {}).get("dsp_unavailable"):
            dest["dsp_unavailable"] = True
        if "remaster_available" in (src or {}):
            dest["remaster_available"] = bool(src["remaster_available"])
        for key in ("vinyl_available", "vinyl", "vinyl_last"):
            if key in (src or {}):
                dest[key] = src[key]
        return dest

    def _ensure_vinyl_available(self) -> None:
        """Gate the vinyl row on the verb, without exec'ing capstan-sys in tests."""
        snd = self.st.sound
        if snd is None:
            return
        if "vinyl_available" in snd:
            return
        try:
            from capstan_widgets.dsp import probe_dsp_vinyl
            status = probe_dsp_vinyl()
        except Exception:
            return
        snd["vinyl_available"] = status == "available"

    def _on_dsp_applied(self, previous, result) -> None:
        """Revert on busy (exit 3); drop an unavailable capability (exit 4)."""
        if getattr(result, "busy", False):
            restored = self._sound_flags(previous, sound._normalize(previous))
            sound.save(restored, getattr(self, "_eq_path", None), apply=False)
            self._apply_sound_state(restored)
            toast = getattr(self, "toast", None)
            if callable(toast):
                note = getattr(result, "error", "") or "pause or stop first"
                toast(note)
        elif getattr(result, "unavailable", None):
            cap = result.unavailable
            names = cap if isinstance(cap, list) else [cap]
            state = dict(self.st.sound or {})
            caps = [c for c in (state.get("dsp_capabilities") or []) if c not in names]
            state["dsp_capabilities"] = caps
            if "dsd_remaster" in names or "remaster" in names:
                state["remaster_available"] = False
            if "vinyl" in names or True in names:
                state["vinyl_available"] = False
            data = getattr(result, "data", None)
            if data:
                sound.apply_vinyl_status(state, data)
            self._apply_sound_state(state)
        elif getattr(result, "ok", False) and getattr(result, "data", None):
            state = dict(self.st.sound or {})
            sound.apply_vinyl_status(state, result.data)
            caps = result.data.get("capabilities") if isinstance(result.data, dict) else None
            if isinstance(caps, (list, tuple)):
                state["dsp_capabilities"] = [str(c) for c in caps]
                if "vinyl" not in state["dsp_capabilities"]:
                    state["vinyl_available"] = False
            self._apply_sound_state(state)
        self._redraw()  # busy revert / dropped capability shows at once

    def save_sound(self) -> None:
        previous = dict(self.st.sound or sound._normalize(None))
        base = dict(previous)
        if getattr(self.st, "eq", None) is not None:
            self.st.eq.extra = base
            base = self.st.eq.to_sound()
        if getattr(self.st, "phase", None) is not None:
            self.st.phase.extra = base
            base = self.st.phase.to_sound()
        if getattr(self.st, "replaygain", None) is not None:
            self.st.replaygain.extra = base
            base = self.st.replaygain.to_sound()
        if getattr(self.st, "normalizer", None) is not None:
            self.st.normalizer.extra = base
            base = self.st.normalizer.to_sound()
        # Keep in-memory capability flags (not necessarily persisted by _normalize).
        self._sound_flags(self.st.sound, base)

        def on_done(result):
            def after():
                self._on_dsp_applied(previous, result)
                return False
            try:
                from gi.repository import GLib
                GLib.idle_add(after)
            except Exception:
                after()

        vinyl_cmd = getattr(self, "_vinyl_cmd", None)
        self._vinyl_cmd = None
        sound.save(
            base,
            getattr(self, "_eq_path", None),
            apply=True,
            background=True,
            on_done=on_done,
            vinyl_cmd=vinyl_cmd,
        )
        self._apply_sound_state(sound._normalize(base) | {
            "dsp_capabilities": base.get("dsp_capabilities", sound.DEFAULT_CAPABILITIES),
            "dsp_unavailable": base.get("dsp_unavailable", False),
            "remaster_available": base.get("remaster_available", False),
        })

    def save_eq(self) -> None:
        self.save_sound()

    # --- press / move / release ---------------------------------------------------

    def _bind_lib_scroll(self, key: str) -> None:
        st = self.st

        def rng() -> tuple[float, float]:
            hi = max(0.0, st.lib.content_h.get(key, 0.0) - st.lib.view_h.get(key, 0.0))
            return 0.0, hi

        self._kin.get_range = rng
        self._kin.sign = -1.0
        self._kin.overscroll = True   # rubber band, spring-back, edge bounce (2026-11-23)
        self._kin_o.clear()
        self._scroll_apply = lambda v, k=key: self._lib_set(k, v)

    def _lib_set(self, key: str, v: float) -> None:
        """Scroll (clamped) plus the rubber-band offset past an edge."""
        lib = self.st.lib
        c = lib.clamp_scroll(key, v)
        lib.scroll[key] = c
        o = v - c
        self._kin_o[key] = o
        self._ptr_apply(key)
        if key in LIB_TABS and self.st.nav.screen == SCREEN_LIBRARY:
            lib.refresh_armed = (o < 0 and self._kin.dragging and not lib.ptr_phase
                                 and rubber_travel(-o) >= PULL_REFRESH_PX and not lib.scan[2])

    # --- pull-to-refresh sequence (capstan_player_ui.ptr) -------------------------------

    @property
    def _kin_o(self) -> dict:
        d = self.__dict__.get("_kin_o_d")
        if d is None:
            d = self.__dict__["_kin_o_d"] = {}
        return d

    @property
    def ptr_active(self) -> bool:
        """The pull-to-refresh sequence runs (keep the frame clock on)."""
        return ptr.active(self.st.lib)

    def _ptr_hold(self) -> float:
        lib = self.st.lib
        return ptr.hold_px(lib, lib.ptr_now) if ptr.active(lib) else 0.0

    def _ptr_apply(self, key: str) -> None:
        """Rubber-band offset of `key` = the finger / spring part minus the
        height the refresh sequence holds open (only on the pulled tab)."""
        lib = self.st.lib
        v = self._kin_o.get(key, 0.0)
        if key == lib.ptr_tab:
            v -= self._ptr_hold()
        if abs(v) < 0.01:
            lib.overscroll.pop(key, None)
        else:
            lib.overscroll[key] = v

    def _ptr_step(self, now: float) -> bool:
        """Frame-clock step of the sequence. True while it needs a redraw."""
        lib = self.st.lib
        if not ptr.active(lib):
            return False
        busy = getattr(self, "reload_busy", None)
        ptr.step(lib, now, bool(lib.scan[2]), bool(busy()) if busy else False)
        key = lib.ptr_tab or lib.tab
        self._ptr_apply(key)
        return self.st.nav.visible and self.st.nav.screen == SCREEN_LIBRARY and lib.tab == key

    def pull_refresh(self) -> str:
        """Pull-to-refresh released past the threshold on a library tab: ask
        capstan-player for a background rescan and start the hold / result
        sequence. Ignored while a scan or a sequence runs (never two scans)."""
        lib = self.st.lib
        lib.refresh_armed = False
        if lib.scan[2] or ptr.active(lib):
            return "refresh-busy"
        fn = getattr(self.api, "rescan", None)
        if fn is None:
            return "refresh-none"
        now = self._kin.clock()
        ptr.start(lib, now, lib.tab, len(lib.albums))
        lib.scan = (0, 0, True)   # optimistic: ScanProgress corrects it
        self._kin_o.setdefault(lib.tab, 0.0)

        def reply(out: str) -> None:
            if out != "started" and not out.startswith("busy"):
                print(f"capstan-player-ui: rescan: {out}", file=sys.stderr)
                lib.scan = (0, 0, False)
                ptr.fail(lib, self._kin.clock())

        try:
            fn(reply)
        except TypeError:
            fn()
        return "refresh"

    def _set_pressed(self, rid: str) -> bool:
        """Set (or clear, with "") the pressed row; True when it changed."""
        lib = self.st.lib
        changed = lib.pressed != rid or bool(lib.press_file)
        lib.pressed = rid
        lib.pressed_rect = None
        lib.pressed_screen = self.st.nav.screen if rid else ""
        lib.press_file = ""
        lib.press_until = 0.0
        return changed

    def _pressed_row_file(self, rid: str) -> str:
        """File of the playable track row `rid`, else "" (only track rows hand off)."""
        lib = self.st.lib
        kind, _, rest = rid.partition(":")
        try:
            if kind == "track":
                t = (lib.album.get("tracks_list") or [])[int(rest)]
            elif kind == "pl-track":
                t = (lib.playlist.get("tracks") or [])[int(rest)]
            else:
                return ""
        except (ValueError, IndexError):
            return ""
        return (t.get("file") or "") if t.get("playable", True) else ""

    def lib_press(self, x: float, y: float) -> None:
        st = self.st
        rid = lib_hit(st, x, y)
        self._lib_mode = ""
        if getattr(st, "help_topic", ""):
            self._lib_mode = "help"
            self._lib_scroll0 = st.help_scroll
            self._kin.stop()
            self._kin.overscroll = False
            self._kin.get_range = lambda: (0.0, max(0.0, getattr(st, "help_max_scroll", 0.0)))
            self._kin.sign = -1.0
            self._scroll_apply = lambda v: setattr(
                st, "help_scroll", max(0.0, min(getattr(st, "help_max_scroll", 0.0), v))
            )
            self._kin.press(y, self._lib_scroll0)
            return
        if st.nav.screen == SCREEN_EQ:
            if not st.eq.confirm and rid.startswith("band:"):
                self._lib_mode = rid
                self._drag_band(int(rid[5:]), y)
            return
        if rid == "rail" and st.nav.screen == SCREEN_LIBRARY and st.lib.tab in ("albums", "artists"):
            self._lib_mode = "rail"
            self._rail(y)
            return
        key = scroll_key(st)
        self._lib_scroll0 = st.lib.scroll.get(key, 0.0)
        if key:
            self._bind_lib_scroll(key)
            self._kin.press(y, self._lib_scroll0)

    def lib_move(self, x: float, y: float, x0: float, y0: float) -> bool:
        st = self.st
        if self._lib_mode == "help":
            if getattr(self, "_kin", None) is not None and self._kin.dragging:
                st.help_scroll = max(0.0, min(getattr(st, "help_max_scroll", 0.0), self._kin.move(y)))
            else:
                st.help_scroll = max(0.0, min(getattr(st, "help_max_scroll", 0.0), self._lib_scroll0 - (y - y0)))
            return True
        if self._lib_mode == "rail":
            self._rail(y)
            return True
        if self._lib_mode.startswith("band:"):
            self._drag_band(int(self._lib_mode[5:]), y)
            return True
        if st.nav.screen == SCREEN_EQ or abs(x - x0) > abs(y - y0):
            return False
        key = scroll_key(st)
        if key:
            if key == "search" and st.search.focused and abs(y - y0) > 24:
                self.search_focus(False)  # scrolling the results puts the keyboard away
            if getattr(self, "_kin", None) is not None and self._kin.dragging:
                self._lib_set(key, self._kin.move(y))
            else:
                st.lib.scroll[key] = st.lib.clamp_scroll(key, self._lib_scroll0 - (y - y0))
            return True
        return False

    def lib_release(self, kind: str, x: float, y: float, x0: float, y0: float) -> str:
        st = self.st
        mode, self._lib_mode = self._lib_mode, ""
        pressed = st.lib.pressed
        if kind == "tap" and pressed and pressed == lib_hit(st, x0, y0):
            self._set_pressed("")
            hold = self._pressed_row_file(pressed)
            if hold:  # keep the wash until the tapped track shows as playing
                import time
                lib = st.lib
                lib.pressed, lib.pressed_screen = pressed, st.nav.screen
                lib.press_file, lib.press_until = hold, time.monotonic() + PRESS_HANDOFF_S
        else:
            self._set_pressed("")
        if mode == "rail":
            st.lib.rail_letter = ""
            return "rail"
        if mode.startswith("band:"):
            st.eq.drag_band = -1
            self.save_eq()
            return "eq-band"
        if kind == "tap":
            if getattr(self, "_kin", None) is not None:
                self._kin.stop()
            return self.lib_tap(x0, y0)
        if kind in ("left", "right"):
            if getattr(self, "_kin", None) is not None:
                self._kin.stop()
            handled = self._eq_preset_swipe(kind, x0, y0)
            if handled:
                return handled
            return self.lib_swipe(kind)
        if getattr(self, "_kin", None) is not None and (self._kin.dragging or self._kin.flinging):
            key = scroll_key(st)
            refresh = ""
            if key in LIB_TABS and st.nav.screen == SCREEN_LIBRARY and self._kin.dragging:
                if self._kin.overscroll and self._kin.over < 0 and self._kin.raw_travel() >= PULL_REFRESH_PX:
                    refresh = self.pull_refresh()
            st.lib.refresh_armed = False
            if key:
                self._lib_set(key, self._kin.release(y))
            if self._kin.animating:
                return refresh or "fling"
            if refresh:
                return refresh
        return "scroll" if kind in ("up", "down", "drag") else ""

    def _rail(self, y: float) -> None:
        from .geometry_library import album_cell_h, artist_row_h, rail_letter_at, GRID_COLS

        lib = self.st.lib
        letter = rail_letter_at(y)
        lib.rail_letter = letter
        entries = lib.albums if lib.tab == "albums" else lib.artists
        i = first_index(entries, letter)
        if i is None:
            return
        off = (i // GRID_COLS) * album_cell_h() if lib.tab == "albums" else i * artist_row_h()
        lib.scroll[lib.tab] = lib.clamp_scroll(lib.tab, off)

    def _drag_band(self, i: int, y: float) -> None:
        # Live preview only; sound.json / dsp is written once on release
        # so a drag does not spam apply_audio_route.
        lay = eq_layout()
        eq = self.st.eq
        eq.drag_band = i
        eq.sel_band = i
        new_db = y_to_db(y, lay["slider_top"], lay["slider_h"])
        old = eq.bands[i] if 0 <= i < len(eq.bands) else 0.0
        eq.set_band(i, new_db)
        if snap(eq.bands[i] if 0 <= i < len(eq.bands) else new_db) != snap(old):
            self._eq_on_slider_change()

    # --- swipes and keys ------------------------------------------------------------

    def _eq_preset_swipe(self, direction: str, x0: float, y0: float) -> str:
        """Pad themes only: cycle presets on the track or curve, not the sliders."""
        st = self.st
        if st.nav.screen != SCREEN_EQ:
            return ""
        from capstan_ui.controls import uses_pads
        from .eq import cycle_preset, eq_swipe_zone
        if not uses_pads():
            return ""
        if st.eq.confirm:
            return ""
        zone = eq_swipe_zone(x0, y0)
        if zone not in ("preset", "curve"):
            return ""
        self._eq_apply_preset(cycle_preset(st.eq.preset, direction=direction))
        return "eq-preset"

    def lib_swipe(self, direction: str) -> str:
        st = self.st
        if st.nav.screen == SCREEN_SEARCH and direction == "left":
            return ""
        if st.nav.screen == SCREEN_LIBRARY:
            if direction == "left":
                st.lib.next_tab()
            else:
                st.lib.prev_tab()
            return "tab"
        if direction == "right":  # sub-pages and eq: swipe right goes back
            return self.lib_back()
        return ""

    def close_help(self) -> str:
        st = self.st
        if not getattr(st, "help_topic", ""):
            return ""
        st.help_topic = ""
        st.help_scroll = 0.0
        st.help_max_scroll = 0.0
        return "help"

    def open_help(self, topic: str) -> str:
        from .sound_help import has_topic

        if not has_topic(topic):
            return ""
        self.st.help_topic = topic
        self.st.help_scroll = 0.0
        self.st.help_max_scroll = 0.0
        return f"help:{topic}"

    def lib_back(self) -> str:
        st = self.st
        if getattr(st, "help_topic", ""):
            return self.close_help()
        if st.nav.screen == SCREEN_SEARCH:
            if st.search.expanded:
                st.search.expanded = ""  # "show all" -> grouped results
                st.lib.scroll["search"] = 0.0
                return "search"
            # First back / right-swipe / Escape only puts the keyboard away
            # and keeps the query. A second one leaves the page.
            if st.search.focused:
                self.search_focus(False)
                return "search-blur"
        what = st.nav.back(has_track=st.has_track)
        if what in ("queue", "screen") and st.nav.screen == SCREEN_LIBRARY:
            self.load_library()  # no-op once loaded; the album page from the full player sits on it
        if what == "home":
            self.on_close()
        return what

    def lib_key(self, name: str) -> str:
        st = self.st
        if st.nav.screen == SCREEN_SEARCH:
            return self.search_key(name)
        if name in ("Escape", "BackSpace"):
            if st.nav.screen == SCREEN_EQ and st.eq.confirm:
                st.eq.confirm = False
                return "confirm-cancel"
            return self.lib_back()
        if st.nav.screen == SCREEN_LIBRARY and name in ("Left", "Right"):
            return self.lib_swipe("right" if name == "Left" else "left")
        if name == "space":
            return self.mini_play()
        return ""

    def search_key(self, name: str) -> str:
        """Typing on the search screen (capstan-osk or a physical keyboard).
        Never plays: space types a space here."""
        se = self.st.search
        if name == "Escape":
            return self.lib_back()
        from . import caret

        caret.reset(se)   # solid while typing: every key restarts the blink "on"
        if name in ("Return", "KP_Enter"):
            self.search_commit()
            self.search_focus(False)
            if getattr(self.st, "streaming", None) and self.st.streaming.is_streaming:
                self._fire_stream_search(immediate=True)
            return "search"
        if len(name) == 1 or name in ("BackSpace", "space"):
            se.touched = True
        if name == "BackSpace":
            if se.query:
                se.set_query(se.query[:-1])
                self.st.lib.scroll["search"] = 0.0
                if getattr(self.st, "streaming", None) and self.st.streaming.is_streaming:
                    self._fire_stream_search(immediate=False)
            return "type"
        if name in ("space", " "):
            name = " "
            if not se.query or se.query.endswith(" "):
                return "type"
        if len(name) == 1 and name.isprintable():
            if not se.focused:
                self.search_focus(True)
            se.touched = True
            se.set_query(se.query + name)
            self.st.lib.scroll["search"] = 0.0
            if getattr(self.st, "streaming", None) and self.st.streaming.is_streaming:
                self._fire_stream_search(immediate=False)
            return "type"
        return ""

    def search_commit(self) -> None:
        se = self.st.search
        if se.query.strip():
            se.recent = prefs.push_recent(se.recent, se.query)
            prefs.save_recent(se.recent)

    def search_tap(self, rid: str) -> str:
        st, se = self.st, self.st.search
        lib = st.lib
        if rid == "search-field":
            self.search_focus(True)
            return "search-focus"
        if rid == "search-clear":
            se.set_query("")
            if getattr(st, "streaming", None):
                st.streaming.search_query = ""
                st.streaming.search_albums = []
                st.streaming.search_tracks = []
                st.streaming.search_loading = False
            lib.scroll["search"] = 0.0
            self.search_focus(True)
            se.touched = True   # cleared on purpose: no idle auto-hide
            return "search-clear"
        if rid == "recent-clear":
            se.recent = []
            prefs.save_recent([])
            return "recent-clear"
        kind, _, rest = rid.partition(":")
        if kind == "recent":
            se.set_query(se.recent[int(rest)])
            lib.scroll["search"] = 0.0
            self.search_focus(False)
            if getattr(st, "streaming", None) and st.streaming.is_streaming:
                self._fire_stream_search(immediate=True)
            return "recent"
        if kind == "ss-album":
            self.search_commit()
            self.search_focus(False)
            i = int(rest)
            if 0 <= i < len(st.streaming.search_albums):
                return self.open_stream_album(st.streaming.search_albums[i])
            return ""
        if kind == "ss-track":
            self.search_commit()
            self.search_focus(False)
            i = int(rest)
            if 0 <= i < len(st.streaming.search_tracks):
                return self.play_stream_tracks(st.streaming.search_tracks, i)
            return ""
        if kind == "show-all" and rest in SECTIONS:
            se.expanded = rest
            lib.scroll["search"] = 0.0
            self.search_focus(False)
            return "show-all"
        if kind in ("s-artist", "s-album", "s-track"):
            self.search_commit()
            self.search_focus(False)
            i = int(rest)
            if kind == "s-artist":
                return self.open_artist(lib.artists[i].get("name", ""))
            if kind == "s-album":
                a = lib.albums[i]
                return self.open_album(a.get("artist", ""), a.get("title", ""))
            t = se.tracks[i]
            # a track opens its album with that track highlighted; nothing plays
            return self.open_album(t.get("album_artist") or t.get("artist", ""), t.get("album", ""),
                                   highlight=t.get("path") or t.get("file") or "")
        if kind == "results" and se.focused:
            self.search_focus(False)  # tap on empty space under the field
            return "search-blur"
        return ""

    # --- taps ------------------------------------------------------------------------

    def lib_tap(self, x: float, y: float) -> str:
        st = self.st
        rid = lib_hit(st, x, y)
        if getattr(st, "help_topic", ""):
            if rid in ("help-close", "help-scrim"):
                return self.close_help()
            return "help"
        if rid.startswith("help:"):
            return self.open_help(rid.split(":", 1)[1])
        if rid == "home-w":
            return self.go_home()
        if st.nav.screen == SCREEN_EQ:
            return self.eq_tap(rid)
        if st.nav.screen == SCREEN_EQ_PRESETS:
            return self.eq_presets_tap(rid)
        if st.nav.screen == SCREEN_SOUND:
            return self.sound_tap(rid)
        if st.nav.screen == SCREEN_PHASE:
            return self.phase_tap(rid)
        if st.nav.screen == "vinyl":
            return self.vinyl_tap(rid)
        if not rid:
            return ""
        lib = st.lib
        if rid == "title":
            return self.lib_back()
        if st.nav.screen == SCREEN_SEARCH and rid not in ("mini", "mini-play"):
            return self.search_tap(rid)
        if rid == "search":
            return self.open_search()
        if rid == "mode:toggle":
            return self.toggle_player_mode()
        if rid.startswith("stab:"):
            tab = rid[5:]
            if tab in ("albums", "playlists", "tracks"):
                st.streaming.tab = tab
                self._request_stream_load(force=False)
                return "stab"
            return ""
        if rid.startswith("svc:"):
            svc = rid[4:]
            if svc in ("tidal", "qobuz") and svc != st.streaming.service:
                st.streaming.service = svc
                st.streaming.loaded_key = None
                try:
                    from capstan_ui import playermode

                    playermode.save("streaming", svc)
                except Exception:
                    pass
                self._request_stream_load(force=True)
                return "svc"
            return ""
        if rid.startswith("sort:"):
            return self.set_album_sort(rid[5:])
        if rid.startswith("tab:"):
            lib.tab = rid[4:] if rid[4:] in TABS else lib.tab
            return "tab"
        if rid == "mini-play":
            return self.mini_play()
        if rid == "mini":
            st.nav.push(SCREEN_PLAYER)
            st.nav.page = "cover"
            return "player"
        kind, _, rest = rid.partition(":")
        if kind == "s-album":
            i = int(rest)
            if 0 <= i < len(st.streaming.albums):
                return self.open_stream_album(st.streaming.albums[i])
            return ""
        if kind == "s-playlist":
            i = int(rest)
            if 0 <= i < len(st.streaming.playlists):
                return self.open_stream_playlist(st.streaming.playlists[i])
            return ""
        if kind == "s-track":
            i = int(rest)
            if 0 <= i < len(st.streaming.tracks):
                return self.play_stream_tracks(st.streaming.tracks, i)
            return ""
        if kind == "album":
            a = lib.albums[int(rest)]
            return self.open_album(a.get("artist", ""), a.get("title", ""))
        if kind == "artist":
            return self.open_artist(lib.artists[int(rest)].get("name", ""))
        if kind == "artist-album":
            i, j = (int(v) for v in rest.split(":"))
            a = lib.artists[i]["albums"][j]
            return self.open_album(a.get("artist") or lib.artists[i].get("name", ""), a.get("title", ""))
        if kind == "playlist":
            return self.open_playlist(lib.playlists[int(rest)].get("name", ""))
        if kind == "bio":
            lib.bio_expanded = not lib.bio_expanded
            return "bio"
        if kind == "page-album":
            a = lib.artist["albums"][int(rest)]
            return self.open_album(a.get("artist") or lib.artist.get("name", ""), a.get("title", ""))
        if kind == "top":
            t = lib.artist["top"][int(rest)]
            if not t.get("playable", True):
                self.toast(UNSUPPORTED)
                return "unsupported"
            album_artist = next((a.get("artist") for a in lib.artist.get("albums") or []
                                 if a.get("title") == t.get("album")), lib.artist.get("name", ""))
            self._play(self.api.play_album(album_artist, t.get("album", ""), t.get("path") or t.get("file", ""), False))
            return "play-top"
        if kind in ("bar-play", "bar-shuffle"):
            shuffle = kind == "bar-shuffle"
            if st.nav.screen == SCREEN_PLAYLIST:
                if lib.playlist.get("_stream"):
                    return self.play_stream_tracks(lib.playlist.get("tracks") or [], 0, shuffle=shuffle)
                rows = lib.playlist.get("tracks") or []
                first = next((i for i, t in enumerate(rows) if t.get("playable", True)), 0)
                self._play(self.api.play_playlist(lib.playlist.get("name", ""), first, shuffle))
            else:
                a = lib.album
                if a.get("_stream"):
                    return self.play_stream_tracks(a.get("tracks_list") or [], 0, shuffle=shuffle)
                self._play(self.api.play_album(a.get("artist", ""), a.get("title", ""), "", shuffle))
            return kind
        if kind == "track":
            t = (lib.album.get("tracks_list") or [])[int(rest)]
            if lib.album.get("_stream"):
                return self.play_stream_tracks(lib.album.get("tracks_list") or [], int(rest))
            if not t.get("playable", True):
                self.toast(UNSUPPORTED)
                return "unsupported"
            a = lib.album
            self._play(self.api.play_album(a.get("artist", ""), a.get("title", ""), t.get("path") or t.get("file", ""), False))
            return "play-track"
        if kind == "pl-track":
            k = int(rest)
            t = (lib.playlist.get("tracks") or [])[k]
            if lib.playlist.get("_stream"):
                return self.play_stream_tracks(lib.playlist.get("tracks") or [], k)
            if not t.get("playable", True):
                self.toast(UNSUPPORTED)
                return "unsupported"
            self._play(self.api.play_playlist(lib.playlist.get("name", ""), k, False))
            return "play-playlist"
        return ""

    def _play(self, status: Any) -> None:
        s = str(status or "")
        if s != "ok":
            self._result(s, "")

    def mini_play(self) -> str:
        st = self.st
        if not st.has_track:
            return ""
        # No-output is shown as paused, even if MPD still says play.
        if (st.audio.no_output or st.np.status != "Playing") and not self.audio_ok():
            return "blocked"
        self.api.play_pause()
        return "playpause"

    def audio_ok(self) -> bool:
        """Before starting playback: /run/capstan/audio.json (read-only)."""
        from capstan_player import audio_status

        st = self.st
        st.audio = audio_status.read()
        if st.audio.can_play:
            return True
        self.toast(st.audio.play_block_message or st.audio.message)
        return False

    def open_album(self, artist: str, title: str, highlight: str = "") -> str:
        data = self.api.album(artist, title)
        if not data:
            self.toast("album not found")
            return ""
        st = self.st
        if highlight:
            from capstan_ui import presstime

            data["highlight"] = highlight  # path or MPD URI of the track to mark
            data["scroll_to_highlight"] = True
            data["highlight_t0"] = presstime.now()   # the frame shows 2 s, then fades
            self._schedule(presstime.SEARCH_PICK_HOLD_MS, self._pick_fade_start)
        st.lib.album = data
        st.lib.scroll["album"] = 0.0
        st.nav.push(SCREEN_ALBUM)
        return "album"

    def open_artist(self, name: str) -> str:
        st = self.st
        st.lib.artist = self.api.artist(name)
        st.lib.bio_expanded = False
        st.lib.scroll["artist"] = 0.0
        st.nav.push(SCREEN_ARTIST)
        return "artist"

    def open_playlist(self, name: str) -> str:
        st = self.st
        st.lib.playlist = self.api.playlist(name)
        st.lib.scroll["playlist"] = 0.0
        st.nav.push(SCREEN_PLAYLIST)
        return "playlist"

    # --- unified streaming mode hooks (wired by app.py; safe no-ops in tests) ---

    def set_player_mode(self, mode: str, *, auto_wifi: bool = True) -> str:
        want = "streaming" if mode == "streaming" else "library"
        st = self.st
        st.streaming.mode = want
        try:
            from capstan_ui import playermode

            playermode.save(want, st.streaming.service)
        except Exception:
            pass
        hook = getattr(self, "on_mode_change", None)
        if callable(hook):
            hook(want, auto_wifi)
        return f"mode:{want}"

    def toggle_player_mode(self) -> str:
        want = "library" if self.st.streaming.is_streaming else "streaming"
        return self.set_player_mode(want, auto_wifi=(want == "streaming"))

    def _request_stream_load(self, force: bool = False) -> None:
        hook = getattr(self, "on_stream_load", None)
        if callable(hook):
            hook(force)

    def _fire_stream_search(self, immediate: bool = False) -> None:
        hook = getattr(self, "on_stream_search", None)
        if callable(hook):
            hook(self.st.search.query, immediate)

    def open_stream_album(self, album: dict[str, Any]) -> str:
        st = self.st
        data = {
            "id": album.get("id", ""),
            "title": album.get("title", ""),
            "artist": album.get("artist", ""),
            "year": album.get("year", ""),
            "art": album.get("art", ""),
            "cover_url": album.get("cover_url", ""),
            "service": album.get("service", st.streaming.service),
            "tracks_list": list(album.get("tracks_list") or []),
            "_stream": True,
        }
        st.lib.album = data
        st.lib.scroll["album"] = 0.0
        st.nav.push(SCREEN_ALBUM)
        hook = getattr(self, "on_stream_album", None)
        if callable(hook):
            hook(data)
        return "album"

    def open_stream_playlist(self, playlist: dict[str, Any]) -> str:
        st = self.st
        data = {
            "id": playlist.get("id", ""),
            "name": playlist.get("name", ""),
            "arts": list(playlist.get("arts") or []),
            "art": playlist.get("art", ""),
            "cover_url": playlist.get("cover_url", ""),
            "service": playlist.get("service", st.streaming.service),
            "tracks": list(playlist.get("tracks") or []),
            "_stream": True,
        }
        st.lib.playlist = data
        st.lib.scroll["playlist"] = 0.0
        st.nav.push(SCREEN_PLAYLIST)
        hook = getattr(self, "on_stream_playlist", None)
        if callable(hook):
            hook(data)
        return "playlist"

    def play_stream_tracks(self, tracks: list[dict[str, Any]], index: int = 0, *, shuffle: bool = False) -> str:
        if not tracks:
            self.toast("no tracks loaded yet")
            return ""
        if not self.audio_ok():
            return "blocked"
        items = list(tracks)
        idx = max(0, min(len(items) - 1, int(index)))
        if shuffle:
            import random

            random.shuffle(items)
            idx = 0
        hook = getattr(self, "on_stream_play", None)
        if callable(hook):
            hook(self.st.streaming.service, items, idx)
        return "stream-play"

    # --- eq ------------------------------------------------------------------------

    def _eq_timeout_add(self, ms: int, cb):
        hook = getattr(self, "timeout_add", None)
        if hook is not None:
            return hook(ms, cb)
        try:
            from gi.repository import GLib
            return GLib.timeout_add(ms, cb)
        except Exception:
            # No main loop (some unit tests): remember, do not fire.
            self._eq_flat_off_cb = cb
            return "pending"

    def _eq_timeout_remove(self, token) -> None:
        if token is None:
            return
        hook = getattr(self, "timeout_remove", None)
        if hook is not None:
            hook(token)
            return
        if token == "pending":
            self._eq_flat_off_cb = None
            return
        try:
            from gi.repository import GLib
            GLib.source_remove(token)
        except Exception:
            pass

    def _eq_cancel_flat_off(self) -> None:
        token = getattr(self, "_eq_flat_off_id", None)
        self._eq_flat_off_id = None
        self._eq_flat_off_gen = getattr(self, "_eq_flat_off_gen", 0) + 1
        if token is not None:
            self._eq_timeout_remove(token)

    def _eq_schedule_flat_off(self) -> None:
        """Turn the EQ off in 1 s unless a slider or non-flat preset cancels it."""
        self._eq_cancel_flat_off()
        gen = self._eq_flat_off_gen

        def fire():
            if gen != getattr(self, "_eq_flat_off_gen", 0):
                return False
            self._eq_flat_off_id = None
            eq = self.st.eq
            if eq.enabled and curve_is_flat(eq.bands):
                eq.enabled = False
                self.save_eq()
                self._redraw()
            return False

        self._eq_flat_off_id = self._eq_timeout_add(EQ_FLAT_OFF_MS, fire)

    def _eq_on_slider_change(self) -> None:
        self._eq_cancel_flat_off()
        eq = self.st.eq
        if not eq.enabled:
            eq.enabled = True
            # Keep the live bands; do not reload a previously saved custom.
            eq.preset = sound.EQ_CUSTOM
            eq.confirm = False

    def _eq_apply_preset(self, name: str) -> None:
        """Select a preset and set the switch from the resulting curve.

        Any non-zero curve turns the EQ on. A flat curve (built-in flat,
        or a custom that is all zeros) turns it off.
        """
        eq = self.st.eq
        eq.select(name)
        eq.enabled = not curve_is_flat(eq.bands)
        self._eq_cancel_flat_off()
        self.save_eq()

    def eq_tap(self, rid: str) -> str:
        eq = self.st.eq
        if eq.confirm:
            if rid == "confirm-overwrite":
                eq.save_custom()
                self.save_eq()
                self.toast("saved as custom")
                return "eq-saved"
            if rid in ("confirm-cancel", "confirm-dismiss"):
                eq.confirm = False
                return "confirm-cancel"
            return ""
        if rid == "title":
            return self.lib_back()
        if rid == "eq-presets":
            # List skin: the preset row opens the radio list (back returns here).
            from .pages import SCREEN_EQ_PRESETS
            self.st.nav.push(SCREEN_EQ_PRESETS)
            return "open:eq-presets"
        if rid in ("eq-toggle", "eq-switch"):
            eq.toggle()
            if not eq.enabled:
                # EQ off resets the preset to flat (unless
                # it already is). The saved custom curve stays in user_presets.
                if eq.preset != "flat" or not curve_is_flat(eq.bands):
                    eq.select("flat")
                self._eq_cancel_flat_off()
            else:
                # Re-enable the stored curve. The 1 s flat-off rule still
                # applies when that curve is actually flat.
                if curve_is_flat(eq.bands):
                    self._eq_schedule_flat_off()
                else:
                    self._eq_cancel_flat_off()
            self.save_eq()
            return "eq-toggle"
        if rid.startswith("preset:"):
            self._eq_apply_preset(rid[7:])
            return "eq-preset"
        if rid.startswith("band:"):
            return ""  # handled as a drag on press
        if rid == "eq-reset":
            eq.reset()
            if curve_is_flat(eq.bands):
                eq.enabled = False
            self._eq_cancel_flat_off()
            self.save_eq()
            return "eq-reset"
        if rid == "eq-save":
            if eq.save_needs_confirm():
                eq.confirm = True
                return "eq-confirm"
            eq.save_custom()
            self.save_eq()
            self.toast("saved as custom")
            return "eq-saved"
        return ""


    def eq_presets_tap(self, rid: str) -> str:
        """Preset radio list: a tap selects the preset with the usual rules
        (_eq_apply_preset: a non-flat curve turns the EQ on, a flat one off)
        and goes back to the EQ page."""
        if rid == "title":
            return self.lib_back()
        if rid.startswith("preset:"):
            name = rid[7:]
            if name not in PRESETS:
                return ""
            self._eq_apply_preset(name)
            self.lib_back()
            return "eq-preset"
        return ""

    def sound_tap(self, rid: str) -> str:
        from .soundpage import SOUND_PAGE_VIEWS
        from .pages import SCREEN_EQ, SCREEN_PHASE, SCREEN_VINYL

        st = self.st
        if rid == "title":
            return self.lib_back()
        if rid.startswith("toggle:"):
            from .soundpage import _row_available
            field = rid.split(":", 1)[1]
            # Equalizer on/off lives only on the EQ page, never on the hub row.
            if field == "eq":
                st.nav.push(SCREEN_EQ)
                return "open:eq"
            dsd = bool(getattr(st.np, "dsd", "") if st.np else "")
            streaming = bool(getattr(st.stream, "active", False))
            if not _row_available(field, st.sound, dsd=dsd, streaming=streaming):
                if streaming and field in ("remaster", "replaygain"):
                    self.toast("local library only")
                return ""
            nxt = sound.toggle_field(st.sound, field)
            flags = dict(nxt)
            for key in ("dsp_capabilities", "vinyl_available", "vinyl", "vinyl_last"):
                if key in (st.sound or {}) and key not in flags:
                    flags[key] = st.sound[key]
            if "dsp_capabilities" not in flags:
                flags["dsp_capabilities"] = sound.DEFAULT_CAPABILITIES
            self._apply_sound_state(flags)
            self.save_sound()
            return f"toggle:{field}"
        if rid.startswith("row:"):
            from .soundpage import _row_available
            field = rid.split(":", 1)[1]
            dsd = bool(getattr(st.np, "dsd", "") if st.np else "")
            streaming = bool(getattr(st.stream, "active", False))
            if not _row_available(field, st.sound, dsd=dsd, streaming=streaming):
                if streaming and field in ("remaster", "replaygain"):
                    self.toast("local library only")
                return ""
            view = SOUND_PAGE_VIEWS.get(field)
            if not view:
                return ""
            screen = {"eq": SCREEN_EQ, "phase": SCREEN_PHASE, "vinyl": SCREEN_VINYL}[view]
            st.nav.push(screen)
            return f"open:{view}"
        return ""

    def vinyl_tap(self, rid: str) -> str:
        st = self.st
        if rid == "title":
            return self.lib_back()
        if rid.startswith("vinyl:"):
            try:
                typ = int(rid.split(":", 1)[1])
            except (TypeError, ValueError):
                return ""
            nxt = sound.set_vinyl(st.sound or {}, typ)
            flags = dict(nxt)
            for key in ("dsp_capabilities", "vinyl_available", "vinyl", "vinyl_last"):
                if key in (st.sound or {}) and key not in flags:
                    flags[key] = st.sound[key]
            flags["vinyl_available"] = True
            self._apply_sound_state(flags)
            self._vinyl_cmd = typ
            self.save_sound()
            return f"vinyl:{typ}"
        return ""

    def phase_tap(self, rid: str) -> str:
        phase = self.st.phase
        if rid == "title":
            return self.lib_back()
        if rid == "phase-toggle":
            phase.toggle()
            self.save_sound()
            return "phase-toggle"
        if rid.startswith("type:"):
            phase.select_type(rid.split(":", 1)[1])
            self.save_sound()
            return "phase-type"
        if rid.startswith("level:"):
            phase.select_level(rid.split(":", 1)[1])
            self.save_sound()
            return "phase-level"
        return ""




__all__ = ["LibraryControls", "lib_hit", "LIBRARY_SCREENS", "BANDS"]
