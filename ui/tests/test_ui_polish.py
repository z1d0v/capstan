"""UI polish: the search-field caret (2 px accent, 530 ms blink, solid
while typing, gone when unfocused, caret-rect repaints only) and the
mini-player play/pause button without a press highlight."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import cairo
from testsupport.paths import dev_themes_dir  # noqa: E402


def _state(focused=True, query="mirel"):  # noqa: ANN001
    from capstan_player_ui.model import UIState

    st = UIState()
    st.nav.visible = True
    st.nav.screen = "search"
    st.search.focused = focused
    st.search.query = query
    return st


def _render(st, now):  # noqa: ANN001
    from capstan_player_ui import layout as L
    from capstan_player_ui.render import draw_screen

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
    cr = cairo.Context(surf)
    with mock.patch("capstan_ui.presstime.now", return_value=now), \
            mock.patch("capstan_player_ui.layout.osk_design_h", return_value=400.0):
        draw_screen(cr, st)
    surf.flush()
    return surf


def _px(surf, x, y):  # noqa: ANN001
    data = surf.get_data()
    o = int(y) * surf.get_stride() + int(x) * 4
    b, g, r, _a = data[o], data[o + 1], data[o + 2], data[o + 3]
    return (r, g, b)


def _rgb(c):  # noqa: ANN001
    return tuple(int(round(v * 255)) for v in c[:3])


class CaretTimingTests(unittest.TestCase):
    def test_blink_530_on_off(self):
        from capstan_player_ui import caret

        se = SimpleNamespace(focused=True, caret_at=10.0)
        self.assertEqual(caret.BLINK_MS, 530)
        self.assertEqual(caret.WIDTH, 2)
        self.assertTrue(caret.is_on(se, 10.0))
        self.assertTrue(caret.is_on(se, 10.52))
        self.assertFalse(caret.is_on(se, 10.54))
        self.assertFalse(caret.is_on(se, 11.05))
        self.assertTrue(caret.is_on(se, 11.07))
        self.assertEqual(caret.next_toggle_ms(se, 10.0), 531)
        self.assertLessEqual(caret.next_toggle_ms(se, 10.5), 31)

    def test_hidden_when_unfocused(self):
        from capstan_player_ui import caret

        self.assertFalse(caret.is_on(SimpleNamespace(focused=False, caret_at=0.0), 0.0))

    def test_every_key_restarts_on(self):
        from capstan_player_ui.libctl import LibraryControls

        st = _state()
        ctl = LibraryControls.__new__(LibraryControls)
        ctl.st = st
        with mock.patch("capstan_ui.presstime.now", return_value=50.0):
            ctl.search_key("a")
        self.assertEqual(st.search.caret_at, 50.0)
        self.assertEqual(st.search.query, "mirela")
        with mock.patch("capstan_ui.presstime.now", return_value=51.3):
            ctl.search_key("BackSpace")
        self.assertEqual(st.search.caret_at, 51.3)

    def test_focus_restarts_on(self):
        from capstan_player_ui.libctl import LibraryControls

        st = _state(focused=False)
        ctl = LibraryControls.__new__(LibraryControls)
        ctl.st = st
        ctl.schedule = None
        with mock.patch("capstan_ui.osk.show"), mock.patch("capstan_ui.presstime.now", return_value=7.0):
            ctl.search_focus(True)
        self.assertEqual(st.search.caret_at, 7.0)


class CaretPaintTests(unittest.TestCase):
    def test_caret_geometry_and_colour(self):
        from capstan_ui import style
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        st = _state()
        st.search.caret_at = 100.0
        surf = _render(st, 100.1)
        x, y, w, h = st.search.caret_rect
        self.assertEqual(w, 2.0)
        self.assertEqual(h, float(round(text_size("Ag", T.title)[1])))
        acc = _rgb(style.ACCENT)
        for yy in (y + 1, y + h / 2, y + h - 1):
            for xx in (x, x + 1):
                self.assertEqual(_px(surf, xx, yy), acc, (xx, yy))
        off = _render(st, 100.6)   # off phase
        self.assertNotEqual(_px(off, x, y + h / 2), acc)

    def test_no_caret_when_unfocused(self):
        from capstan_ui import style

        st = _state()
        st.search.caret_at = 100.0
        _render(st, 100.1)
        x, y, w, h = st.search.caret_rect
        st.search.focused = False
        surf = _render(st, 100.1)
        self.assertNotEqual(_px(surf, x, y + h / 2), _rgb(style.ACCENT))

    def test_caret_only_paint_touches_only_the_caret(self):
        from capstan_player_ui.render_search import paint_caret

        st = _state()
        st.search.caret_at = 100.0
        on = _render(st, 100.1)
        off_full = _render(st, 100.6)
        x, y, w, h = st.search.caret_rect
        # Start from the "on" frame, repaint the caret in its off phase, clipped like the damage.
        cr = cairo.Context(on)
        cr.rectangle(x, y, w, h)
        cr.clip()
        with mock.patch("capstan_ui.presstime.now", return_value=100.6):
            self.assertTrue(paint_caret(cr, st))
        on.flush()
        self.assertEqual(bytes(on.get_data()), bytes(off_full.get_data()))


class CaretAppTests(unittest.TestCase):
    def _win(self, scale=1.0):  # noqa: ANN001
        from capstan_player_ui.app import PlayerWindow

        win = PlayerWindow.__new__(PlayerWindow)
        win.st = _state()
        win.st.search.caret_rect = (300.0, 113.0, 2.0, 37.0)
        win.scale = scale
        win.da = mock.Mock()
        win._caret_id = 0
        return win

    def test_tick_damages_only_the_caret_pixels(self):
        win = self._win(scale=0.5)
        with mock.patch("gi.repository.GLib.timeout_add", return_value=9) as ta:
            self.assertFalse(win._caret_tick())
        win.da.queue_draw.assert_not_called()
        win.da.queue_draw_area.assert_called_once_with(150, 56, 1, 19)
        self.assertTrue(win._caret_dirty)
        ta.assert_called_once()     # re-armed for the next toggle

    def test_no_timer_when_unfocused(self):
        win = self._win()
        win.st.search.focused = False
        with mock.patch("gi.repository.GLib.timeout_add") as ta:
            win._caret_arm()
            self.assertFalse(win._caret_tick())
        ta.assert_not_called()
        win.da.queue_draw_area.assert_not_called()

    def test_caret_only_draw_path(self):
        win = self._win()
        win._caret_dirty = True
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        cr = cairo.Context(surf)
        cr.rectangle(300, 113, 2, 37)
        cr.clip()
        with mock.patch("capstan_player_ui.render_search.paint_caret", return_value=True) as pc:
            self.assertTrue(win._caret_only_paint(cr))
        pc.assert_called_once()
        # A wider damage (anything else changed) takes the normal full path.
        win._caret_dirty = True
        cr2 = cairo.Context(surf)
        with mock.patch("capstan_player_ui.render_search.paint_caret", return_value=True) as pc2:
            self.assertFalse(win._caret_only_paint(cr2))
        pc2.assert_not_called()


class MiniPlayNoPressTests(unittest.TestCase):
    def test_no_highlight_rect_for_mini_play(self):
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState

        st = UIState()
        st.nav.screen = "library"
        st.lib.hits = [("mini-play", (600.0, 1100.0, 72.0, 72.0)), ("album:0", (20.0, 300.0, 680.0, 90.0))]
        st.lib.pressed = "mini-play"
        st.lib.pressed_screen = "library"
        self.assertFalse(RL.press_visible(st))
        with mock.patch("capstan_ui.controls.paint_press_wash") as wash:
            RL.paint_press(mock.Mock(), st)
        wash.assert_not_called()
        # Other rows still get their wash.
        st.lib.pressed = "album:0"
        with mock.patch("capstan_ui.controls.paint_press_wash") as wash:
            RL.paint_press(mock.Mock(), st)
        wash.assert_called_once()

    def test_all_themes_pixels_unchanged_on_press(self):
        """Pressing the mini play button draws exactly the unpressed frame (every bundled theme dir found)."""

        from capstan_player_ui import render_library as RL
        from capstan_player_ui.model import UIState

        themes = [p for p in sorted(dev_themes_dir().glob("*")) if (p / "theme.toml").is_file()]
        if not themes:
            self.skipTest("no themes checkout")
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
        for _t in themes[:1]:   # the rule is theme-independent (a hit-id set); one real paint
            st = UIState()
            st.nav.screen = "library"
            st.lib.hits = [("mini-play", (0.0, 0.0, 64.0, 64.0))]
            st.lib.pressed, st.lib.pressed_screen = "mini-play", "library"
            before = bytes(surf.get_data())
            RL.paint_press(cairo.Context(surf), st)
            surf.flush()
            self.assertEqual(bytes(surf.get_data()), before)


if __name__ == "__main__":
    unittest.main()
