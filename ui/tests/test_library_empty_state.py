#!/usr/bin/env python3
""""no tracks indexed yet" only for a library the player service says is empty.

Regression (2026-11-27): while a scan held the index write lock (music
being copied in), every library read had to wait for that lock too, timed
out, and the UI showed "no tracks indexed yet" (artists tab) or "library not
ready yet" over a 500-track library until the next LibraryChanged.
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("capstan-ui", "capstan-player", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / sub))

from capstan_library.index import LibraryIndex  # noqa: E402
from capstan_player_ui import empty as E  # noqa: E402
from capstan_player_ui import render_library as RL  # noqa: E402
from capstan_player_ui.libctl import LibraryControls  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402

ALBUMS = {"sort": "title", "albums": [{"artist": "Mirel Davanzo", "title": "Kiln Of Blue", "letter": "K", "art": ""}]}
ARTISTS = {"artists": [{"name": "Mirel Davanzo", "albums": [{"artist": "Mirel Davanzo", "title": "Kiln Of Blue", "art": ""}]}]}
DOWN_ALBUMS = {"sort": "artist", "albums": [], "unavailable": True}
DOWN_ARTISTS = {"artists": [], "unavailable": True}


class Api:
    def __init__(self, albums=ALBUMS, artists=ARTISTS):
        self.albums, self.artists = albums, artists

    def library_albums(self):
        return self.albums

    def library_artists(self):
        return self.artists

    def playlists(self):
        return []


class CountingApi(Api):
    calls = 0

    def library_albums(self):
        self.calls += 1
        return self.albums


class Ctl(LibraryControls):
    def __init__(self, api):
        self.st = UIState()
        self.api = api
        self.scheduled: list = []
        self.reloads = 0
        self.schedule = lambda ms, cb: self.scheduled.append((ms, cb))
        self.on_library_retry = self._reload

    def _reload(self):
        self.reloads += 1


class LoadTests(unittest.TestCase):
    def test_artists_failure_is_not_an_empty_library(self):
        ctl = Ctl(Api(artists=DOWN_ARTISTS))
        ctl.load_library()
        self.assertFalse(ctl.st.lib.available)
        self.assertEqual(RL._library_empty_copy(ctl.st), E.LIBRARY_UNAVAILABLE)
        self.assertEqual(len(ctl.scheduled), 1)   # a retry is armed

    def test_failed_forced_reload_keeps_the_lists(self):
        api = Api()
        ctl = Ctl(api)
        ctl.load_library()
        self.assertEqual(len(ctl.st.lib.albums), 1)
        api.albums = DOWN_ALBUMS
        ctl.load_library(force=True)
        self.assertEqual(len(ctl.st.lib.albums), 1)
        self.assertEqual(len(ctl.st.lib.artists), 1)
        self.assertTrue(ctl.st.lib.available)

    def test_retry_fires_reload_and_is_bounded(self):
        ctl = Ctl(Api(albums=DOWN_ALBUMS))
        ctl.load_library()
        for _ in range(40):
            if not ctl.scheduled:
                break
            _ms, cb = ctl.scheduled.pop()
            cb()
            ctl.library_retry_later()   # what the app does after another failed reload
        self.assertEqual(ctl.reloads, LibraryControls.LIBRARY_RETRIES)

    def test_success_resets_retries(self):
        api = Api(albums=DOWN_ALBUMS)
        ctl = Ctl(api)
        ctl.load_library()
        api.albums = ALBUMS
        self.assertTrue(ctl.library_apply(ctl.library_fetch()))
        self.assertEqual(ctl._lib_retries, 0)

    def test_empty_copy_needs_a_loaded_answer(self):
        st = UIState()
        self.assertEqual(RL._library_empty_copy(st), E.LIBRARY_UNAVAILABLE)   # never loaded
        ctl = Ctl(Api(albums={"albums": []}, artists={"artists": []}))
        ctl.load_library()
        self.assertEqual(RL._library_empty_copy(ctl.st), E.LIBRARY_EMPTY)     # the service says empty

    def test_frame_key_follows_the_library(self):
        from capstan_player_ui.render import player_frame_key

        ctl = Ctl(Api())
        ctl.st.nav.screen = "library"
        before = player_frame_key(ctl.st)
        ctl.load_library()
        self.assertNotEqual(before, player_frame_key(ctl.st))

    def test_not_ready_reopen_retries_in_the_worker(self):
        """W3 (2026-11-29): a "not ready" tab opened again retries at once, but
        through the app's reload worker, never with D-Bus calls on the GTK thread."""
        api = CountingApi(albums=DOWN_ALBUMS)
        ctl = Ctl(api)
        ctl.load_library()                      # first open: inline fetch, fails
        self.assertFalse(ctl.st.lib.available)
        calls = api.calls
        ctl._lib_retries = LibraryControls.LIBRARY_RETRIES   # budget spent, no retry armed
        ctl._lib_retry_armed = False
        ctl.load_library()                      # the tab is opened again
        self.assertEqual(api.calls, calls)      # nothing fetched inline
        self.assertEqual(ctl.reloads, 1)        # the worker was asked instead
        self.assertEqual(ctl._lib_retries, 0)   # and a user open restarts the budget
        ctl.load_library()
        self.assertEqual(ctl.reloads, 2)

    def test_loaded_library_is_not_refetched(self):
        api = CountingApi()
        ctl = Ctl(api)
        ctl.load_library()
        calls = api.calls
        ctl.load_library()
        self.assertEqual((api.calls, ctl.reloads), (calls, 0))

    def test_not_ready_reopen_without_a_worker_fetches_inline(self):
        api = CountingApi(albums=DOWN_ALBUMS)
        ctl = Ctl(api)
        ctl.on_library_retry = None             # previews / tests without the app
        ctl.load_library()
        api.albums = ALBUMS
        ctl.load_library()
        self.assertTrue(ctl.st.lib.available)
        self.assertEqual(len(ctl.st.lib.albums), 1)


class DockLibraryTapTests(unittest.TestCase):
    def test_library_tab_from_an_album_page_loads_the_library(self):
        """Cover tap in the player opens the album page; the Library tab from
        there must load the lists (it stayed on "library not ready yet")."""
        from capstan_player_ui import layout as L
        from capstan_player_ui.gestures import Controller
        from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_LIBRARY

        st = UIState()
        st.nav.screen = SCREEN_ALBUM
        ctl = Controller(st, Api(), toast=lambda m: None)
        self.assertFalse(st.lib.loaded)
        x, y, w, h = dict(L.dock_tab_rects())["library"]
        self.assertEqual(ctl.dock_tap(x + w / 2, y + h / 2), "dock")
        self.assertEqual(st.nav.screen, SCREEN_LIBRARY)
        self.assertTrue(st.lib.loaded)
        self.assertTrue(st.lib.available)
        self.assertEqual(len(st.lib.albums), 1)


class IndexReadDuringScanTests(unittest.TestCase):
    def test_open_does_not_wait_for_the_writer(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            kw = dict(db_path=str(d / "lib.db"), stats_path=str(d / "stats.json"), art_cache=str(d / "art"))
            LibraryIndex(**kw).close()   # create the schema
            writer = sqlite3.connect(kw["db_path"], isolation_level=None)
            writer.execute("BEGIN IMMEDIATE")   # a scan mid-transaction
            try:
                t0 = time.monotonic()
                with LibraryIndex(**kw) as idx:
                    self.assertEqual(idx.list_albums(), [])
                self.assertLess(time.monotonic() - t0, 1.0)
            finally:
                writer.execute("ROLLBACK")
                writer.close()


if __name__ == "__main__":
    unittest.main()
