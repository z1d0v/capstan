"""Touch-down highlight on list rows (album/playlist tracks, search rows)."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui import render_library as RL  # noqa: E402
from capstan_player_ui.gestures import TAP_SLOP, Controller  # noqa: E402
from capstan_player_ui.libctl import PRESS_SLOP  # noqa: E402
from capstan_player_ui.render import draw_screen  # noqa: E402
from testsupport.listcache import state  # noqa: E402


class Api:
    def __init__(self):
        self.calls = []

    def album(self, *a):
        return {}

    def __getattr__(self, name):
        def call(*a):
            self.calls.append((name,) + a)
            return "ok"
        return call


def draw(st, p=1.0):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, int(L.W * p), int(L.H * p))
    cr = cairo.Context(s)
    cr.scale(p, p)
    draw_screen(cr, st)
    return cr, s


def rect_of(st, rid):
    return next(r for h, r in st.lib.hits if h == rid)


def centre(r):
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def pixels(s, r):
    s.flush()
    x, y, w, h = (int(v) for v in r)
    buf, stride = s.get_data(), s.get_stride()
    return b"".join(bytes(buf[(y + j) * stride + x * 4:(y + j) * stride + (x + w) * 4]) for j in range(h))


class RowPressTests(unittest.TestCase):
    def setUp(self):
        self.st = state("album")
        draw(self.st)
        self.ctl = Controller(self.st, Api())

    def row(self, k=5):
        return rect_of(self.st, f"track:{k}")

    def test_slop_constants_match(self):
        self.assertEqual(PRESS_SLOP, TAP_SLOP)

    def test_touch_down_highlights_before_anything_plays(self):
        x, y = centre(self.row())
        self.assertNotEqual(self.st.file, "t5.flac")
        self.ctl.press(x, y)
        self.assertEqual(self.st.lib.pressed, "track:5")
        self.assertTrue(RL.press_visible(self.st))

    def test_wash_is_painted_on_the_row_only(self):
        r = self.row()
        cr, before = draw(self.st)
        base = pixels(before, r)
        other = pixels(before, self.row(7))
        self.ctl.press(*centre(r))
        cr, s = draw(self.st)
        RL.paint_press(cr, self.st)
        self.assertNotEqual(pixels(s, r), base)
        self.assertEqual(pixels(s, self.row(7)), other)

    def test_cancels_when_it_becomes_a_scroll(self):
        x, y = centre(self.row())
        self.ctl.press(x, y)
        self.ctl.move(x, y + PRESS_SLOP / 2)
        self.assertEqual(self.st.lib.pressed, "track:5")  # still inside the slop
        self.ctl.move(x, y + PRESS_SLOP + 6)
        self.assertEqual(self.st.lib.pressed, "")
        self.ctl.release(x, y + PRESS_SLOP + 6)
        self.assertEqual(self.st.lib.pressed, "")

    def test_cancels_when_the_finger_leaves_the_row(self):
        r = self.row()
        x, y = r[0] + 20, r[1] + r[3] - 2
        self.ctl.press(x, y)
        self.ctl.move(x, y + 5)  # inside the slop but on the next row
        self.assertEqual(self.st.lib.pressed, "")

    def test_cancelled_touch_clears(self):
        self.ctl.press(*centre(self.row()))
        self.ctl.cancel()
        self.assertEqual(self.st.lib.pressed, "")

    def test_tap_keeps_wash_until_track_is_playing_then_hands_off(self):
        x, y = centre(self.row())
        self.ctl.press(x, y)
        self.assertEqual(self.ctl.release(x, y), "play-track")
        self.assertEqual(self.st.lib.press_file, "t5.flac")
        self.assertTrue(RL.press_visible(self.st))
        self.st.file = "t5.flac"  # now-playing mark takes over
        self.assertFalse(RL.press_visible(self.st))

    def test_handoff_times_out(self):
        x, y = centre(self.row())
        self.ctl.press(x, y)
        self.ctl.release(x, y)
        self.assertFalse(RL.press_visible(self.st, now=time.monotonic() + 60))

    def test_next_press_replaces_handoff(self):
        x, y = centre(self.row())
        self.ctl.press(x, y)
        self.ctl.release(x, y)
        self.ctl.press(*centre(self.row(6)))
        self.assertEqual(self.st.lib.pressed, "track:6")
        self.assertEqual(self.st.lib.press_file, "")

    def test_touch_that_stops_a_fling_is_not_a_press(self):
        x, y = centre(self.row())
        self.ctl._press_was_fling = True
        self.ctl._begin_press(x, y)
        self.assertEqual(self.st.lib.pressed, "")

    def test_unplayable_track_highlights_but_does_not_hand_off(self):
        self.st.lib.album["tracks_list"][5]["playable"] = False
        x, y = centre(self.row())
        self.ctl.press(x, y)
        self.assertEqual(self.st.lib.pressed, "track:5")
        self.ctl.release(x, y)
        self.assertEqual(self.st.lib.pressed, "")

    def test_playlist_and_search_rows_press_too(self):
        for kind, rid in (("playlist", "pl-track:3"), ("search", "s-track:10")):
            st = state(kind)
            draw(st)
            ctl = Controller(st, Api())
            ctl.press(*centre(rect_of(st, rid)))
            self.assertEqual(st.lib.pressed, rid, kind)

    def test_buttons_press_on_touch_down(self):
        self.ctl.press(*centre(rect_of(self.st, "bar-play")))
        self.assertEqual(self.st.lib.pressed, "bar-play")
        self.ctl.cancel()

    def test_dock_tab_presses_on_a_library_screen(self):
        name, r = L.dock_tab_rects()[0]
        self.ctl.press(*centre(r))
        self.assertEqual(self.st.lib.pressed, f"dock:{name}")
        self.assertEqual(self.st.lib.pressed_rect, r)
        cr, s = draw(self.st)
        before = pixels(s, r)
        RL.paint_press(cr, self.st)
        self.assertNotEqual(pixels(s, r), before)

    def test_sliders_and_seek_do_not_press(self):
        from capstan_player_ui.render_library import pressable
        for rid in ("seek", "rail", "band:3", "sheet", "box"):
            self.assertFalse(pressable(rid), rid)

    def test_player_transport_presses(self):
        from capstan_player_ui.model import UIState
        st = UIState()
        ctl = Controller(st, Api())
        for rid in ("playpause", "prev", "next"):
            r = next(r for h, r in L.hit_regions(st) if h == rid)
            ctl.press(*centre(r))
            self.assertEqual(st.lib.pressed, rid)
            self.assertEqual(st.lib.pressed_rect, r)
            ctl.cancel()
            self.assertEqual(st.lib.pressed, "")

    def test_pressed_screen_change_hides_wash(self):
        self.ctl.press(*centre(self.row()))
        self.st.nav.screen = "library"
        self.assertFalse(RL.press_visible(self.st))

    def test_press_paint_is_cheap(self):
        r = self.row()
        self.ctl.press(*centre(r))
        cr, _ = draw(self.st)
        t = time.perf_counter()
        for _ in range(20):
            RL.paint_press(cr, self.st)
        self.assertLess((time.perf_counter() - t) / 20, 0.005)


class SharedWashTests(unittest.TestCase):
    def test_shared_wash_paints_theme_accent_inside_rect_only(self):
        from capstan_ui.controls import paint_press_wash
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, 200, 100)
        cr = cairo.Context(s)
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        paint_press_wash(cr, (20, 20, 100, 50))
        black = b'\x00\x00\x00\xff' * 100
        self.assertNotEqual(pixels(s, (40, 30, 10, 10)), black)
        self.assertEqual(pixels(s, (150, 30, 10, 10)), black)

    def test_shade_hits_expose_rects_for_the_wash(self):
        from capstan_shell import shade
        lay = shade.layout_shade(shade.ShadeModel())
        taps = [h for h, _ in lay.hits if h not in ("brightness", "panel", "scrim")]
        self.assertTrue(taps)


class ModalPressTests(unittest.TestCase):
    def test_power_menu_button_hit_rects_are_the_drawn_buttons(self):
        from capstan_shell import shade
        for confirm in (None, "poweroff"):
            m = shade.ShadeModel(confirm=confirm)
            lay = shade.layout_power_menu(m)
            btns = [r for h, r in lay.hits if h not in ("panel", "scrim")]
            self.assertTrue(btns)
            px, py, pw, ph = lay.panel
            for x, y, w, h in btns:
                self.assertTrue(px <= x and x + w <= px + pw and py <= y and y + h <= py + ph)
                self.assertEqual(h, shade._power_btn_h())

    def test_chrome_windows_use_the_shared_wash(self):
        from capstan_shell import chrome
        for cls in (chrome.PowerMenuWindow, chrome.UsbWarningWindow):
            self.assertTrue(issubclass(cls, chrome._PressWashMixin))
        from unittest import mock

        from capstan_ui import controls
        win = chrome._PressWashMixin()
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64))
        with mock.patch.object(controls, "paint_press_wash") as wash:
            win._paint_press(cr)
            wash.assert_not_called()
            win._press_rect = (4.0, 4.0, 40.0, 20.0)
            win._paint_press(cr)
        wash.assert_called_once_with(cr, (4.0, 4.0, 40.0, 20.0))


if __name__ == "__main__":
    unittest.main()
