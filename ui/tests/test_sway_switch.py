"""Sway switch at scale 2: capstan-compositor helper wrapper, swipe-to-home
hide, show re-fullscreens, fallback panel scale, OSD fit, OSK height."""
from __future__ import annotations

import os
import tempfile
import textwrap
import unittest
from unittest import mock

from capstan_ui import compositor

FAKE = textwrap.dedent('''
    CALLS = []
    WINDOWS = {"7": {"id": "7", "app_id": "org.example.App", "workspace": "1", "fullscreen": True, "hidden": False}}
    FOCUSED = ["7"]

    class Backend:
        name = "sway"
        def hide(self, wid):
            CALLS.append(("hide", wid)); return True
        def show(self, wid):
            CALLS.append(("show", wid)); return True
        def command(self, cmd):
            CALLS.append(("command", cmd)); return True
        def reload(self):
            CALLS.append(("reload",)); return True
        def outputs(self):
            return []

    def connect():
        return Backend()

    def find_window(b, focused=False, win_id=None, app_id=None):
        if focused:
            return WINDOWS.get(FOCUSED[0]) if FOCUSED else None
        if win_id is not None:
            return WINDOWS.get(str(win_id))
        return next((w for w in WINDOWS.values() if w["app_id"] == app_id), None)
''')


class HelperCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile("w", suffix="-capstan-compositor", delete=False)
        self.tmp.write(FAKE)
        self.tmp.close()
        self.env = mock.patch.dict(os.environ, {"CAPSTAN_COMPOSITOR_PY": self.tmp.name, "CAPSTAN_COMPOSITOR": "sway"})
        self.env.start()
        compositor._reset_helper()
        self.cc = compositor.helper()

    def tearDown(self):
        self.env.stop()
        compositor._reset_helper()
        os.unlink(self.tmp.name)


class TestHelperWrapper(HelperCase):
    def test_loads_helper(self):
        self.assertIsNotNone(self.cc)
        self.assertIs(compositor.helper(), self.cc)

    def test_missing_helper_is_none(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_COMPOSITOR_PY": "/nonexistent/capstan-compositor"}):
            compositor._reset_helper()
            self.assertIsNone(compositor.helper())

    def test_hide_unregistered_uses_helper(self):
        ok, w = compositor.hide_focused(lambda app_id: False)
        self.assertTrue(ok)
        self.assertEqual(w["app_id"], "org.example.App")
        self.assertIn(("hide", "7"), self.cc.CALLS)

    def test_hide_registered_skips_helper_hide(self):
        seen = []
        ok, _w = compositor.hide_focused(lambda app_id: seen.append(app_id) or True)
        self.assertTrue(ok)
        self.assertEqual(seen, ["org.example.App"])
        self.assertNotIn(("hide", "7"), self.cc.CALLS)

    def test_hide_nothing_focused(self):
        self.cc.FOCUSED.clear()
        try:
            self.assertEqual(compositor.hide_focused(), (False, None))
        finally:
            self.cc.FOCUSED.append("7")

    def test_show_refullscreens(self):
        self.assertTrue(compositor.show(win_id=7))
        self.assertIn(("show", "7"), self.cc.CALLS)
        self.assertIn(("command", "[con_id=7] floating disable, fullscreen enable"), self.cc.CALLS)

    def test_reload_prefers_helper(self):
        compositor.reload().join(2)
        self.assertIn(("reload",), self.cc.CALLS)

    def test_home_swipe_hides_through_helper(self):
        from capstan_shell import home

        with mock.patch.object(home, "_hyprctl_runner", None), \
                mock.patch.object(home, "_session_call", return_value=True) as call:
            self.assertTrue(home.hide_focused_app())
            call.assert_not_called()
            self.assertIn(("hide", "7"), self.cc.CALLS)
        with mock.patch.object(home, "_hyprctl_runner", None), \
                mock.patch.dict(home._REGISTRY, clear=False), \
                mock.patch.object(home, "_session_call", return_value=True) as call:
            home.register_app("org.example.App", "org.example.App", "/org/example/App", "org.example.App")
            self.cc.CALLS.clear()
            self.assertTrue(home.hide_focused_app())
            call.assert_called_once()
            self.assertNotIn(("hide", "7"), self.cc.CALLS)


class TestFallbackShow(unittest.TestCase):
    def test_show_args_unfloat_and_fullscreen(self):
        self.assertEqual(compositor.show_args(12, k="sway"),
                         ["[con_id=12]", "scratchpad", "show,", "floating", "disable,", "fullscreen", "enable"])
        self.assertIsNone(compositor.show_args(12, k="hyprland"))

    def test_show_without_helper_runs_swaymsg(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_COMPOSITOR_PY": "/nonexistent/x", "CAPSTAN_COMPOSITOR": "sway"}):
            compositor._reset_helper()
            try:
                with mock.patch.object(compositor, "run", return_value=("", "", 0)) as run:
                    self.assertTrue(compositor.show(win_id=5))
                    self.assertEqual(run.call_args.args[0], "[con_id=5]")
                    self.assertIn("fullscreen", run.call_args.args)
            finally:
                compositor._reset_helper()


class TestScale2Geometry(unittest.TestCase):
    def test_fallback_panel_is_scale_2(self):
        from capstan_ui import theme

        self.assertEqual(theme.FALLBACK_PANEL["compositor_scale"], 2.0)

    def test_osd_fits_panel_with_margins(self):
        from capstan_shell import osd as O

        look = O.read_look()
        views = [O.OsdView(k) for k in ("volume", "muted", "hold", "balanced", "gain", "next")]
        for lw, lh, s in ((360, 640, 0.5), (360, 640, 1.0), (450, 800, 0.625), (200, 300, 1.0)):
            for v in views:
                left, bottom, w, h = O.layer_geometry(lw, lh, s, v, look)
                top = lh - bottom - h
                m = O.OSD_MARGIN * O.osd_scale(lw, lh, s, v, look) / s * s
                with self.subTest(size=(lw, lh, s), kind=v.kind):
                    self.assertGreaterEqual(left, 0)
                    self.assertGreaterEqual(top, 0)
                    self.assertLessEqual(left + w, lw)
                    self.assertLessEqual(top + h, lh)
                    if not O.is_volume_hud(v):
                        self.assertGreaterEqual(min(left, lw - left - w) + 1, m - 1)
        v = O.OsdView("balanced")
        self.assertAlmostEqual(O.osd_scale(360, 640, 0.5, v, look), 0.5)

    def test_osk_height_design_px(self):
        from capstan_player_ui import layout

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPSTAN_OSK_HEIGHT", None)
            self.assertEqual(layout.osk_design_h(0.5), 416)
            os.environ["CAPSTAN_OSK_HEIGHT"] = "208"
            self.assertEqual(round(layout.osk_design_h(0.5)), 416)


if __name__ == "__main__":
    unittest.main()
