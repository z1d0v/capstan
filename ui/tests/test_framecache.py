"""Offscreen 720x1280 ARGB frame cache for hidden settings, player, and shade."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for part in ("capstan-ui", "capstan-player", "capstan-widgets", "capstan-shell", "capstan-settings"):
    sys.path.insert(0, str(ROOT / part))

from capstan_ui.framecache import DESIGN_H, DESIGN_W, FrameCache, frame_bytes  # noqa: E402


class FrameCacheTests(unittest.TestCase):
    def test_size_is_one_720x1280_argb_frame(self):
        self.assertEqual((DESIGN_W, DESIGN_H), (720, 1280))
        self.assertEqual(frame_bytes(), 720 * 1280 * 4)
        self.assertEqual(frame_bytes(), 3_686_400)

    def test_capture_paint_and_key(self):
        import cairo

        cache = FrameCache()
        marks = []

        def draw(cr):  # noqa: ANN001
            marks.append("draw")
            cr.set_source_rgb(1, 0, 0)
            cr.paint()

        cache.capture(draw, key=("a", 1))
        self.assertEqual(marks, ["draw"])
        self.assertTrue(cache.valid(("a", 1)))
        self.assertFalse(cache.valid(("a", 2)))
        self.assertEqual(cache.surface.get_width(), 720)
        self.assertEqual(cache.surface.get_height(), 1280)
        self.assertEqual(cache.surface.get_stride() * 1280, 3_686_400)

        dest = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        self.assertTrue(cache.paint(cairo.Context(dest)))
        self.assertEqual(marks, ["draw"])  # blit, not redraw

        cache.clear()
        self.assertFalse(cache.valid(("a", 1)))
        self.assertFalse(cache.paint(cairo.Context(dest)))


class SettingsThemeFrameTests(unittest.TestCase):
    def test_first_paint_uses_cache_after_theme_list(self):
        import cairo
        from capstan_settings.render import (
            capture_settings_frame,
            paint_settings_frame,
            settings_frame_key,
        )
        from capstan_settings.state import SettingsState
        from capstan_settings.themes import ThemeListResult, ThemeRecord

        st = SettingsState()
        st.page = "theme"
        recs = [
            ThemeRecord(id="midnight-gold", name="Midnight Gold", current=True),
            ThemeRecord(id="tokyo-night", name="Tokyo Night", current=False),
        ]
        self.assertTrue(st.apply_theme_list(ThemeListResult(themes=recs, error=None)))
        cache = capture_settings_frame(st)
        self.assertTrue(cache.valid(settings_frame_key(st)))
        self.assertEqual(cache.surface.get_width(), 720)
        self.assertEqual(cache.surface.get_height(), 1280)

        dest = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        self.assertTrue(paint_settings_frame(cairo.Context(dest), st, cache))

        # Picking another theme changes the frame (always-on moved to display).
        st.themes = [ThemeRecord(id=r.id, name=r.name, current=not r.current) for r in recs]
        self.assertFalse(paint_settings_frame(cairo.Context(dest), st, cache))

        capture_settings_frame(st, cache)
        self.assertTrue(paint_settings_frame(cairo.Context(dest), st, cache))


class PlayerFrameTests(unittest.TestCase):
    def test_hidden_landing_frame_is_one_surface(self):
        import cairo
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_PLAYER, player_landing_screen
        from capstan_player_ui.render import capture_player_frame, paint_player_frame, player_frame_key

        st = UIState()
        st.nav.visible = False
        st.np.title = "warmup track"
        st.nav.screen = player_landing_screen(st.has_track)
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        cache = capture_player_frame(st)
        self.assertTrue(cache.valid(player_frame_key(st)))
        self.assertEqual(cache.surface.get_width(), 720)
        self.assertEqual(cache.surface.get_height(), 1280)

        dest = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        self.assertTrue(paint_player_frame(cairo.Context(dest), st, cache))

        st.np.title = "a different track"
        self.assertFalse(paint_player_frame(cairo.Context(dest), st, cache))
        capture_player_frame(st, cache)
        self.assertTrue(paint_player_frame(cairo.Context(dest), st, cache))


class ShadeFrameAndOpenTests(unittest.TestCase):
    def test_capture_and_paint_shade(self):
        import cairo
        from capstan_shell.shade import (
            capture_shade_frame,
            paint_shade_frame,
            shade_from,
        )
        from capstan_shell.statusbar import BarState

        model = shade_from(
            audio={"route": "se", "gain": "normal"},
            system={"brightness": 128, "brightness_max": 255, "screen_timeout_s": 120},
            theme_id="midnight-gold",
        )
        bar = BarState(clock="09:17", route="se", battery=80)
        cache = capture_shade_frame(model, bar)
        self.assertEqual(cache.surface.get_width(), 720)
        dest = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        self.assertTrue(paint_shade_frame(cairo.Context(dest), model, bar, cache))
        bar2 = BarState(clock="09:18", route="se", battery=80)
        self.assertFalse(paint_shade_frame(cairo.Context(dest), model, bar2, cache))

    def test_shade_model_does_not_call_list_themes(self):
        from capstan_shell.chrome import ChromeApp

        app = ChromeApp.__new__(ChromeApp)
        app.system = {"brightness": 10, "brightness_max": 255, "screen_timeout_s": 120, "battery_pct": 50}
        app.sound = {}
        app._themes = ["midnight-gold", "tokyo-night"]
        app._brightness_live = None
        app.shade = None
        app.ctrl = None
        app._audio_map = lambda: {}
        app.np = type("NP", (), {"playing": False, "format": None, "dsd": None,
                                 "bit_depth": 0, "sample_rate": 0})()
        with mock.patch("capstan_shell.chrome.sysctl.list_themes") as lt:
            model = app._shade_model(confirm=None, keep_confirm=False)
        lt.assert_not_called()
        self.assertEqual(model.themes, ["midnight-gold", "tokyo-night"])

    def test_shade_model_defaults_when_cache_empty(self):
        from capstan_shell.chrome import ChromeApp

        app = ChromeApp.__new__(ChromeApp)
        app.system = {}
        app.sound = {}
        app._themes = None
        app._brightness_live = None
        app.shade = None
        app.ctrl = None
        app._audio_map = lambda: {}
        app.np = type("NP", (), {"playing": False, "format": None, "dsd": None,
                                 "bit_depth": 0, "sample_rate": 0})()
        with mock.patch("capstan_shell.chrome.sysctl.list_themes") as lt:
            model = app._shade_model(confirm=None, keep_confirm=False)
        lt.assert_not_called()
        self.assertEqual(model.themes, ["modern", "midnight-gold"])   # modern is the default (0.8.0)

    def test_open_shade_maps_precreated_window_without_subprocess(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_shell.shade import ShadeModel
        from capstan_shell.statusbar import BarState

        app = ChromeApp.__new__(ChromeApp)
        presented = []
        created = []

        class FakeShade:
            open = False

            def present(self, model, bar):  # noqa: ANN001
                self.open = True
                presented.append((model, bar))

        def ensure():
            if app.shade is None:
                created.append("new")
                app.shade = FakeShade()
            return app.shade

        app.shade = FakeShade()
        app.note_activity = lambda: None
        app.system = {}
        app.sound = {}
        app._ensure_shade = ensure
        model = ShadeModel()
        bar = BarState()
        app._shade_model = lambda **k: model
        app._bar_state = lambda: bar
        with mock.patch("capstan_shell.chrome.sysctl.list_themes") as lt, mock.patch(
            "capstan_shell.chrome.sysctl.load_system", return_value={}
        ), mock.patch("capstan_shell.chrome._soundmod") as sm:
            sm.return_value.load.return_value = {}
            app.open_shade()
        lt.assert_not_called()
        self.assertEqual(created, [])  # already pre-created
        self.assertEqual(presented, [(model, bar)])

    def test_preload_creates_and_warms_without_opening(self):
        from capstan_shell.chrome import ChromeApp

        app = ChromeApp.__new__(ChromeApp)
        app._glib = None
        app._themes = None
        warmed = []
        started = []

        class FakeShade:
            open = False

            def cache_frame(self, model, bar):  # noqa: ANN001
                warmed.append((model, bar))

        app.shade = None
        app._ensure_shade = lambda: setattr(app, "shade", FakeShade()) or app.shade
        app._shade_model = lambda **k: "model"
        app._bar_state = lambda: "bar"
        app._refresh_themes_bg = lambda: started.append("bg")
        with mock.patch("capstan_shell.chrome.theme.register_fonts"):
            self.assertFalse(app._preload_shade())
        self.assertEqual(started, ["bg"])
        self.assertIsNotNone(app.shade)
        self.assertFalse(app.shade.open)
        self.assertEqual(warmed, [("model", "bar")])


if __name__ == "__main__":
    unittest.main()
