"""Sway at output scale 2 (360x640 logical, 720x1280 buffer) and 1.6 (450x800):
the scale rule, nothing overflowing the right edge, opaque regions, and
crisp list tiles at both pixel scales."""
from __future__ import annotations

import inspect
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "preview"))

import cairo  # noqa: E402
import numpy as np  # noqa: E402

try:  # preview env: theme, temp state, no OSK; the public tree ships no preview/
    import render_scale2 as S2  # noqa: E402
except ImportError:
    S2 = None
from capstan_ui import opaque, style, uiscale  # noqa: E402

SCALES = {  # output scale -> (logical size, app transform)
    "2": ((360, 640), 0.5),
    "1.6": ((450, 800), 0.625),
}


class StaleTheme:
    """current/metrics.json as capstan-theme writes it under sway today (it only
    knows hyprctl, so it falls back to 1.6)."""

    panel = {"width": 720, "height": 1280, "width_logical": 450, "height_logical": 800}

    def ui_scale(self, design_width=720):
        return 450 / design_width


class ScaleRuleTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.pop(k, None) for k in ("CAPSTAN_UI_SCALE", "AM2_UI_SCALE")}
        self._p = mock.patch.object(uiscale, "_theme", lambda: StaleTheme())
        self._p.start()

    def tearDown(self):
        self._p.stop()
        for k, v in self._env.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def test_monitor_logical_width_beats_stale_metrics(self):
        self.assertAlmostEqual(uiscale.design_scale(360), 0.5)
        self.assertAlmostEqual(uiscale.design_scale(450), 0.625)
        self.assertEqual(uiscale.logical_size(360, 640), (360, 640, 0.5))
        self.assertEqual(uiscale.logical_size(450, 800), (450, 800, 0.625))

    def test_framebuffer_report_and_unknown_use_metrics(self):
        self.assertAlmostEqual(uiscale.design_scale(720), 0.625)  # 720 = panel px, not logical
        self.assertAlmostEqual(uiscale.design_scale(None), 0.625)
        self.assertEqual(uiscale.logical_size(None, None), (450, 800, 0.625))

    def test_allocation_corrects_a_wrong_guess(self):
        self.assertAlmostEqual(uiscale.from_allocation(360, 0.625), 0.5)
        self.assertAlmostEqual(uiscale.from_allocation(0, 0.625), 0.625)

    def test_override_wins(self):
        os.environ["CAPSTAN_UI_SCALE"] = "0.4"
        self.assertEqual(uiscale.design_scale(360), 0.4)
        self.assertEqual(uiscale.from_allocation(360, 0.5), 0.4)

    def test_every_app_uses_the_rule(self):
        from capstan_settings.app import ui_scale as settings_scale
        from capstan_shell.display import logical_screen, ui_scale as shell_scale
        from capstan_player_ui.app import ui_scale as player_scale
        from capstan_widgets.app import layout_scale

        for fn in (player_scale, settings_scale, shell_scale, layout_scale):
            with self.subTest(fn=fn.__module__):
                self.assertAlmostEqual(fn(360), 0.5)
                self.assertAlmostEqual(fn(450), 0.625)
        self.assertEqual(logical_screen(360, 640)[:2], (360, 640))

    def test_bar_height_follows_scale(self):
        from capstan_shell.statusbar import exclusive_zone_px

        self.assertEqual(exclusive_zone_px(0.5), 30)
        self.assertEqual(exclusive_zone_px(0.625), 38)


class _Scenes:
    _idx = None
    _td = None
    scenes: dict = {}

    @classmethod
    def get(cls):
        if S2 is None:
            raise unittest.SkipTest("needs preview/render_scale2.py (dev tree only)")
        if not cls.scenes:
            import tempfile

            from capstan_ui.header import set_status_override

            set_status_override("12:54", "80%")
            # render_search points CAPSTAN_THEME_DIR at the preview theme when it
            # is imported, but discovery imports every module first and an
            # earlier test may have restored the env since (unset: the built-in
            # keys, which are modern's from 0.8.0, no longer a copy of
            # midnight-gold). Theme from the preview env now, as a fresh
            # preview process would.
            from capstan_ui import theme as _theme
            from capstan_player_ui import layout as _L, render as _R
            if S2.RS._tdir is not None:
                os.environ["CAPSTAN_THEMES_DIR"] = str(S2.RS._tdir)
                os.environ["CAPSTAN_THEME_DIR"] = str(S2.RS._tdir / S2.RS.THEME)
            style.retheme(_theme.reload())
            _R._retheme()
            if hasattr(_L, "_apply_dock_geometry"):
                _L._apply_dock_geometry()
            cls._td = tempfile.TemporaryDirectory()
            cls._idx = S2.RS.build_index(Path(cls._td.name))
            cls.scenes = S2.scenes(cls._idx)
        return cls.scenes


