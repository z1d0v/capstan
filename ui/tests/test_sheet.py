"""Swipe-down transitions as direct manipulation: gesture state machine,
shade sheet, and top-zone vs body arbitration."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for d in ("capstan-player", "capstan-ui", "capstan-shell", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / d))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_ui import sheet as S  # noqa: E402
from capstan_ui.edges import SHADE_ZONE_PX, in_shade_zone  # noqa: E402
from capstan_player_ui.gestures import Controller  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402
from capstan_ui.sheet import SheetDrag  # noqa: E402


def drag(sh: SheetDrag, ys, t0=0.0, dt=0.016):
    sh.begin(ys[0], t0)
    t = t0
    for y in ys[1:]:
        t += dt
        sh.move(y, t)
    return t


class SheetMachineTests(unittest.TestCase):
    def test_tracks_finger_one_to_one_without_snapping(self):
        sh = SheetDrag(travel=1000)
        sh.begin(100, 0.0)
        for i, y in enumerate((130, 200, 350), 1):
            sh.move(y, i * 0.016)
            self.assertAlmostEqual(sh.shown(), (y - 100) / 1000)
        self.assertTrue(sh.dragging)

    def test_small_drag_then_stop_returns_to_start(self):
        sh = SheetDrag(travel=1000)
        t = drag(sh, [0, 4, 8, 12, 16, 20, 24])     # slow 24 px (2 %), still creeping at lift
        self.assertEqual(sh.release(t), 0)
        t2 = sh._s_t0
        while sh.advance(t2 + 0.01):
            t2 += 0.01
        self.assertEqual(sh.p, 0.0)

    def test_small_drag_pause_release_returns(self):
        sh = SheetDrag(travel=1000)
        t = drag(sh, [0, 40, 80, 120, 160])          # quick start, ~16 % travel
        self.assertEqual(sh.release(t + 0.5), 0)     # held still 500 ms, no flick

    def test_fast_drag_then_pause_is_no_flick(self):
        sh = SheetDrag(travel=1000)
        t = drag(sh, [0, 80, 160, 240, 320])         # 5000 px/s, 32 %: below commit
        self.assertGreater(sh.velocity(t), S.FLICK_V)
        self.assertEqual(sh.velocity(t + 0.2), 0.0)  # paused > 80 ms: velocity is zero
        self.assertEqual(sh.release(t + 0.2), 0)

    def test_flick_commits_even_when_short(self):
        sh = SheetDrag(travel=1000)
        t = drag(sh, [0, 25, 50, 75, 100])           # 1560 px/s, 10 %
        self.assertEqual(sh.release(t), 1)

    def test_flick_up_returns_from_open(self):
        sh = SheetDrag(travel=1000)
        sh.set_rest(1)
        t = drag(sh, [500, 470, 440, 410, 380])
        self.assertEqual(sh.release(t), 0)

    def test_distance_commit_threshold(self):
        for dist, want in ((0.30, 0), (0.36, 1)):
            sh = SheetDrag(travel=1000)
            t = drag(sh, [0, dist * 1000 * 0.5, dist * 1000])
            self.assertEqual(sh.release(t + 0.5), want, dist)

    def test_reverse_origin_open_needs_a_third_to_close(self):
        sh = SheetDrag(travel=1000)
        sh.set_rest(1)
        t = drag(sh, [800, 700, 650])                # 15 % up, paused
        self.assertEqual(sh.release(t + 0.3), 1)
        sh2 = SheetDrag(travel=1000)
        sh2.set_rest(1)
        t = drag(sh2, [800, 600, 400])               # 40 % up
        self.assertEqual(sh2.release(t + 0.3), 0)

    def test_settle_is_short_ease_out(self):
        sh = SheetDrag(travel=1000)
        t = drag(sh, [0, 200, 400])
        sh.release(t + 0.3)
        self.assertGreaterEqual(sh._s_ms, S.SETTLE_MIN_MS)
        self.assertLessEqual(sh._s_ms, S.SETTLE_MAX_MS)
        t0 = sh._s_t0
        start = sh.p
        sh.advance(t0 + sh._s_ms / 2000.0)
        # ease-out: past the halfway mark in half the time
        self.assertGreater((sh.p - start) / (1 - start), 0.5)
        self.assertFalse(sh.advance(t0 + 1.0))
        self.assertEqual(sh.p, 1.0)
        self.assertFalse(sh.active)

    def test_new_touch_interrupts_settle(self):
        sh = SheetDrag(travel=1000)
        t = drag(sh, [0, 200, 400])
        sh.release(t + 0.3)
        t0 = sh._s_t0
        sh.advance(t0 + 0.05)
        mid = sh.p
        self.assertTrue(sh.settling)
        sh.begin(700, t0 + 0.06)                     # grab: no jump
        self.assertTrue(sh.dragging)
        self.assertAlmostEqual(sh.p, mid)
        sh.move(600, t0 + 0.08)
        self.assertAlmostEqual(sh.p, mid - 0.1)

    def test_rubber_band_past_limits(self):
        self.assertEqual(S.rubber(0.5), 0.5)
        over = S.rubber(1.5)
        self.assertGreater(over, 1.0)
        self.assertLess(over - 1.0, S.RUBBER_MAX)
        self.assertLess(S.rubber(-0.5), 0.0)
        self.assertGreater(S.rubber(-0.5), -S.RUBBER_MAX)
        self.assertLess(S.rubber(1.2) - 1.0, 0.2)    # damped: less than the finger moved
        sh = SheetDrag(travel=1000)
        sh.begin(500, 0)
        sh.move(1800, 0.02)
        self.assertLess(sh.shown(), 1.0 + S.RUBBER_MAX)

    def test_dim_is_flat_alpha_and_fades(self):
        sh = SheetDrag(travel=1000)
        sh.set_rest(0)
        self.assertAlmostEqual(sh.dim(), S.DIM_MAX)
        sh.set_rest(1)
        self.assertEqual(sh.dim(), 0.0)


class FakeApi:
    def get_queue(self):
        return {"current": 0, "tracks": []}


class ControllerSheetTests(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        st = UIState()
        st.np.title, st.np.artist = "Song", "Artist"
        self.st = st
        self.pulls = []
        self.ctl = Controller(st, api=FakeApi())
        self.ctl.clock = lambda: self.now[0]
        self.ctl.on_shade_pull = lambda ph, x, y: self.pulls.append((ph, round(y)))
        p = mock.patch.object(L, "PLAYER_NAVBAR", False)
        p.start()
        self.addCleanup(p.stop)
        self.ctl._draw_surface = lambda: object()

        def minimize():
            self.st.nav.screen = "album-page"
            self.st.nav.stack = ["library"]
            return "album"

        self.ctl.minimize_player = minimize

    def swipe(self, x, ys, dt=0.016, pause=0.0, release=True):
        self.ctl.press(x, ys[0])
        for y in ys[1:]:
            self.now[0] += dt
            self.ctl.move(x, y)
        self.now[0] += pause
        return self.ctl.release(x, ys[-1]) if release else None

    def land(self):
        for _ in range(40):
            self.now[0] += 0.016
            self.ctl.advance(self.now[0])
        return self.ctl.pop_sheet_done()

    def test_shade_zone_is_wider_than_the_system_band(self):
        self.assertGreaterEqual(SHADE_ZONE_PX, 60)
        self.assertTrue(in_shade_zone(90))
        self.assertFalse(in_shade_zone(120))
        self.assertGreaterEqual(L.PLAYER_PULL_TOP, SHADE_ZONE_PX)

    def test_edge_start_always_feeds_the_shade_never_collapses(self):
        self.assertTrue(L.player_full_screen(self.st))
        ys = [10, 40, 90, 200, 400, 700, 1000, 1200]  # one continuous swipe, far past the zone
        r = self.swipe(360, ys)
        self.assertEqual(r, "shade")
        self.assertEqual(self.st.nav.screen, "player")           # no minimize
        self.assertEqual(self.pulls[0][0], "begin")
        self.assertEqual(self.pulls[-1][0], "end")
        self.assertTrue(any(ph == "move" for ph, _ in self.pulls))
        self.assertFalse(self.ctl.sheet.active)                    # player sheet never engaged

    def test_start_just_inside_zone_still_the_shade(self):
        r = self.swipe(360, [SHADE_ZONE_PX - 2, 160, 300, 500])
        self.assertEqual(r, "shade")
        self.assertEqual(self.st.nav.screen, "player")

    def test_body_start_collapses_player_and_sheet_tracks(self):
        y0 = SHADE_ZONE_PX + 40
        self.ctl.press(360, y0)
        self.now[0] += 0.016
        self.ctl.move(360, y0 + 20)
        self.assertTrue(self.ctl.sheet_painting)
        for i, y in enumerate((y0 + 100, y0 + 300, y0 + 500), 1):
            self.now[0] += 0.016
            self.ctl.move(360, y)
            self.assertAlmostEqual(self.ctl.sheet.shown(), (y - y0) / L.H, places=6)
        self.assertEqual(self.ctl.release(360, y0 + 500), "sheet")   # 39 %: commits
        self.assertEqual(self.land(), "album")
        self.assertEqual(self.st.nav.screen, "album-page")

    def test_small_drag_then_release_stays_on_full_player(self):
        y0 = 400
        self.swipe(360, [y0, y0 + 6, y0 + 12, y0 + 18, y0 + 24, y0 + 30, y0 + 36])  # slow ~3 %, still creeping
        self.assertEqual(self.land(), "sheet")
        self.assertEqual(self.st.nav.screen, "player")

    def test_small_drag_pause_release_stays_on_full_player(self):
        y0 = 400
        self.swipe(360, [y0, y0 + 60, y0 + 120, y0 + 200], pause=0.4)  # 16 %, paused
        self.assertEqual(self.land(), "sheet")
        self.assertEqual(self.st.nav.screen, "player")

    def test_flick_down_collapses(self):
        y0 = 400
        self.swipe(360, [y0, y0 + 40, y0 + 80, y0 + 120, y0 + 160], dt=0.016)  # 2500 px/s
        self.assertEqual(self.land(), "album")
        self.assertEqual(self.st.nav.screen, "album-page")

    def test_grab_during_settle_then_cancel_back(self):
        y0 = 400
        self.swipe(360, [y0, y0 + 100, y0 + 300, y0 + 500], pause=0.3)  # commits
        self.now[0] += 0.05
        self.ctl.advance(self.now[0])
        self.assertTrue(self.ctl.sheet.settling)
        self.ctl.press(360, 800)                                    # new touch interrupts
        self.assertTrue(self.ctl.sheet.dragging)
        for y in (700, 500, 300, 100):                               # drag it back up
            self.now[0] += 0.016
            self.ctl.move(360, y)
        self.now[0] += 0.3
        self.assertEqual(self.ctl.release(360, 100), "sheet")
        self.assertEqual(self.land(), "sheet")                       # cancelled: full player again
        self.assertEqual(self.st.nav.screen, "player")

    def test_horizontal_swipe_is_not_a_sheet(self):
        self.swipe(300, [500, 500, 500], release=False)
        self.ctl.press(100, 500)
        self.ctl.move(300, 505)
        self.assertFalse(self.ctl.sheet.active)

    def test_tap_in_zone_is_a_tap_not_a_pull(self):
        self.ctl.press(360, 20)
        self.assertEqual(self.ctl.release(361, 21), "")
        self.assertEqual(self.pulls, [])

    def test_mini_bar_swipe_up_is_the_reverse_sheet(self):
        st = self.st
        st.nav.screen = "album-page"
        st.nav.stack = ["library"]
        st.lib.hits = [("mini", L.MINI)]
        mini_y = L.MINI[1] + L.MINI[3] / 2

        def full():
            st.nav.screen = "player"
            return "player"

        self.ctl.open_full_player = full
        self.ctl.press(360, mini_y)
        self.assertTrue(self.ctl._mini_press)
        self.now[0] += 0.016
        self.ctl.move(360, mini_y - 30)
        self.assertTrue(self.ctl.sheet_painting)
        self.assertGreater(self.ctl.sheet.shown(), 0.9)   # begins at the bottom, rising
        y = mini_y
        for _ in range(8):
            y -= 100
            self.now[0] += 0.016
            self.ctl.move(360, y)
        self.now[0] += 0.3
        self.ctl.release(360, y)
        self.assertEqual(self.land(), "player")
        self.assertEqual(st.nav.screen, "player")


class ShadePullTests(unittest.TestCase):
    def make(self):
        from capstan_shell.shade import ShadePull

        self.now = [0.0]
        self.events = []
        pull = ShadePull(lambda: self.events.append("show"), lambda: self.events.append("hide"),
                         lambda: 800.0, clock=lambda: self.now[0])
        return pull

    def run_pull(self, pull, ys, pause=0.0, x=360):
        pull.begin(x, ys[0], 0, self.now[0])
        for y in ys[1:]:
            self.now[0] += 0.016
            pull.move(x, y, self.now[0])
        self.now[0] += pause
        return pull.end(ys[-1], self.now[0])

    def settle(self, pull):
        for _ in range(40):
            self.now[0] += 0.016
            pull.advance(self.now[0])

    def test_follows_finger_from_first_pixels_and_opens(self):
        pull = self.make()
        pull.begin(360, 5, 0, 0.0)
        self.now[0] = 0.016
        pull.move(360, 30, 0.016)                      # 25 px: engaged, mapped
        self.assertEqual(self.events, ["show"])
        self.assertAlmostEqual(pull.sheet.shown(), 25 / 800)
        pull.move(360, 405, 0.032)
        self.assertAlmostEqual(pull.sheet.shown(), 400 / 800)
        self.now[0] = 0.5
        self.assertTrue(pull.end(405, 0.5))
        self.settle(pull)
        self.assertTrue(pull.resting_open)
        self.assertNotIn("hide", self.events)

    def test_one_continuous_swipe_from_top_opens_fully(self):
        pull = self.make()
        self.run_pull(pull, [2, 60, 140, 260, 380, 520, 700], pause=0.0)
        self.settle(pull)
        self.assertTrue(pull.resting_open)

    def test_small_pull_then_stop_closes(self):
        pull = self.make()
        self.run_pull(pull, [5, 15, 25, 35, 45, 55, 65, 75, 85, 95, 105, 115, 125, 135], pause=0.0)  # slow 16 %
        self.settle(pull)
        self.assertFalse(pull.visible)
        self.assertEqual(self.events[-1], "hide")

    def test_small_pull_pause_release_closes(self):
        pull = self.make()
        self.run_pull(pull, [5, 80, 160, 230], pause=0.5)           # 28 %, paused
        self.settle(pull)
        self.assertFalse(pull.visible)

    def test_flick_opens(self):
        pull = self.make()
        self.run_pull(pull, [5, 45, 85, 125, 165])
        self.settle(pull)
        self.assertTrue(pull.resting_open)

    def test_swipe_up_on_open_shade_closes_after_third(self):
        pull = self.make()
        pull.visible = True
        pull.sheet.set_rest(1)
        self.run_pull_from_open(pull, [700, 600, 400, 300], pause=0.4)
        self.settle(pull)
        self.assertFalse(pull.visible)

    def run_pull_from_open(self, pull, ys, pause=0.0):
        pull.begin(360, ys[0], 1, self.now[0])
        for y in ys[1:]:
            self.now[0] += 0.016
            pull.move(360, y, self.now[0])
        self.now[0] += pause
        return pull.end(ys[-1], self.now[0])

    def test_small_up_drag_on_open_shade_stays_open(self):
        pull = self.make()
        pull.visible = True
        pull.sheet.set_rest(1)
        self.run_pull_from_open(pull, [700, 680, 640, 600], pause=0.4)
        self.settle(pull)
        self.assertTrue(pull.resting_open)

    def test_tap_is_not_a_pull_and_up_on_closed_does_nothing(self):
        pull = self.make()
        pull.begin(360, 20, 0, 0.0)
        pull.move(360, 22, 0.01)
        self.assertFalse(pull.end(22, 0.02))
        self.assertEqual(self.events, [])
        pull.begin(360, 300, 0, 1.0)
        self.assertFalse(pull.move(360, 200, 1.01))

    def test_interrupt_while_settling_grabs_sheet(self):
        pull = self.make()
        self.run_pull(pull, [5, 100, 200, 400], pause=0.3)
        self.now[0] += 0.05
        pull.advance(self.now[0])
        mid = pull.sheet.p
        self.assertTrue(pull.sheet.settling)
        pull.begin(360, 500, 1, self.now[0])
        self.assertTrue(pull.sheet.dragging)
        self.assertAlmostEqual(pull.sheet.p, mid)

    def test_open_from_dbus_eases_instead_of_jumping(self):
        pull = self.make()
        self.assertTrue(pull.open_animated(0.0))
        self.assertEqual(pull.sheet.p, 0.0)
        self.assertTrue(pull.sheet.settling)
        self.assertFalse(pull.open_animated(0.01))      # already on its way: ignored

    def test_paint_translates_cached_surface(self):
        import cairo
        from capstan_shell.shade import paint_shade_sheet
        from capstan_ui.framecache import FrameCache
        from capstan_ui.style import SCREEN_H, SCREEN_W

        cache = FrameCache()
        cache.capture(lambda cr: (cr.set_source_rgb(1, 0, 0), cr.paint()))
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
        cr = cairo.Context(out)
        self.assertTrue(paint_shade_sheet(cr, cache, 0.5, 800.0))
        out.flush()
        buf = out.get_data()
        stride = out.get_stride()

        def px(y):
            o = y * stride + 10 * 4
            return bytes(buf[o:o + 4])
        self.assertEqual(px(200)[2], 255)    # inside the sheet: red
        self.assertEqual(px(1000)[3] > 0, True)   # below: flat scrim alpha
        self.assertEqual(px(1000)[2], px(1100)[2])  # flat, no gradient


if __name__ == "__main__":
    unittest.main()
