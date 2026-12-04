"""Pressed pad-style buttons fill with the theme accent from touch-down, with a
label that reads on it; a power action (power off, restart, sleep) starts only
after the frame with its gold button was drawn. sysctl.power is always mocked:
no test ever reaches capstan-sys."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import cairo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from testsupport.press import centre, ev, pixel, power_menu, rect_of  # noqa: E402
from testsupport.paths import dev_theme, dev_themes_dir  # noqa: E402

THEMES = ROOT / "tests" / "fixtures" / "themes"


def _themes():
    from capstan_ui import theme

    out = [None]   # the theme already active (default)
    for name in ("midnight-gold", "tokyo-night"):
        if (THEMES / name).is_dir():
            out.append(THEMES / name)
    return out, theme


def _near(a, b, tol=2.5 / 255) -> bool:  # noqa: ANN001
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class NoRealPower(unittest.TestCase):
    """Every test replaces sysctl.power and sys_request; a real call fails the test."""

    def setUp(self) -> None:
        from capstan_shell import sysctl

        self.power_calls: list = []
        p1 = mock.patch.object(sysctl, "power", side_effect=lambda *a, **k: self.power_calls.append((a, k)) or {"ok": True})
        p2 = mock.patch.object(sysctl, "sys_request", side_effect=AssertionError("real capstan-sys request"))
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)


class PressColourTests(NoRealPower):
    def _each_theme(self, fn):  # noqa: ANN001
        from capstan_ui import style
        from capstan_player_ui.render import _retheme

        roots, theme = _themes()
        try:
            for root in roots:
                if root is not None:
                    style.retheme(theme.reload(root))
                    _retheme()
                with self.subTest(theme=str(root)):
                    fn(theme.current())
        finally:
            style.retheme(theme.reload())
            _retheme()

    def test_pressed_fill_is_the_theme_accent_and_the_label_reads(self):
        from capstan_ui.controls import PRESS_INK_MIN, draw_action_button, press_fill, press_ink
        from capstan_ui.covercolor import contrast

        def check(th):  # noqa: ANN001
            acc = tuple(th.color("accent"))[:3]
            self.assertEqual(tuple(press_fill())[:3], acc)
            self.assertGreaterEqual(contrast(tuple(press_ink())[:3], acc), PRESS_INK_MIN)
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 140)
            cr = cairo.Context(s)
            draw_action_button(cr, (10, 10, 280, 120), "power off", accent=True, pressed=True)
            s.flush()
            self.assertTrue(_near(pixel(s, 30, 30), acc))      # pad fill = accent
        self._each_theme(check)

    def test_power_menu_press_paints_accent_from_touch_down(self):
        def check(th):  # noqa: ANN001
            acc = tuple(th.color("accent"))[:3]
            for confirm, rid in ((None, "power:poweroff"), (None, "power:sleep"), ("poweroff", "confirm:ok"),
                                 ("restart", "confirm:cancel")):
                win, calls = power_menu(confirm)
                r = rect_of(win, rid)
                idle = win.da.paint()
                win._on_press_down(None, ev(*centre(r)))
                pressed = win.da.paint()
                corner = (r[0] + 18, r[1] + 8)   # inside the pad, away from the label
                self.assertFalse(_near(pixel(idle, *corner), acc), rid)
                self.assertTrue(_near(pixel(pressed, *corner), acc), rid)
                self.assertEqual(self.power_calls, [])
                self.assertEqual(calls, [])
        self._each_theme(check)

    def test_slide_off_cancels_and_chips_take_the_gold_fill(self):
        from capstan_shell import shade

        win, _calls = power_menu()
        r = rect_of(win, "power:restart")
        win._on_press_down(None, ev(*centre(r)))
        win._on_press_motion(None, ev(r[0] + r[2] / 2, r[1] - 60))
        self.assertIsNone(win._press_rect)
        m = shade.ShadeModel()
        # qs-button: chips are pads now and take the gold fill too (no light wash)
        self.assertEqual(shade.pressed_button_spec(m, "gain:high"), ("high", False))
        self.assertEqual(shade.pressed_button_spec(m, "timeout:30"), ("30s", False))
        self.assertEqual(shade.pressed_button_spec(m, "settings"), ("settings", False))


class PowerDispatchTests(NoRealPower):
    def test_highlight_is_painted_before_the_action_is_dispatched(self):
        from capstan_ui import theme
        acc = tuple(theme.current().color("accent"))[:3]
        win, calls = power_menu("poweroff")
        r = rect_of(win, "confirm:ok")
        win._on_press_down(None, ev(*centre(r)))
        win.da.paint()
        win._release_wash(None, ev(*centre(r)))
        self.assertEqual(calls, [])                         # not yet: the frame comes first
        self.assertIsNotNone(win._press_rect)               # still pressed on release
        win._glib.run_due(40)                # nothing armed before the draw but the fallback
        self.assertEqual(calls, [])
        frame = win.da.paint()                              # GTK draws the highlighted frame
        self.assertTrue(_near(pixel(frame, r[0] + 18, r[1] + 8), acc))
        win._glib.run_due(40)
        self.assertEqual(calls, [("tap", "confirm:ok")])    # then the action starts
        self.assertEqual(len(win.da.frames), 2)
        win._glib.run_due(1000)                             # the fallback timer does not start it twice
        self.assertEqual(calls, [("tap", "confirm:ok")])

    def test_taps_while_the_action_is_pending_are_ignored(self):
        win, calls = power_menu("poweroff")
        r = rect_of(win, "confirm:ok")
        c = rect_of(win, "confirm:cancel")
        win._on_press_down(None, ev(*centre(r)))
        win._release_wash(None, ev(*centre(r)))
        win._on_press_down(None, ev(*centre(c)))            # cancel tapped before the frame
        win._release_wash(None, ev(*centre(c)))
        self.assertEqual(win._press_rect, r)                # the gold button stays
        win.da.paint()
        win._glib.run_due(1000)
        self.assertEqual(calls, [("tap", "confirm:ok")])

    def test_fallback_dispatches_if_no_frame_is_drawn(self):
        win, calls = power_menu("restart")
        r = rect_of(win, "confirm:ok")
        win._on_press_down(None, ev(*centre(r)))
        win._release_wash(None, ev(*centre(r)))
        win._glib.run_due(1000)
        self.assertEqual(calls, [("tap", "confirm:ok")])

    def test_first_step_buttons_and_cancel_are_not_deferred(self):
        for confirm, rid in ((None, "power:poweroff"), ("sleep", "confirm:cancel")):
            win, calls = power_menu(confirm)
            r = rect_of(win, rid)
            win._on_press_down(None, ev(*centre(r)))
            with mock.patch.object(type(win), "_on_release", lambda self, w, e: calls.append(("release",)) or True):
                win._release_wash(None, ev(*centre(r)))
            self.assertEqual(calls, [("release",)])
            self.assertIsNone(win._press_rect)

    def test_app_starts_power_once_with_the_menu_unchanged_then_closes(self):
        from capstan_shell import chrome, shade
        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        redraws: list = []
        app.power = mock.Mock(open=True, model=shade.ShadeModel(confirm="poweroff"))
        app.power.redraw = lambda m=None: redraws.append(m)
        app.close_power_menu = mock.Mock()
        app._arm_power_timeout = mock.Mock()
        app.handle_power_tap("confirm:ok")
        self.assertEqual(len(self.power_calls), 1)
        self.assertEqual(self.power_calls[0], (("poweroff",), {"confirm": True}))
        self.assertEqual(redraws, [])                       # the gold confirm button is not repainted away first
        app.close_power_menu.assert_called_once()

    def test_shade_confirm_press_is_gold_and_deferred(self):
        from types import SimpleNamespace

        from capstan_shell import chrome, shade
        from testsupport.press import FakeDA, FakeGLib

        win = chrome.ShadeWindow.__new__(chrome.ShadeWindow)
        win.scale, win.logical_w, win.logical_h = 1.0, 720, 1280
        win.model = shade.ShadeModel(confirm="poweroff")
        win.bar = chrome.BarState()
        win._glib, win._dispatch = FakeGLib(), chrome._DrawThenDispatch()
        win._press_rid = win._press_rect = None
        win._drag_brightness, win._edge_kind = False, None
        win.open = True
        win.frames = None
        win.pull = SimpleNamespace(sheet=SimpleNamespace(p=1.0, active=False))
        win.swipe = SimpleNamespace(start=lambda *a: None, move=lambda *a: None, end=lambda: None, active=False)
        win.pull_event = lambda *a: False
        calls: list = []
        win.app = SimpleNamespace(note_activity=lambda: None, handle_shade_tap=lambda rid: calls.append(rid))
        win.da = FakeDA(win)
        r = next(rr for h, rr in shade.layout_shade(win.model).hits if h == "confirm:ok")
        with mock.patch.object(shade, "paint_shade_frame", return_value=False, create=True):
            win._on_press(None, ev(*centre(r)))
            win._on_release(None, ev(*centre(r)))
            self.assertEqual(calls, [])
            self.assertEqual(win._press_rid, "confirm:ok")
            frame = win.da.paint()
            from capstan_ui import theme
            self.assertTrue(_near(pixel(frame, r[0] + 18, r[1] + 8), tuple(theme.current().color("accent"))[:3]))
            win._glib.run_due(40)
        self.assertEqual(calls, ["confirm:ok"])
        self.assertEqual(self.power_calls, [])


class SettingsActionPadTests(unittest.TestCase):
    def test_action_pad_turns_gold_while_pressed_in_pad_themes(self):
        from types import SimpleNamespace

        from capstan_settings import app as sapp
        from capstan_settings import layout as L
        from capstan_settings.model import Row
        from capstan_ui import style, theme
        from capstan_ui.controls import uses_pads
        from capstan_player_ui.render import _retheme

        root = next((r for r in (dev_theme("midnight-gold"), THEMES / "midnight-gold")
                     if (r / "theme.toml").is_file() and "pads" in (r / "theme.toml").read_text()), None)
        if root is None:
            self.skipTest("no pad theme available")
        try:
            style.retheme(theme.reload(root))
            _retheme()
            self.assertTrue(uses_pads())
            acc = tuple(theme.current().color("accent"))[:3]
            rows = [Row(id="reset", label="reset library", kind="action")]
            win = sapp.SettingsWindow.__new__(sapp.SettingsWindow)
            win.st = SimpleNamespace(rows=lambda page=None: rows, page_scroll=0.0)
            (_row, box), = L.row_boxes(rows)
            win._press_rid, win._press_rect = "action:reset", box
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            self.assertTrue(win._paint_pressed_pad(cairo.Context(s)))
            s.flush()
            self.assertTrue(_near(pixel(s, box[0] + 18, box[1] + 8), acc))
            win._press_rid = "nav:display"
            self.assertFalse(win._paint_pressed_pad(cairo.Context(s)))   # other rows keep the wash
        finally:
            style.retheme(theme.reload())
            _retheme()


class EveryInstalledThemeTests(unittest.TestCase):
    """Label on the gold press fill reads in every shipped theme (when the theme tree is present)."""

    def test_press_ink_contrast(self):
        from capstan_ui import style, theme
        from capstan_ui.controls import PRESS_INK_MIN, press_fill, press_ink
        from capstan_ui.covercolor import contrast
        from capstan_player_ui.render import _retheme

        base = dev_themes_dir()
        names = sorted(d.name for d in base.iterdir() if (d / "colors.toml").is_file()) if base.is_dir() else []
        if not names:
            self.skipTest("theme tree not present")
        try:
            for name in names:
                for mode in ("dark", "bright"):
                    with self.subTest(theme=name, mode=mode), mock.patch.dict("os.environ", {"CAPSTAN_THEME_MODE": mode}):
                        style.retheme(theme.reload(base / name))
                        _retheme()
                        f = tuple(press_fill())[:3]
                        self.assertEqual(f, tuple(theme.current().color("accent"))[:3])
                        self.assertGreaterEqual(contrast(tuple(press_ink())[:3], f), PRESS_INK_MIN)
        finally:
            style.retheme(theme.reload())
            _retheme()


class UsbOkPressTests(unittest.TestCase):
    def test_ok_press_adds_a_ring_and_keeps_the_label(self):
        from capstan_shell import chrome
        from capstan_shell.usb_warning import ok_rect
        from testsupport.press import FakeDA

        win = chrome.UsbWarningWindow.__new__(chrome.UsbWarningWindow)
        win.scale, win.logical_w, win.logical_h = 1.0, 720, 1280
        win.device, win.open, win._press_rect = "DAC", True, None
        win.da = FakeDA(win)
        r = ok_rect(720.0, 1280.0)
        idle = win.da.paint()
        win._on_press_down(None, ev(*centre(r)))
        pressed = win.da.paint()
        self.assertNotEqual(pixel(idle, r[0] - 3.5, r[1] + r[3] / 2), pixel(pressed, r[0] - 3.5, r[1] + r[3] / 2))
        self.assertEqual(pixel(idle, *centre(r)), pixel(pressed, *centre(r)))


if __name__ == "__main__":
    unittest.main()