def _shell_surfaces():
    from capstan_shell.aod import AodState, draw_aod
    from capstan_shell.lockscreen import LockState, draw_lock_screen
    from capstan_shell.statusbar import BAR_H
    from capstan_widgets.data import NowPlaying
    from capstan_widgets.app import tile_is_opaque
    from capstan_widgets.draw import draw_home_window, home_windows

    np_ = NowPlaying(playing=True, title="So Warm", artist="Mirel Davanzo", album="Kiln of Blue",
                     position_s=10, duration_s=500)
    _x, ny, nw, nh = home_windows()["nowplaying"]
    _x, sy, sw, sh = home_windows()["sources"]
    return {
        # name: (design w, design h, draw, fully opaque?, rounded corner in design px)
        "bar": (720, BAR_H, None, True, 0),  # drawn by the window's own paint (draw_bar_window)
        "lock": (720, 1280, lambda cr: draw_lock_screen(cr, LockState()), True, 0),
        "aod": (720, 1280, lambda cr: draw_aod(cr, AodState()), True, 0),
        # the 0.8.0 home windows (full width, square corners)
        "home-nowplaying": (nw, nh, lambda cr: draw_home_window(cr, "nowplaying", top=ny, np=np_),
                            tile_is_opaque("nowplaying"), 0),
        "home-sources": (sw, sh, lambda cr: draw_home_window(cr, "sources", top=sy, np=np_),
                         tile_is_opaque("sources"), 0),
    }


