"""'modern' theme hooks: [modes] (dark / bright in one theme), [look] keys,
and the covers-only album grid. Other themes keep today's behaviour."""
from __future__ import annotations

import os
import tempfile
import textwrap
import unittest
from pathlib import Path

from capstan_ui import look, theme

MANIFEST = textwrap.dedent('''
    [theme]
    id = "modetest"
    name = "Mode Test"

    [look]
    frames = false
    grid_labels = false
    player = "stage"
    transport = "circle"
    page_title = "huge"

    [modes]
    default = "dark"
    available = ["dark", "bright"]

    [modes.dark.colors]
    mode = "dark"

    [modes.bright.colors]
    mode = "light"
    background = "#f2f2f4"
    accent = "#8c6d33"
''')
COLORS = 'background = "#000000"\nforeground = "#f2f2f2"\naccent = "#c39f64"\n'


class _ThemeEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.home = base / "home"
        self.home.mkdir()
        self.tdir = base / "modetest"
        self.tdir.mkdir()
        (self.tdir / "theme.toml").write_text(MANIFEST, encoding="utf-8")
        (self.tdir / "colors.toml").write_text(COLORS, encoding="utf-8")
        keys = ("HOME", "CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE")
        self._old = {k: os.environ.get(k) for k in keys}
        os.environ["HOME"] = str(self.home)
        os.environ["CAPSTAN_THEME_DIR"] = str(self.tdir)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        os.environ.pop("CAPSTAN_THEME_MODE", None)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()
        theme.reload()


class ModesTests(_ThemeEnv):
    def test_parse_modes(self):
        data = theme._load_toml(self.tdir / "theme.toml")
        self.assertEqual(theme.theme_modes(data), (("dark", "bright"), "dark"))
        self.assertEqual(theme.theme_modes({}), ((), None))

    def test_default_mode_is_dark(self):
        th = theme.reload()
        self.assertEqual(th.mode_name, "dark")
        self.assertEqual(th.modes, ("dark", "bright"))
        self.assertEqual(theme.to_hex(th.color("bg")), "#000000")
        self.assertEqual(theme.to_hex(th.color("accent")), "#c39f64")

    def test_env_picks_bright_palette(self):
        os.environ["CAPSTAN_THEME_MODE"] = "bright"
        th = theme.reload()
        self.assertEqual(th.mode_name, "bright")
        self.assertEqual(theme.to_hex(th.color("bg")), "#f2f2f4")
        self.assertEqual(theme.to_hex(th.color("accent")), "#8c6d33")

    def test_saved_mode_persists_and_unknown_falls_back(self):
        self.assertTrue(theme.save_mode("modetest", "bright"))
        self.assertEqual(theme.saved_mode("modetest"), "bright")
        self.assertTrue(theme.stamp_path().is_file())
        self.assertEqual(theme.reload().mode_name, "bright")
        self.assertTrue(theme.save_mode("modetest", "sepia"))
        self.assertEqual(theme.reload().mode_name, "dark")

    def test_save_mode_rejects_paths(self):
        self.assertFalse(theme.save_mode("modetest", "../x"))
        self.assertFalse(theme.save_mode("modetest", ""))

    def test_theme_without_modes_has_none(self):
        (self.tdir / "theme.toml").write_text('[theme]\nid = "plain"\n', encoding="utf-8")
        th = theme.reload()
        self.assertIsNone(th.mode_name)
        self.assertEqual(th.modes, ())


class LookTests(_ThemeEnv):
    def test_values_and_bad_choice_falls_back(self):
        theme.reload()
        self.assertFalse(look.frames())
        self.assertFalse(look.get("grid_labels"))
        self.assertTrue(look.stage_player())
        self.assertEqual(look.get("transport"), "circle")
        from capstan_ui import template
        # the theme's "huge" is not read: page_title is fixed by the layout template
        self.assertEqual(look.get("page_title"), template.LOOK["page_title"])

    def test_defaults_when_absent(self):
        (self.tdir / "theme.toml").write_text('[theme]\nid = "plain"\n', encoding="utf-8")
        theme.reload()
        from capstan_ui import template

        for key, default in look.DEFAULTS.items():
            # keys the 0.8.0 layout template fixes return its value, not the default
            self.assertEqual(look.get(key), template.LOOK.get(key, default), key)


class CoversOnlyGridTests(_ThemeEnv):
    def test_cell_height_covers_only(self):
        from capstan_player_ui import render_library as RL

        theme.reload()
        self.assertFalse(RL.grid_labels())
        self.assertEqual(RL.album_cell_h(), RL.COVER + RL.GRID_GAP)

    def test_cell_height_covers_only_in_every_theme(self):
        from capstan_player_ui import render_library as RL

        (self.tdir / "theme.toml").write_text('[theme]\nid = "plain"\n[look]\ngrid_labels = true\n', encoding="utf-8")
        theme.reload()
        self.assertFalse(RL.grid_labels())
        self.assertEqual(RL.album_cell_h(), RL.COVER + RL.GRID_GAP)

    def test_frameless_placeholder_and_mini_draw(self):
        import cairo

        from capstan_player_ui import render_library as RL

        theme.reload()
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 200, 200)
        cr = cairo.Context(surf)
        RL.placeholder(cr, 0, 0, 200, "album")  # filled tile, no exception
        surf.flush()
        self.assertNotEqual(bytes(surf.get_data()[: 4 * 10]), b"\x00" * 40)


if __name__ == "__main__":
    unittest.main()
