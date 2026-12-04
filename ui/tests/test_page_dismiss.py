"""Swipe-down-to-dismiss on the album and playlist pages: the page follows the
finger over the cached browser, commits at 160 px or a flick, springs back below that, never while the list is scrolled
away from the top, and the top edge zone still opens the shade."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for d in ("capstan-player", "capstan-ui", "capstan-shell", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / d))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui import sheetctl  # noqa: E402
from capstan_ui.edges import SHADE_ZONE_PX  # noqa: E402
from capstan_player_ui.gestures import Controller  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402


class FakeApi:
    def get_queue(self):
        return {"current": 0, "tracks": []}


class PageDismissTests(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        st = UIState()
        st.np.title, st.np.artist = "Song", "Artist"
        self.st = st
        self.pulls = []
        self.ctl = Controller(st, api=FakeApi())
        self.ctl.clock = lambda: self.now[0]
        self.ctl.on_shade_pull = lambda ph, x, y: self.pulls.append((ph, round(y)))
        self.draws = []
        self.ctl._draw_surface = lambda: self.draws.append(st.nav.screen) or object()
        self.y0 = SHADE_ZONE_PX + 200

    def album(self, scroll=0.0):
        st = self.st
        st.nav.screen, st.nav.stack = "album-page", ["library"]
        st.lib.tab = "albums"
        st.lib.scroll["albums"] = 1234.0          # the browser's own position
        st.lib.scroll["album"] = scroll

    def playlist(self):
        st = self.st
        st.nav.screen, st.nav.stack = "playlist", ["library"]
        st.lib.tab = "playlists"
        st.lib.scroll["playlists"] = 456.0
        st.lib.scroll["playlist"] = 0.0

    def drag(self, ys, dt=0.016, pause=0.0, x=200):
        self.ctl.press(x, ys[0])
        for y in ys[1:]:
            self.now[0] += dt
            self.ctl.move(x, y)
        self.now[0] += pause
        return self.ctl.release(x, ys[-1])

    def land(self):
        for _ in range(40):
            self.now[0] += 0.016
            self.ctl.advance(self.now[0])
        return self.ctl.pop_sheet_done()

    def test_page_follows_finger_one_to_one(self):
        self.album()
        y0 = self.y0
        self.ctl.press(200, y0)
        for y in (y0 + 20, y0 + 80, y0 + 140):
            self.now[0] += 0.016
            self.ctl.move(200, y)
            self.assertTrue(self.ctl.sheet_painting)
            self.assertAlmostEqual(self.ctl.sheet.shown() * L.H, y - y0, places=4)

    def test_past_160_commits_back_to_browser_keeping_scroll(self):
        self.album()
        y0 = self.y0
        r = self.drag([y0, y0 + 60, y0 + 120, y0 + 170], pause=0.3)   # slow, paused: no flick
        self.assertEqual(r, "sheet")
        self.land()
        self.assertEqual(self.st.nav.screen, "library")
        self.assertEqual(self.st.lib.tab, "albums")
        self.assertEqual(self.st.lib.scroll["albums"], 1234.0)

    def test_playlist_page_too(self):
        self.playlist()
        y0 = self.y0
        self.drag([y0, y0 + 80, y0 + 170], pause=0.3)
        self.land()
        self.assertEqual(self.st.nav.screen, "library")
        self.assertEqual(self.st.lib.tab, "playlists")
        self.assertEqual(self.st.lib.scroll["playlists"], 456.0)

    def test_below_threshold_springs_back(self):
        self.album()
        y0 = self.y0
        self.drag([y0, y0 + 50, y0 + 100, y0 + 150], pause=0.3)
        self.assertEqual(self.land(), "sheet")
        self.assertEqual(self.st.nav.screen, "album-page")
        self.assertEqual(self.st.lib.scroll["album"], 0.0)
        self.assertFalse(self.ctl.sheet_painting)

    def test_fast_fling_commits_below_threshold(self):
        self.album()
        y0 = self.y0
        self.drag([y0, y0 + 30, y0 + 60, y0 + 90, y0 + 120], dt=0.012)   # 2500 px/s
        self.land()
        self.assertEqual(self.st.nav.screen, "library")

    def test_not_when_scrolled_away_from_top(self):
        self.album(scroll=300.0)
        y0 = self.y0
        self.ctl.press(200, y0)
        for y in (y0 + 40, y0 + 120, y0 + 200):
            self.now[0] += 0.016
            self.ctl.move(200, y)
        self.assertFalse(self.ctl.sheet_painting)
        self.ctl.release(200, y0 + 200)
        self.land()
        self.assertEqual(self.st.nav.screen, "album-page")

    def test_swipe_up_still_scrolls_the_list(self):
        self.album()
        y0 = self.y0 + 300
        self.ctl.press(200, y0)
        self.now[0] += 0.016
        self.ctl.move(200, y0 - 60)
        self.assertFalse(self.ctl.sheet_painting)
        self.assertEqual(self.ctl._cand, "")

    def test_top_zone_still_opens_the_shade(self):
        self.album()
        r = self.drag([10, 40, 120, 300, 500])
        self.assertEqual(r, "shade")
        self.assertEqual(self.pulls[0][0], "begin")
        self.assertEqual(self.st.nav.screen, "album-page")
        self.assertFalse(self.ctl.sheet_painting)

    def test_surfaces_drawn_once_frames_only_translate(self):
        self.album()
        y0 = self.y0
        self.ctl.press(200, y0)
        for i in range(1, 30):
            self.now[0] += 0.016
            self.ctl.move(200, y0 + i * 4)
        self.assertEqual(self.draws, ["album-page", "library"])   # page, then the browser behind

    def test_pressed_row_wash_not_baked_into_the_page(self):
        self.album()
        st = self.st
        st.lib.hits = [("track:0", (0, self.y0 - 20, 720, 80))]
        seen = []
        self.ctl._draw_surface = lambda: seen.append(st.lib.pressed) or object()
        self.ctl.press(200, self.y0)
        self.now[0] += 0.016
        self.ctl.move(200, self.y0 + 30)
        self.assertEqual(seen[0], "")

    def test_commit_threshold_is_160_design_px(self):
        self.assertEqual(sheetctl.PAGE_DISMISS_PX, 160.0)
        sh = self.ctl.sheet
        sh.travel, sh.commit_px = float(L.H), 160.0
        sh.set_rest(0)
        sh.begin(500, 0.0)
        sh.move(659, 0.5)
        self.assertEqual(sh.decide(0.9), 0)
        sh.move(661, 0.6)
        self.assertEqual(sh.decide(1.0), 1)

    def test_other_sheets_keep_their_commit_fraction(self):
        st = self.st
        with mock.patch.object(L, "PLAYER_NAVBAR", False):
            self.ctl.minimize_player = lambda: (setattr(st.nav, "screen", "album-page"),
                                                setattr(st.nav, "stack", ["library"])) and "album"
            self.ctl.press(360, 400)
            self.now[0] += 0.016
            self.ctl.move(360, 430)
            self.assertIsNone(self.ctl.sheet.commit_px)


if __name__ == "__main__":
    unittest.main()