def _window(dw, dh, k, draw):
    """A layer surface sized like the real window (design x k logical, buffer x2).
    draw=None: the status bar window, painted exactly as BarWindow does."""
    from capstan_shell.chrome import draw_bar_window
    from capstan_shell.statusbar import BarState

    lw, lh = round(dw * k), round(dh * k)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, lw * 2, lh * 2)
    surf.set_device_scale(2, 2)
    cr = cairo.Context(surf)
    if draw is None:
        draw_bar_window(cr, k, BarState(clock="12:54", battery=80, route="se"))
    else:
        cr.scale(k, k)
        draw(cr)
    surf.flush()
    a = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(lh * 2, surf.get_stride() // 4, 4)
    return lw, lh, a[:, : lw * 2, 3]


class NoOverflowTests(unittest.TestCase):
    def test_full_screen_pages_at_both_scales(self):
        for out_scale, (logical, k) in SCALES.items():
            for name, draw in _Scenes.get().items():
                with self.subTest(scale=out_scale, page=name):
                    r = S2.check(name, draw, k, logical)
                    self.assertTrue(r["ok"], {k_: v for k_, v in r.items() if k_ != "surface"})

    def test_stale_scale_is_caught(self):
        scene = _Scenes.get()["library"]
        r = S2.check("library", scene, 0.625, (360, 640))
        self.assertFalse(r["ok"])  # what the old code drew under sway: cut off on the right

    def test_shell_surfaces_fit_their_window(self):
        """Ink stays inside each window at both scales: the right-most inked buffer
        column, in design px, matches the 1:1 render."""
        for out_scale, (_logical, k) in SCALES.items():
            for name, (dw, dh, draw, _o, _c) in _shell_surfaces().items():
                with self.subTest(scale=out_scale, surface=name):
                    lw, _lh, alpha = _window(dw, dh, k, draw)
                    _w1, _h1, ref = _window(dw, dh, 0.5, draw)  # 1:1 at scale 2
                    cols = np.where((alpha > 0).any(axis=0))[0]
                    rcols = np.where((ref > 0).any(axis=0))[0]
                    p = 2 * k
                    self.assertLessEqual(cols[-1], lw * 2 - 1)
                    self.assertLessEqual(abs(cols[-1] / p - rcols[-1]), 2.0 + 1 / p)


class OpaqueRegionTests(unittest.TestCase):
    def test_rects(self):
        self.assertEqual(opaque.rects(100, 50), [(0, 0, 100, 50)])
        self.assertEqual(opaque.rects(100, 50, 8), [(8, 0, 84, 8), (0, 8, 100, 34), (8, 42, 84, 8)])
        self.assertEqual(opaque.rects(100, 50, 7.2), opaque.rects(100, 50, 8))  # rounded up
        self.assertEqual(opaque.rects(10, 10, 5), [])
        self.assertEqual(opaque.rects(0, 10), [])

    def test_solid(self):
        self.assertTrue(opaque.solid((0, 0, 0), (1, 1, 1, 1.0)))
        self.assertFalse(opaque.solid((0, 0, 0, 0.5)))
        self.assertFalse(opaque.solid(None))

    def test_env_off_switch(self):
        for v, want in (("0", False), ("off", False), ("false", False), ("1", True), ("", True)):
            with mock.patch.dict(os.environ, {"CAPSTAN_UI_OPAQUE": v}):
                self.assertEqual(opaque.enabled(), want, v)

    def _fake(self, w=360, h=640):
        gw = mock.Mock()
        win = mock.Mock()
        win.get_window.return_value = gw
        win.get_allocated_width.return_value = w
        win.get_allocated_height.return_value = h
        return win, gw

    def test_apply_sets_and_clears(self):
        win, gw = self._fake()
        with mock.patch.dict(os.environ, {"CAPSTAN_UI_OPAQUE": "1"}):
            self.assertEqual(opaque.apply(win, True), [(0, 0, 360, 640)])
            reg = gw.set_opaque_region.call_args[0][0]
            self.assertIsInstance(reg, cairo.Region)
            self.assertEqual(reg.get_extents(), cairo.RectangleInt(0, 0, 360, 640))
            self.assertEqual(opaque.apply(win, False), [])
            gw.set_opaque_region.assert_called_with(None)
        with mock.patch.dict(os.environ, {"CAPSTAN_UI_OPAQUE": "0"}):
            self.assertEqual(opaque.apply(win, True), [])
            gw.set_opaque_region.assert_called_with(None)

    def test_track_reapplies_after_gtk_resets(self):
        win, gw = self._fake()
        refresh = opaque.track(win, lambda: True)
        sigs = [c[0][0] for c in win.connect_after.call_args_list]
        for sig in ("realize", "size-allocate", "style-updated"):
            self.assertIn(sig, sigs)
        with mock.patch.dict(os.environ, {"CAPSTAN_UI_OPAQUE": "1"}):
            self.assertEqual(refresh(), [(0, 0, 360, 640)])

    def test_claimed_pixels_are_fully_opaque(self):
        """Every pixel inside a claimed region has alpha 255, at both scales."""
        for out_scale, (_logical, k) in SCALES.items():
            for name, (dw, dh, draw, is_opaque, corner) in _shell_surfaces().items():
                if not is_opaque:
                    continue
                c = (float(style.RADIUS_TILE) + 1.0) * k if corner is None else corner
                with self.subTest(scale=out_scale, surface=name):
                    lw, lh, alpha = _window(dw, dh, k, draw)
                    rs = opaque.rects(lw, lh, c)
                    self.assertTrue(rs)
                    for x, y, w, h in rs:
                        self.assertEqual(int(alpha[y * 2:(y + h) * 2, x * 2:(x + w) * 2].min()), 255, (x, y, w, h))

    def test_full_screen_apps_paint_opaque(self):
        _logical, k = SCALES["2"]
        for name in ("library", "player", "settings"):
            scene = _Scenes.get()[name]
            surf = S2.frame(scene, k)
            a = np.frombuffer(surf.get_data(), dtype=np.uint8)[3::4]
            self.assertEqual(int(a.min()), 255, name)

    def test_translucent_surfaces_never_claim(self):
        from capstan_shell import chrome, osd
        from capstan_shell.shade import ShadeModel, draw_shade
        from capstan_shell.statusbar import BarState

        for cls in (chrome.ShadeWindow, chrome.PowerMenuWindow):
            self.assertIn("track(win, False)", inspect.getsource(cls), cls.__name__)
        self.assertIn("opaque.track(win, False)", inspect.getsource(osd.OsdWindow))
        for cls in (chrome.BarWindow, chrome.LockWindow, chrome.AodWindow):
            self.assertIn("track(win, _bg_is_solid)", inspect.getsource(cls), cls.__name__)
        # and the shade really is translucent (so it must not claim)
        _lw, _lh, alpha = _window(720, 1280, 0.5, lambda cr: draw_shade(cr, BarState(), ShadeModel()))
        self.assertLess(int(alpha.min()), 255)

    def test_apps_claim_opaque(self):
        from capstan_settings import app as sapp
        from capstan_player_ui import app as papp
        from capstan_widgets import app as wapp

        for mod in (papp, sapp):
            src = inspect.getsource(mod)
            self.assertRegex(src, r"opaque\.track\(win, lambda: .*opaque\.solid\(_style\.FULL_BG\)\)", mod.__name__)
            self.assertIn('da.connect("size-allocate", self._on_alloc)', src, mod.__name__)
            self.assertIn("compositor.fullscreen(", src, mod.__name__)
        self.assertIn("opaque.track(", inspect.getsource(wapp._make_window))


class CrispTileTests(unittest.TestCase):
    def test_tiles_are_buffer_pixels(self):
        from capstan_player_ui import listcache

        spec = mock.Mock(sig=("x",), x0=24.0, x1=696.0, top=150.0)
        for p in (1.0, 1.25):
            s = listcache.Strip(spec, p)
            self.assertEqual(s.tile_w, round((696 - 24) * p))
            self.assertEqual(s.ptop, round(150 * p))
        self.assertEqual(listcache.Strip(spec, 2 * 0.5).p, 1.0)  # sway scale 2: 1:1


if __name__ == "__main__":
    unittest.main()
