"""Tests for the 0.8.0 theme simplification and smooth swipe-up-to-home work.

Covers:
1. All 6 shipped themes share the unified layout template (covers-only album
   grid, near-full-width 8 px mini-player, stage player, full-width home) and
   carry none of capstan_ui.template.DEAD_KEYS.
2. Modern is dark-only (no bright mode, no 02-bright / splash-modern-bright).
3. Every theme offers "match background to cover".
4. Top status bar (homepage navbar) paints the active theme's bg and redraws
   on live theme switches even when BarState is unchanged.
5. Every theme shows the Wallpaper row in Theme Options; 1-wallpaper themes
   (Modern: "Pure black") show the name grayed out (disabled, non-interactive)
   while multi-wallpaper themes stay interactive.
6. Bottom swipe-up from the player follows the finger 1:1 via SheetDrag,
   exposes transparent alpha=0 below the sliding player surface, commits on
   flick or >33% travel, cancels cleanly on short release, preserves dock taps
   and mid-screen swipe-up-for-queue.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cairo

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT / "tests"))

SHIPPED_THEMES: dict[str, Path] = {
    "modern": REPO / "packages" / "capstan-theme-modern" / "theme",
    "midnight-gold": REPO / "packages" / "capstan-theme-midnight-gold" / "theme",
    "tokyo-night": REPO / "packages" / "capstan-theme-tokyo-night" / "files",
    "atlas-liner": REPO / "packages" / "capstan-theme-atlas-liner" / "theme",
    "sage-bureau": REPO / "packages" / "capstan-theme-sage-bureau" / "theme",
    "washi": REPO / "packages" / "capstan-theme-washi" / "theme",
}


class ShippedThemeTemplateTests(unittest.TestCase):
    def test_no_dead_keys_in_any_shipped_manifest(self):
        import tomllib
        from capstan_ui import template

        for tid, root in SHIPPED_THEMES.items():
            toml_path = root / "theme.toml"
            if not toml_path.is_file():
                continue
            data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            self.assertNotIn("icons", data, f"{tid}/theme.toml should rely on icons/ auto-discovery")
            self.assertNotIn("cursor", data, f"{tid}/theme.toml should rely on default cursor")
            for dead in template.DEAD_KEYS:
                section, key = dead.split(" ", 1)
                section = section.strip("[]")
                tbl = data.get(section)
                if isinstance(tbl, dict):
                    self.assertNotIn(key, tbl, f"{tid}/theme.toml still sets dead key {dead}")

    def test_every_shipped_theme_has_covers_only_grid_and_wide_mini_player(self):
        from capstan_ui import look, style, template, theme
        from capstan_player_ui import layout as L, render_library as RL

        old = os.environ.get("CAPSTAN_THEME_CACHE")
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        try:
            for tid, root in SHIPPED_THEMES.items():
                if not (root / "theme.toml").is_file():
                    continue
                with self.subTest(theme=tid):
                    th = theme.reload(root)
                    style.retheme(th)
                    L._apply_dock_geometry()
                    self.assertFalse(look.get("grid_labels"))
                    self.assertTrue(look.get("library_stats"))
                    self.assertFalse(RL.grid_labels())
                    self.assertEqual(RL.album_cell_h(), RL.COVER + RL.GRID_GAP)
                    self.assertEqual(L.MINI_MARGIN, template.MINI_MARGIN)
                    self.assertEqual(L.MINI[0], template.MINI_MARGIN)
                    self.assertEqual(L.MINI[2], L.W - 2 * template.MINI_MARGIN)
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_THEME_CACHE", None)
            else:
                os.environ["CAPSTAN_THEME_CACHE"] = old
            style.retheme(theme.reload())
            L._apply_dock_geometry()

    def test_modern_bright_mode_is_completely_removed(self):
        from capstan_ui import theme

        root = SHIPPED_THEMES["modern"]
        th = theme.load_theme(root)
        self.assertEqual(th.modes, ())
        self.assertIsNone(th.mode_name)
        self.assertEqual(th.mode, "dark")
        self.assertEqual(list((root / "backgrounds").glob("02-bright*")), [])
        self.assertFalse((root / "splash" / "splash-modern-bright.png").exists())


class AllThemesOptionsTests(unittest.TestCase):
    def test_every_shipped_theme_offers_cover_match_and_wallpaper_row(self):
        from capstan_ui import playerprefs, theme
        from capstan_settings.state import SettingsState
        from capstan_settings.themes import ThemeRecord, look_options

        recs = [
            ThemeRecord(id=tid, name=tid, path=str(root), current=(tid == "modern"))
            for tid, root in SHIPPED_THEMES.items()
            if (root / "theme.toml").is_file()
        ]
        st = SettingsState(runner=lambda *a, **k: None, spawn=lambda fn: fn(), display_available=True)
        st.themes = recs
        st.nav = ["hub", "theme"]

        for idx, rec in enumerate(recs):
            with self.subTest(theme=rec.id):
                th = theme.load_theme(Path(rec.path))
                self.assertTrue(playerprefs.theme_offers_cover_match(th))
                opts = look_options(rec)
                self.assertIn("cover-match", opts)
                self.assertIn("wallpaper", opts)
                st.theme_focus = idx
                rows = st.rows("theme/options")
                wrow = next(r for r in rows if r.id == "theme-wallpaper")
                if rec.id == "modern":
                    self.assertEqual(wrow.value, "Pure black")
                    self.assertTrue(wrow.disabled)
                    self.assertFalse(wrow.chevron)
                    self.assertEqual(wrow.target, "")
                    self.assertFalse(st.open_wallpaper_picker())
                else:
                    self.assertTrue(bool(wrow.value))
                    self.assertFalse(wrow.disabled)
                    self.assertTrue(wrow.chevron)
                    self.assertEqual(wrow.target, "theme/wallpaper")

    def test_disabled_nav_row_renders_dimmer_than_enabled(self):
        from capstan_ui import style, theme
        from capstan_settings import render as R
        from capstan_settings.model import Row

        style.retheme(theme.reload(SHIPPED_THEMES["modern"]))

        def paint_sum(disabled: bool) -> int:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 120)
            cr = cairo.Context(surf)
            cr.set_source_rgb(0.0, 0.0, 0.0)
            cr.paint()
            row = Row("theme-wallpaper", "wallpaper", kind="nav", value="Pure black",
                      target="" if disabled else "theme/wallpaper", disabled=disabled)
            R._draw_row(cr, row, (0.0, 10.0, 720.0, 88.0), [])
            surf.flush()
            data = bytes(surf.get_data())
            # Sum RGB channels (skip alpha byte every 4th byte).
            return sum(data[i] + data[i + 1] + data[i + 2] for i in range(0, len(data), 4))

        bright_sum = paint_sum(disabled=False)
        dim_sum = paint_sum(disabled=True)
        self.assertGreater(bright_sum, 0)
        self.assertGreater(dim_sum, 0)
        self.assertLess(dim_sum, bright_sum)


class AutoThemeBrightnessTests(unittest.TestCase):
    def _write_png(self, path: Path, rgb: tuple[float, float, float]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
        cr = cairo.Context(surf)
        cr.set_source_rgb(*rgb)
        cr.paint()
        surf.write_to_png(str(path))

    def test_shipped_themes_auto_classify_and_drive_cover_tone(self):
        from capstan_ui import covercolor as CC, style, theme

        expected = {
            "modern": ("dark", "v3-dark"),
            "midnight-gold": ("dark", "v3-dark"),
            "tokyo-night": ("dark", "v3-dark"),
            "atlas-liner": ("dark", "v3-dark"),
            "sage-bureau": ("light", "v3-bright"),
            "washi": ("light", "v3-bright"),
        }
        old = os.environ.get("CAPSTAN_THEME_CACHE")
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        try:
            for tid, (want_mode, want_tone) in expected.items():
                root = SHIPPED_THEMES[tid]
                if not (root / "theme.toml").is_file():
                    continue
                with self.subTest(theme=tid):
                    th = theme.reload(root)
                    style.retheme(th)
                    self.assertEqual(th.mode, want_mode)
                    self.assertEqual(theme.is_light(), want_mode == "light")
                    self.assertEqual(CC.resolve_tone(), want_tone)
                    lum = th.brightness_luminance()
                    self.assertIsNotNone(lum)
                    if want_mode == "light":
                        self.assertGreaterEqual(lum, theme.LIGHT_LUMINANCE_THRESHOLD)
                    else:
                        self.assertLess(lum, theme.LIGHT_LUMINANCE_THRESHOLD)
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_THEME_CACHE", None)
            else:
                os.environ["CAPSTAN_THEME_CACHE"] = old
            style.retheme(theme.reload())

    def test_bright_palette_without_mode_key_or_wrong_mode_still_detects_light(self):
        import tempfile
        from capstan_ui import covercolor as CC, theme

        old = os.environ.get("CAPSTAN_THEME_CACHE")
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        try:
            for colors_toml in (
                'background = "#f5f0e8"\nlighter_background = "#fcfaf6"\nforeground = "#1c1a17"\n',
                'mode = "dark"\nbackground = "#f5f0e8"\nlighter_background = "#fcfaf6"\nforeground = "#1c1a17"\n',
            ):
                with tempfile.TemporaryDirectory() as td:
                    root = Path(td) / "paper"
                    root.mkdir()
                    (root / "theme.toml").write_text('[theme]\nid = "paper"\nname = "Paper"\n', encoding="utf-8")
                    (root / "colors.toml").write_text(colors_toml, encoding="utf-8")
                    th = theme.reload(root)
                    self.assertEqual(th.mode, "light")
                    self.assertTrue(theme.is_light())
                    self.assertEqual(CC.resolve_tone(), "v3-bright")
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_THEME_CACHE", None)
            else:
                os.environ["CAPSTAN_THEME_CACHE"] = old
            theme.reload()

    def test_wallpaper_only_theme_classifies_from_default_wallpaper(self):
        import tempfile
        from capstan_ui import covercolor as CC, theme

        old = os.environ.get("CAPSTAN_THEME_CACHE")
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        try:
            for tid, rgb, want_mode, want_tone in (
                ("bright-wp", (0.94, 0.91, 0.85), "light", "v3-bright"),
                ("dark-wp", (0.04, 0.06, 0.12), "dark", "v3-dark"),
            ):
                with self.subTest(theme=tid), tempfile.TemporaryDirectory() as td:
                    root = Path(td) / tid
                    root.mkdir()
                    (root / "theme.toml").write_text(
                        f'[theme]\nid = "{tid}"\nname = "{tid}"\n'
                        '[wallpaper]\ndefault = "main"\nfile = "backgrounds/main"\n'
                        'options = [{ id = "main", name = "Main", file = "backgrounds/main" }]\n',
                        encoding="utf-8",
                    )
                    self._write_png(root / "backgrounds" / "main.png", rgb)
                    th = theme.reload(root)
                    self.assertEqual(th.mode, want_mode)
                    self.assertEqual(CC.resolve_tone(), want_tone)
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_THEME_CACHE", None)
            else:
                os.environ["CAPSTAN_THEME_CACHE"] = old
            theme.reload()

    def test_washi_cover_match_is_brighter_than_modern_for_same_cover(self):
        from capstan_ui import covercolor as CC, theme

        cover_px = [(0.82, 0.28, 0.22)] * 400
        old = os.environ.get("CAPSTAN_THEME_CACHE")
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        try:
            theme.reload(SHIPPED_THEMES["washi"])
            washi_tone = CC.resolve_tone()
            washi_sc = CC.v3_scheme(cover_px, dark=washi_tone.endswith("-dark"))
            theme.reload(SHIPPED_THEMES["modern"])
            modern_tone = CC.resolve_tone()
            modern_sc = CC.v3_scheme(cover_px, dark=modern_tone.endswith("-dark"))
            self.assertEqual((washi_tone, modern_tone), ("v3-bright", "v3-dark"))
            self.assertGreater(CC.luminance(washi_sc[0]), CC.luminance(modern_sc[0]))
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_THEME_CACHE", None)
            else:
                os.environ["CAPSTAN_THEME_CACHE"] = old
            theme.reload()


class MinimalCommunityThemeTests(unittest.TestCase):
    """A third-party theme with only 3 colors, a ~12-line theme.toml, and 1 PNG
    wallpaper gets coherent derived colors, Modern's CC0 icons, auto-detected
    light/dark cover-match, and optional drop-in boot splash."""

    def test_three_color_light_and_dark_themes_derive_coherent_palettes_and_icons(self):
        import tempfile
        from capstan_ui import covercolor as CC, theme

        with tempfile.TemporaryDirectory() as td:
            themes_root = Path(td) / "themes"
            # Symlink shipped modern as the base theme in this sandbox.
            themes_root.mkdir()
            (themes_root / "modern").symlink_to(SHIPPED_THEMES["modern"])

            cases = [
                ("amber-paper", "#f4efe6", "#1f1d1a", "#b8432e", "light", "v3-bright"),
                ("plum-night", "#16111c", "#eee8f2", "#d97b43", "dark", "v3-dark"),
            ]
            old_env = {k: os.environ.get(k) for k in ("CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")}
            os.environ["CAPSTAN_THEMES_DIR"] = str(themes_root)
            os.environ["CAPSTAN_THEME_CACHE"] = "off"
            try:
                for tid, bg, fg, acc, want_mode, want_tone in cases:
                    with self.subTest(theme=tid):
                        root = themes_root / tid
                        (root / "backgrounds").mkdir(parents=True)
                        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 32)
                        cr = cairo.Context(surf)
                        cr.set_source_rgb(*theme.parse_color(bg))
                        cr.paint()
                        surf.write_to_png(str(root / "backgrounds" / "bg.png"))
                        (root / "colors.toml").write_text(
                            f'background = "{bg}"\nforeground = "{fg}"\naccent = "{acc}"\n',
                            encoding="utf-8",
                        )
                        (root / "theme.toml").write_text(
                            f'[theme]\nid = "{tid}"\nname = "{tid}"\n'
                            '[wallpaper]\ndefault = "bg"\nfile = "backgrounds/bg"\n'
                            'options = [{ id = "bg", name = "Main", file = "backgrounds/bg" }]\n',
                            encoding="utf-8",
                        )
                        th = theme.reload(root)
                        self.assertEqual(th.mode, want_mode)
                        self.assertEqual(CC.resolve_tone(), want_tone)
                        # Icons auto-resolve from modern base without any [icons] table or icons/ dir.
                        for icon_name in ("play", "pause", "next", "chevron_right", "jack_4_4"):
                            p = th.icon(icon_name)
                            self.assertIsNotNone(p, icon_name)
                            self.assertEqual(p.name, f"{icon_name}.svg")
                        # Derived surface matches theme polarity (never dark card on light paper!).
                        surf_lum = theme.relative_luminance(th.color("surface"))
                        bg_lum = theme.relative_luminance(th.color("bg"))
                        white_lum = theme.relative_luminance(th.color("white"))
                        if want_mode == "light":
                            self.assertGreater(surf_lum, 0.7)
                            self.assertLess(white_lum, 0.15)  # crisp dark emphasis, not invisible white
                        else:
                            self.assertGreater(surf_lum, bg_lum)
                            self.assertLess(surf_lum, 0.2)
                            self.assertGreater(white_lum, 0.7)
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                theme.reload()

    def test_community_theme_drop_in_boot_splash_hint_and_pack(self):
        import importlib.machinery
        import importlib.util
        import struct
        import tempfile
        from capstan_ui import splashhint as SH

        pkg = REPO / "packages" / "capstan-splash"
        loader = importlib.machinery.SourceFileLoader("capstan_splash_pack", str(pkg / "capstan-splash-pack"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        packer = importlib.util.module_from_spec(spec)
        loader.exec_module(packer)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "amber-paper"
            (root / "splash").mkdir(parents=True)
            (root / "colors.toml").write_text('background = "#f4efe6"\nforeground = "#1f1d1a"\naccent = "#b8432e"\n')
            png = root / "splash" / "splash-amber-paper.png"
            # Draw a 720x1280 opaque splash with a 240x3 progress bar at y=700 in #b8432e (38% filled).
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
            cr = cairo.Context(surf)
            cr.set_source_rgb(0.95, 0.94, 0.90)
            cr.paint()
            cr.set_source_rgba(0.6, 0.58, 0.54, 0.55)
            cr.rectangle(240, 700, 240, 3)
            cr.fill()
            cr.set_source_rgb(0xb8 / 255.0, 0x43 / 255.0, 0x2e / 255.0)
            cr.rectangle(240, 700, round(240 * 0.38), 3)
            cr.fill()
            surf.write_to_png(str(png))

            # splashhint recognises the community theme when splash art exists, refuses when absent.
            self.assertEqual(SH.variant_for("amber-paper", root=root), "amber-paper")
            self.assertEqual(SH.variant_for("no-splash-theme", root=Path(td) / "missing"), "default")
            self.assertEqual(SH.variant_for("../evil", root=root), "default")

            # capstan-splash-pack packs it into a valid CSPLPAK1 header with matching ID and accent.
            data = packer.make_pack("amber-paper", png)
            self.assertEqual(data[:8], b"CSPLPAK1")
            bx, by, bw, bh, acc_rgb, _track = struct.unpack("<HHHHII", data[8:24])
            self.assertEqual((bx, by, bw, bh), (240, 700, 240, 3))
            self.assertEqual(acc_rgb, 0xB8432E)
            self.assertEqual(data[32:64].rstrip(b"\x00"), b"amber-paper")


class TopNavbarThemeColorTests(unittest.TestCase):
    def test_bar_paints_active_theme_background_color(self):
        from capstan_ui import style, theme
        from capstan_shell.bar_window import draw_bar_window
        from capstan_shell.statusbar import BarState

        st = BarState(clock="12:34", battery=80)
        try:
            for tid in ("modern", "washi", "midnight-gold"):
                th = theme.reload(SHIPPED_THEMES[tid])
                style.retheme(th)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 60)
                cr = cairo.Context(surf)
                draw_bar_window(cr, 1.0, st)
                surf.flush()
                # Sample a blank spot in the bar's center (y=30, x=360) -> BGRA in little-endian ARGB32
                stride = surf.get_stride()
                off = 30 * stride + 360 * 4
                b, g, r, a = bytes(surf.get_data()[off:off + 4])
                er, eg, eb = (round(c * 255) for c in th.color("bg")[:3])
                self.assertEqual((r, g, b, a), (er, eg, eb, 255), tid)
        finally:
            style.retheme(theme.reload())

    def test_on_theme_redraws_bar_even_when_bar_state_unchanged(self):
        from capstan_shell import chrome

        redrawn = []

        class StubBar:
            def set_state(self, _st):
                pass  # unchanged BarState would be a no-op here

            def redraw(self):
                redrawn.append(True)

            def refresh_opaque(self):
                pass

        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app.osd = app.shade = app.lock = app.aod = None
        app.bar = StubBar()
        app._refresh_bar = lambda: app.bar.set_state(None)
        th = SimpleNamespace(id="modern")
        with mock.patch.object(chrome, "read_look", return_value=SimpleNamespace(th=th)), \
                mock.patch("capstan_ui.style.retheme"), \
                mock.patch.object(chrome, "_sync_splash_hint"):
            app._on_theme(th)
        self.assertEqual(len(redrawn), 1)


class SmoothSwipeUpHomeTests(unittest.TestCase):
    def _make_ctl(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.gestures import Controller
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_PLAYER

        st = UIState()
        st.nav.visible = True
        st.nav.screen = SCREEN_PLAYER
        st.np = SimpleNamespace(
            has_track=True, title="Track", artist="Artist", album="Album",
            playing=True, file="a.flac", elapsed=10.0, duration=120.0, duration_s=120.0,
            format="", art="",
        )
        closed = []
        states = []
        clock_t = [100.0]

        class StubApi:
            def __getattr__(self, _name):
                return lambda *a, **k: None

        ctl = Controller(st, StubApi(), on_close=lambda: closed.append(True))
        ctl.clock = lambda: clock_t[0]
        ctl.on_sheet_state = lambda kind, active: states.append((kind, active))

        # Fast solid-color fake surface so tests don't need full fonts/covers.
        def fake_surface():
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
            cr = cairo.Context(surf)
            cr.set_source_rgb(0.2, 0.4, 0.8)
            cr.paint()
            surf.flush()
            return surf

        ctl._draw_surface = fake_surface
        return ctl, st, closed, states, clock_t

    def test_bottom_swipe_up_follows_finger_and_commits_to_home(self):
        from capstan_player_ui import layout as L

        ctl, _st, closed, states, clock_t = self._make_ctl()
        from capstan_ui import template

        with mock.patch.object(template, "HOME", True):
            y0 = float(L.H) - 16.0  # inside HOME_ZONE_PX (bottom 56 px)
            ctl.press(360.0, y0)
            # Small move below ENGAGE_PX does not engage yet.
            ctl.move(360.0, y0 - 5.0)
            self.assertFalse(ctl.home_sheet_active)
            # Move up past ENGAGE_PX engages the "home" sheet.
            clock_t[0] += 0.02
            self.assertTrue(ctl.move(360.0, y0 - 20.0))
            self.assertTrue(ctl.home_sheet_active)
            self.assertEqual(states[-1], ("home", True))

            # Dragging halfway up slides shown() to ~0.5 and paints transparent below edge.
            clock_t[0] += 0.02
            ctl.move(360.0, y0 - float(L.H) * 0.5)
            self.assertAlmostEqual(ctl.sheet.shown(), 0.5, places=2)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
            cr = cairo.Context(surf)
            self.assertTrue(ctl.paint_sheet(cr))
            surf.flush()
            stride = surf.get_stride()
            # Top half (y=100) has opaque player pixels (alpha=255).
            top_px = bytes(surf.get_data()[100 * stride + 360 * 4:100 * stride + 360 * 4 + 4])
            self.assertEqual(top_px[3], 255)
            # Bottom half (y=1000) is transparent (alpha=0) revealing the real Home screen.
            bot_px = bytes(surf.get_data()[1000 * stride + 360 * 4:1000 * stride + 360 * 4 + 4])
            self.assertEqual(bot_px, b"\x00\x00\x00\x00")

            # Release past 33% -> settles to 0 (home), calls on_close, restores state.
            self.assertEqual(ctl.release(360.0, y0 - float(L.H) * 0.5), "sheet")
            self.assertEqual(ctl.sheet.target, 0)
            self.assertEqual(closed, [])  # closes only after settle completes
            clock_t[0] += 0.5
            ctl.sheet_advance(clock_t[0])
            self.assertFalse(ctl.home_sheet_active)
            self.assertEqual(closed, [True])
            self.assertEqual(ctl.pop_sheet_done(), "home")
            self.assertEqual(states[-1], ("home", False))

    def test_short_bottom_drag_cancels_back_to_player(self):
        from capstan_player_ui import layout as L

        ctl, _st, closed, states, clock_t = self._make_ctl()
        from capstan_ui import template

        with mock.patch.object(template, "HOME", True):
            y0 = float(L.H) - 16.0
            ctl.press(360.0, y0)
            clock_t[0] += 0.02
            ctl.move(360.0, y0 - 60.0)
            self.assertTrue(ctl.home_sheet_active)
            # Pause before release so velocity is zero -> cancels (< 33%).
            clock_t[0] += 0.2
            ctl.release(360.0, y0 - 60.0)
            self.assertEqual(ctl.sheet.target, 1)
            clock_t[0] += 0.5
            ctl.sheet_advance(clock_t[0])
            self.assertFalse(ctl.home_sheet_active)
            self.assertEqual(closed, [])
            self.assertEqual(ctl.pop_sheet_done(), "sheet")
            self.assertEqual(states[-1], ("home", False))

    def test_mid_screen_swipe_up_still_opens_queue(self):
        ctl, st, closed, _states, _clock_t = self._make_ctl()
        ctl.press(360.0, 700.0)
        ctl.move(360.0, 500.0)
        self.assertFalse(ctl.home_sheet_active)
        self.assertEqual(ctl.release(360.0, 500.0), "queue")
        self.assertEqual(closed, [])

    def test_dock_tap_inside_bottom_zone_still_works(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.pages import SCREEN_EQ, SCREEN_SOUND

        ctl, st, closed, _states, _clock_t = self._make_ctl()
        st.nav.screen = SCREEN_EQ
        st.nav.stack = [SCREEN_SOUND]
        tx, ty, tw, th = dict(L.dock_tab_rects())["sound"]
        ctl.press(tx + tw / 2, ty + th / 2)
        self.assertEqual(ctl.release(tx + tw / 2, ty + th / 2), "dock")
        self.assertEqual(st.nav.screen, SCREEN_SOUND)
        self.assertFalse(ctl.home_sheet_active)
        self.assertEqual(closed, [])


if __name__ == "__main__":
    unittest.main()
