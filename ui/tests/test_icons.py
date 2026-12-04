"""Theme icon lookup, recolour, and missing-file fallback."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "themes"


def _px(surf, x: int, y: int) -> tuple[int, int, int, int]:
    """BGRA bytes at (x, y) on an ARGB32 cairo surface, as (r, g, b, a)."""
    buf = memoryview(surf.get_data())
    i = y * surf.get_stride() + x * 4
    b, g, r, a = buf[i:i + 4]
    return int(r), int(g), int(b), int(a)


class IconLookupTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "HOME")}
        home = Path(self.td.name)
        os.environ["HOME"] = str(home)
        themes = home / "themes"
        current = themes / "midnight-gold"
        shutil.copytree(FIXTURES / "midnight-gold", current)
        self.icons = current / "icons"
        self.icons.mkdir()
        os.environ["CAPSTAN_THEMES_DIR"] = str(themes)
        os.environ["CAPSTAN_THEME_DIR"] = str(current)
        self._write_square("play.png", (0.85, 0.15, 0.1, 1.0))
        self._write_square("hold.png", (0.1, 0.8, 0.2, 1.0))
        from capstan_ui import theme, style, icons
        theme.reload()
        style.retheme()
        icons.clear_cache()

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        from capstan_ui import theme, style, icons
        theme.reload()
        style.retheme()
        icons.clear_cache()
        self.td.cleanup()

    def _write_square(self, name: str, color, box=(8, 8, 48, 48), size=64) -> Path:
        import cairo

        dest = self.icons / name
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surf)
        cr.set_source_rgba(*color)
        cr.rectangle(*box)
        cr.fill()
        surf.write_to_png(str(dest))
        return dest

    def test_path_for_finds_png_and_aliases(self):
        from capstan_ui import icons

        play = icons.path_for("play")
        self.assertIsNotNone(play)
        self.assertEqual(play.name, "play.png")
        # lock is a contract name and must not alias to hold.
        self.assertEqual(icons.path_for("hold").name, "hold.png")
        self.assertIsNone(icons.path_for("lock"))
        self.assertIsNone(icons.path_for("add"))
        self.assertIsNone(icons.path_for("plus"))
        self.assertIsNone(icons.path_for("check"))
        self.assertIsNone(icons.path_for("chevron_right"))
        self.assertIsNone(icons.path_for("chevron-right"))
        self.assertIsNone(icons.path_for("forward"))
        self.assertIsNone(icons.path_for("no-such-icon"))

        self._write_square("add.png", (0.2, 0.4, 0.9, 1.0))
        icons.clear_cache()
        from capstan_ui import theme
        theme.reload()
        add = icons.path_for("add")
        self.assertIsNotNone(add)
        self.assertEqual(add.name, "add.png")
        # plus is an app alias for add.
        self.assertEqual(icons.path_for("plus").name, "add.png")

    def test_paint_recolours_baked_fill_with_theme_token(self):
        import cairo
        from capstan_ui import icons, style

        size = 64
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surf)
        used = icons.paint(cr, "play", size / 2, size / 2, 48, style.GOLD)
        self.assertTrue(used)
        r, g, b, a = _px(surf, size // 2, size // 2)
        self.assertGreater(a, 200)
        er, eg, eb = style.rgb(style.GOLD)
        self.assertLess(abs(r - int(round(er * 255))), 20)
        self.assertLess(abs(g - int(round(eg * 255))), 20)
        self.assertLess(abs(b - int(round(eb * 255))), 20)
        # Baked red from the PNG must not survive the mask.
        self.assertFalse(r > 150 and g < 80)

    def test_missing_icon_falls_back_to_glyph(self):
        import cairo
        from capstan_ui import icons, style

        size = 64
        got = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(got)
        used = icons.paint(cr, "add", size / 2, size / 2, 32, style.FG)
        self.assertFalse(used)
        exp = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        icons.draw_fallback(cairo.Context(exp), "add", size / 2, size / 2, 32, style.FG)
        self.assertEqual(bytes(got.get_data()), bytes(exp.get_data()))
        # Some ink was painted (not an empty surface).
        self.assertTrue(any(got.get_data()))

    def test_missing_without_fallback_is_a_no_op(self):
        import cairo
        from capstan_ui import icons, style

        size = 32
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surf)
        self.assertFalse(icons.paint(cr, "check", 16, 16, 20, style.FG, fallback=False))
        self.assertFalse(any(surf.get_data()))

    def test_retheme_clears_png_cache(self):
        from capstan_ui import icons, style

        path = icons.path_for("play")
        icons._surface(path)
        self.assertIn(str(path), icons._PNG_CACHE)
        style.retheme()
        self.assertEqual(icons._PNG_CACHE, {})


class ContractNamesTests(unittest.TestCase):
    def test_contract_has_the_fifty_theme_names(self):
        from capstan_ui import icons

        self.assertEqual(len(icons.CONTRACT_NAMES), 50)
        self.assertIn("play", icons.CONTRACT_NAMES)
        self.assertIn("favorite_off", icons.CONTRACT_NAMES)
        for name in ("add", "check", "lock", "chevron_right", "forward"):
            self.assertIn(name, icons.CONTRACT_NAMES)
        self.assertNotIn("chevron-right", icons.CONTRACT_NAMES)
        self.assertNotIn("plus", icons.CONTRACT_NAMES)


if __name__ == "__main__":
    unittest.main()
