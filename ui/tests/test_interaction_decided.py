"""Decided interaction rules (docs/INTERACTION.md):

- the playing track shows a static equaliser icon,
- the search keyboard hides by itself after 8 s, only when empty and untouched,
- the frame around a track picked in search stays 2 s, then fades,
- a long-press on a track row opens the "+" menu for that track,
- a tap keeps its pressed look at least 90 ms before it acts.

No real capstan-sys or power calls: the shade test replaces them."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import cairo

from capstan_ui import presstime
from capstan_player_ui.gestures import Controller
from capstan_player_ui.model import UIState
from capstan_player_ui.pages import OVERLAY_PLUS, SCREEN_ALBUM, SCREEN_PLAYLIST, SCREEN_SEARCH

from testsupport.press import centre, ev
from testsupport.libctl import center, draw
from testsupport.search import Env, SearchApi, TRACKS


class FakeClock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeSchedule:
    def __init__(self):
        self.calls = []

    def __call__(self, ms, cb):
        self.calls.append((ms, cb))
        return len(self.calls)

    def run(self):
        calls, self.calls = self.calls, []
        for _ms, cb in calls:
            cb()


class PlusApi(SearchApi):
    def enqueue(self, f, where):
        self.calls.append(("enqueue", f, where))
        return "ok"

    def add_to_playlist(self, name, f):
        self.calls.append(("add_to_playlist", name, f))
        return "ok"

    def list_playlists(self):
        return ["Favorites", "Road"]


# --------------------------------------------------------------- timing ---
class PressTimeTests(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(presstime.MIN_PRESS_MS, 90)
        self.assertEqual(presstime.LONG_PRESS_MS, 500)
        self.assertEqual(presstime.SEARCH_PICK_HOLD_MS, 2000)
        self.assertEqual(presstime.SEARCH_KEYBOARD_IDLE_MS, 8000)

    def test_hold_ms(self):
        self.assertEqual(presstime.press_hold_ms(10.0, 10.030), 60)
        self.assertEqual(presstime.press_hold_ms(10.0, 10.2), 0)
        self.assertEqual(presstime.press_hold_ms(None, 10.0), 0)

    def test_pick_alpha(self):
        a = presstime.pick_frame_alpha
        self.assertEqual(a(0.0, 1.9), 1.0)
        self.assertEqual(a(0.0, 2.0), 1.0)
        self.assertAlmostEqual(a(0.0, 2.15), 0.5, places=2)
        self.assertEqual(a(0.0, 2.4), 0.0)

    def test_min_press_defers_a_quick_tap(self):
        clock, sched, runs = FakeClock(), FakeSchedule(), []
        mp = presstime.MinPress(schedule=sched, clock=clock)
        mp.down()
        clock.t += 0.030
        self.assertEqual(mp.up(lambda: runs.append(1)), 60)
        self.assertEqual(runs, [])
        self.assertTrue(mp.pending)
        sched.run()
        self.assertEqual(runs, [1])

    def test_slow_tap_or_no_press_shown_acts_at_once(self):
        clock, sched, runs = FakeClock(), FakeSchedule(), []
        mp = presstime.MinPress(schedule=sched, clock=clock)
        mp.down()
        clock.t += 0.2
        self.assertEqual(mp.up(lambda: runs.append("slow")), 0)
        mp.down()
        self.assertEqual(mp.up(lambda: runs.append("hidden"), visible=False), 0)
        self.assertEqual(runs, ["slow", "hidden"])
        self.assertEqual(sched.calls, [])

    def test_next_touch_runs_the_waiting_release_first(self):
        clock, sched, runs = FakeClock(), FakeSchedule(), []
        mp = presstime.MinPress(schedule=sched, clock=clock)
        mp.down()
        mp.up(lambda: runs.append("first"))
        mp.down()
        self.assertEqual(runs, ["first"])
        sched.run()                       # the old timer finds nothing to do
        self.assertEqual(runs, ["first"])

    def test_shade_chip_waits_90ms_with_the_gold_on(self):
        from capstan_shell import chrome, shade, sysctl
        from testsupport.press import FakeDA

        with mock.patch.object(sysctl, "sys_request", side_effect=AssertionError("real capstan-sys")), \
                mock.patch.object(sysctl, "power", side_effect=AssertionError("real power")):
            win = chrome.ShadeWindow.__new__(chrome.ShadeWindow)
            win.scale, win.logical_w, win.logical_h = 1.0, 720, 1280
            win.model = shade.ShadeModel(route="se", gain="normal", brightness=128, brightness_max=255, timeout_s=120)
            win.bar = chrome.BarState()
            win._dispatch = None
            win._press_rid = win._press_rect = None
            win._drag_brightness, win._edge_kind = False, None
            win.open, win.frames = True, None
            win.pull = SimpleNamespace(sheet=SimpleNamespace(p=1.0, active=False))
            win.swipe = SimpleNamespace(start=lambda *a: None, move=lambda *a: None, end=lambda: None, active=False)
            win.pull_event = lambda *a: False
            taps = []
            win.app = SimpleNamespace(note_activity=lambda: None, handle_shade_tap=taps.append)
            win.da = FakeDA(win)
            clock, sched = FakeClock(), FakeSchedule()
            win._minpress = presstime.MinPress(schedule=sched, clock=clock)
            r = next(rr for h, rr in shade.layout_shade(win.model).hits if h == "timeout:60")
            win._on_press(None, ev(*centre(r)))
            clock.t += 0.020
            win._on_release(None, ev(*centre(r)))
            self.assertEqual(taps, [])
            self.assertEqual(win._press_rid, "timeout:60")      # still drawn gold
            self.assertEqual(sched.calls[0][0], 70)
            sched.run()
            self.assertEqual(taps, ["timeout:60"])
            self.assertIsNone(win._press_rid)


# --------------------------------------------------------- playing icon ---
class PlayingIconTests(unittest.TestCase):
    def _album_state(self):
        st = UIState()
        st.nav.screen = SCREEN_ALBUM
        st.lib.album = {"title": "Kiln Of Blue", "artist": "Mirel Davanzo", "art": "", "notes": {},
                        "tracks_list": [{"track_no": i + 1, "title": f"Track {i + 1}", "duration_s": 200,
                                         "file": f"f{i}", "playable": True} for i in range(5)]}
        st.file = "f2"
        return st

    def _draw_spy(self, st):
        from capstan_player_ui import render
        from capstan_player_ui import render_library as RL

        icons, texts = [], []
        real_icon, real_text = RL.draw_playing_icon, RL._text

        def icon(cr, x, base, size, color):
            icons.append((x, base, size, tuple(color)))
            return real_icon(cr, x, base, size, color)

        def text(cr, x, y, s, size, *a, **k):
            texts.append(str(s))
            return real_text(cr, x, y, s, size, *a, **k)

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        with mock.patch.object(RL, "draw_playing_icon", icon), mock.patch.object(RL, "_text", text):
            render.draw_screen(cairo.Context(surf), st)
        return icons, texts, RL

    def test_album_page_marks_the_playing_track_with_the_icon(self):
        st = self._album_state()
        icons, texts, RL = self._draw_spy(st)
        self.assertEqual(len(icons), 1)
        self.assertEqual(icons[0][3], tuple(RL.GOLD_TEXT))
        self.assertNotIn("3", texts)               # the icon replaces the playing track's number
        self.assertIn("2", texts)
        self.assertIn("4", texts)

    def test_icon_is_static(self):
        st = self._album_state()
        a, _t, _RL = self._draw_spy(st)
        with mock.patch.object(presstime, "now", return_value=presstime.now() + 0.37):
            b, _t, _RL = self._draw_spy(st)
        self.assertEqual(a, b)                     # same bars frame after frame: no animation

    def test_no_icon_without_a_playing_track(self):
        st = self._album_state()
        st.file = ""
        icons, texts, _RL = self._draw_spy(st)
        self.assertEqual(icons, [])
        self.assertIn("3", texts)

    def test_playlist_page_marks_the_playing_track(self):
        st = UIState()
        st.nav.screen = SCREEN_PLAYLIST
        st.lib.playlist = {"name": "Road", "arts": [],
                           "tracks": [{"title": f"Song {i}", "artist": "A", "album": "B", "duration_s": 100,
                                       "file": f"p{i}", "playable": True} for i in range(4)]}
        st.file = "p1"
        icons, _texts, _RL = self._draw_spy(st)
        self.assertEqual(len(icons), 1)


# ------------------------------------------------- search: keyboard + pick ---
class SearchKeyboardIdleTests(Env, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.st = UIState()
        self.api = SearchApi()
        self.ctl = Controller(self.st, self.api, on_close=lambda: None, toast=lambda m: None)
        self.sched = FakeSchedule()
        self.ctl.schedule = self.sched
        self.st.nav.open_view("library")
        self.ctl.load_library(force=True)
        self.ctl.open_search()

    def test_open_search_arms_the_8s_timer(self):
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertTrue(self.st.search.focused)
        self.assertIn(8000, [ms for ms, _cb in self.sched.calls])

    def test_hides_after_8s_when_empty_and_untouched(self):
        t0 = self.st.search.focus_at
        self.assertFalse(self.ctl.search_idle_check(now=t0 + 7.5))
        self.assertTrue(self.st.search.focused)
        self.assertTrue(self.ctl.search_idle_check(now=t0 + 8.0))
        self.assertFalse(self.st.search.focused)
        self.assertEqual(self.osk_calls(2)[-1], "hide")

    def test_typed_query_keeps_the_keyboard(self):
        self.ctl.key("b")
        self.ctl.key("BackSpace")                 # empty again, but touched
        self.assertEqual(self.st.search.query, "")
        self.assertFalse(self.ctl.search_idle_check(now=self.st.search.focus_at + 9))
        self.assertTrue(self.st.search.focused)

    def test_query_present_keeps_the_keyboard(self):
        self.st.search.set_query("blue")
        self.assertFalse(self.ctl.search_idle_check(now=self.st.search.focus_at + 30))

    def test_timer_callback_hides_and_redraws(self):
        redraws = []
        self.ctl.on_redraw = lambda: redraws.append(1)
        with mock.patch.object(presstime, "now", return_value=self.st.search.focus_at + 8.1):
            self.sched.run()
        self.assertFalse(self.st.search.focused)
        self.assertEqual(redraws, [1])

    def test_scroll_result_tap_and_outside_tap_still_hide(self):
        # outside (empty results area) hides at once
        self.assertEqual(self.ctl.search_tap("results"), "search-blur")
        self.assertFalse(self.st.search.focused)


class SearchPickFadeTests(Env, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.st = UIState()
        self.api = SearchApi()
        self.ctl = Controller(self.st, self.api, on_close=lambda: None, toast=lambda m: None)
        self.sched = FakeSchedule()
        self.ctl.schedule = self.sched
        self.st.nav.open_view("library")
        self.ctl.load_library(force=True)

    def _open_pick(self):
        hl = TRACKS[1]["path"]
        self.assertEqual(self.ctl.open_album("Mirel Davanzo", "Kiln Of Blue", highlight=hl), "album")
        return self.st.lib.album

    def _title_weight(self):
        from capstan_player_ui import render_library as RL
        seen = {}
        real = RL._text

        def spy(cr, x, y, s, size, *a, **k):
            if "Blue in Grey" in str(s):
                seen["w"] = a[1] if len(a) > 1 else k.get("weight")
            return real(cr, x, y, s, size, *a, **k)

        with mock.patch.object(RL, "_text", spy):
            draw(self.st)
        return seen.get("w")

    def test_frame_holds_2s_then_fades_and_is_dropped(self):
        a = self._open_pick()
        t0 = a["highlight_t0"]
        self.assertIn(2000, [ms for ms, _cb in self.sched.calls])
        from capstan_player_ui import render_library as RL
        self.assertEqual(RL.search_pick_alpha(a), 1.0)
        self.assertTrue(self.ctl.pick_fade_step(now=t0 + 2.1))        # fading
        self.assertIn("highlight", a)
        self.assertFalse(self.ctl.pick_fade_step(now=t0 + 2.5))       # gone
        self.assertNotIn("highlight", a)

    def test_drawn_frame_follows_the_fade(self):
        from capstan_player_ui import render_library as RL
        a = self._open_pick()
        self.assertEqual(self._title_weight(), RL.SEMI)               # picked row emphasised while shown
        a["highlight_t0"] = presstime.now() - 3.0                    # past the fade
        self.assertEqual(RL.search_pick_alpha(a), 0.0)
        self.assertNotEqual(self._title_weight(), RL.SEMI)            # back to a plain row

    def test_timers_chain_the_fade(self):
        a = self._open_pick()
        redraws = []
        self.ctl.on_redraw = lambda: redraws.append(1)
        with mock.patch.object(presstime, "now", return_value=a["highlight_t0"] + 2.05):
            self.sched.run()                                           # hold done: first fade step
        self.assertEqual(self.sched.calls[0][0], presstime.FADE_FRAME_MS)
        with mock.patch.object(presstime, "now", return_value=a["highlight_t0"] + 3.0):
            self.sched.run()
        self.assertNotIn("highlight", a)
        self.assertGreaterEqual(len(redraws), 2)


# ---------------------------------------------------------- long-press ---
class LongPressTests(Env, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.st = UIState()
        self.api = PlusApi()
        self.ctl = Controller(self.st, self.api, on_close=lambda: None, toast=lambda m: None)
        self.st.nav.open_view("library")
        self.ctl.load_library(force=True)
        self.ctl.open_album("Mirel Davanzo", "Kiln Of Blue")
        draw(self.st)

    def test_long_press_opens_plus_for_that_track_and_release_does_nothing(self):
        x, y = center(self.st, "track:1")
        self.ctl.press(x, y)
        self.assertEqual(self.ctl.long_press_target(), "track:1")
        self.assertEqual(self.ctl.long_press(), "plus")
        self.assertEqual(self.st.nav.overlay, OVERLAY_PLUS)
        self.assertEqual(self.st.plus_file, TRACKS[1]["file"])
        self.assertEqual(self.st.lib.pressed, "")
        self.assertEqual(self.ctl.release(x, y), "plus")
        self.assertFalse([c for c in self.api.calls if c[0].startswith("play")])
        # the sheet is drawn over the album page and its rows act on that track
        draw(self.st)
        from capstan_player_ui import layout as L
        r = next(rr for rid, rr in L.hit_regions(self.st) if rid == "plus:play-next")
        self.ctl.press(r[0] + r[2] / 2, r[1] + r[3] / 2)
        self.ctl.release(r[0] + r[2] / 2, r[1] + r[3] / 2)
        self.assertIn(("enqueue", TRACKS[1]["file"], "next"), self.api.calls)
        self.assertEqual(self.st.nav.overlay, "")

    def test_scroll_cancels_the_long_press(self):
        x, y = center(self.st, "track:1")
        self.ctl.press(x, y)
        self.ctl.move(x, y + 60)
        self.assertEqual(self.ctl.long_press_target(), "")
        self.assertEqual(self.ctl.long_press(), "")
        self.assertEqual(self.st.nav.overlay, "")

    def test_back_closes_the_sheet(self):
        x, y = center(self.st, "track:0")
        self.ctl.press(x, y)
        self.ctl.long_press()
        self.ctl.release(x, y)
        self.ctl.lib_back()
        self.assertEqual(self.st.nav.overlay, "")
        self.assertEqual(self.st.nav.screen, SCREEN_ALBUM)

    def test_plus_button_still_means_the_playing_track(self):
        self.st.file = "playing.flac"
        self.st.plus_target = {"file": "x.flac"}
        self.assertEqual(self.st.plus_file, "x.flac")
        self.st.plus_target = None                  # what the player's "+" button sets
        self.assertEqual(self.st.plus_file, "playing.flac")


if __name__ == "__main__":
    unittest.main()
