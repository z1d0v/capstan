"""Bright mode of the real 'modern' theme: palette contrast, mode switching,
spectrum greys, and no dark-hardcoded surfaces on the rendered pages."""
from __future__ import annotations

import os
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path
from testsupport.paths import dev_themes_dir  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MODERN = dev_themes_dir() / "modern"
PREVIEW = ROOT / "dev" / "preview" / "modern"


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def lum(hexc: str) -> float:
    h = hexc.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _palettes():
    base = tomllib.loads((MODERN / "colors.toml").read_text())
    man = tomllib.loads((MODERN / "theme.toml").read_text())
    dark = {**base, **man["modes"]["dark"]["colors"]}
    bright = {**base, **man["modes"]["bright"]["colors"]}
    return dark, bright


@unittest.skipUnless(MODERN.is_dir(), "modern theme not in the dev tree")
class BrightPaletteTests(unittest.TestCase):
    def setUp(self):
        self.dark, self.bright = _palettes()

    def test_modes_declared(self):
        man = tomllib.loads((MODERN / "theme.toml").read_text())
        self.assertEqual(man["modes"]["available"], ["dark", "bright"])
        self.assertEqual(self.bright["mode"], "light")
        self.assertEqual(self.dark["mode"], "dark")

    def test_dark_palette_unchanged(self):
        self.assertEqual(self.dark["background"], "#000000")
        self.assertEqual(self.dark["accent"], "#c39f64")
        self.assertEqual(self.dark["foreground"], "#f2f2f2")

    def test_text_contrast_aa(self):
        b = self.bright
        for surface in (b["background"], b["lighter_background"]):
            self.assertGreaterEqual(contrast(b["foreground"], surface), 4.5)
            self.assertGreaterEqual(contrast(b["dark_foreground"], surface), 4.5)
            self.assertGreaterEqual(contrast(b["accent_text"], surface), 4.5)
        self.assertGreaterEqual(contrast(b["selection_foreground"], b["selection_background"]), 4.5)

    def test_flat_gold_palette(self):
        b = self.bright
        self.assertEqual(b["background"], "#f6f4ef")
        self.assertEqual(b["accent"].lower(), "#c9a227")
        self.assertEqual(b["accent_text"].lower(), "#85690f")
        self.assertEqual(b["lighter_background"].lower(), "#ffffff")

    def test_deep_gold_text_on_page_and_cards(self):
        b = self.bright
        self.assertGreaterEqual(contrast(b["accent_text"], b["background"]), 4.5)
        self.assertGreaterEqual(contrast(b["accent_text"], b["lighter_background"]), 4.5)

    def test_glyph_on_gold_fill_reads(self):
        """The play triangle on the gold fill takes dark ink (style.on_accent)."""
        b = self.bright
        ink = max((b["foreground"], b["background"]), key=lambda c: contrast(c, b["accent"]))
        self.assertGreaterEqual(contrast(ink, b["accent"]), 4.5)

    def test_surfaces_are_light_and_groups_lift(self):
        b = self.bright
        self.assertGreater(lum(b["background"]), 0.85)
        self.assertGreater(lum(b["lighter_background"]), lum(b["background"]) - 1e-9)
        self.assertEqual(b["lighter_background"].lower(), "#ffffff")

    def test_spectrum_colours_contrast(self):
        b = self.bright
        page = b["background"]
        self.assertGreaterEqual(contrast(b["spectrum_bar"], page), 7.0)
        self.assertGreaterEqual(contrast(b["spectrum_bar"], "#ffffff"), 7.0)
        self.assertGreaterEqual(contrast(b["accent_text"], page), 4.5)    # HIGH label (small text)
        self.assertGreaterEqual(contrast(b["dark_foreground"], page), 4.5)  # labels
        self.assertEqual(b["spectrum_bar"].lower(), "#3a3a3c")
        self.assertNotIn("spectrum_bar", self.dark)

    def test_fallback_grey_still_readable(self):
        from capstan_player_ui import spectrum as SP
        grey = "#%02x%02x%02x" % tuple(round(c * 255) for c in SP.BAR_GREY_LIGHT)
        self.assertGreaterEqual(contrast(grey, self.bright["background"]), 3.0)


class SpectrumFallbackTests(unittest.TestCase):
    def test_light_without_role_uses_grey(self):
        from unittest import mock
        from capstan_player_ui import spectrum as SP
        fake = mock.Mock(mode="light")
        fake.palette.return_value = None
        with mock.patch("capstan_ui.theme.current", return_value=fake):
            self.assertEqual(SP.bar_grey(), SP.BAR_GREY_LIGHT)
        fake = mock.Mock(mode="dark")
        with mock.patch("capstan_ui.theme.current", return_value=fake):
            self.assertEqual(SP.bar_grey(), SP.BAR_GREY)


class ModeSwitchTests(unittest.TestCase):
    def setUp(self):
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_DIR"] = str(MODERN)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"

    def tearDown(self):
        from capstan_ui import theme
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        theme.reload()

    @unittest.skipUnless(MODERN.is_dir(), "modern theme not in the dev tree")
    def test_switching(self):
        from capstan_ui import theme
        from capstan_player_ui import spectrum as SP
        got = {}
        for mode in ("bright", "dark"):
            os.environ["CAPSTAN_THEME_MODE"] = mode
            th = theme.reload(MODERN)
            got[mode] = (th.mode, th.color("bg"), SP.bar_grey(), SP.high_label_color())
        self.assertEqual(got["bright"][0], "light")
        self.assertEqual(got["dark"][0], "dark")
        self.assertGreater(sum(got["bright"][1][:3]), 2.5)
        self.assertEqual(sum(got["dark"][1][:3]), 0)
        self.assertEqual(got["dark"][2], SP.BAR_GREY)
        self.assertEqual(tuple(round(c * 255) for c in got["bright"][2]), (0x3a, 0x3a, 0x3c))
        self.assertEqual(tuple(round(c * 255) for c in got["bright"][3][:3]), (0x85, 0x69, 0x0f))
        self.assertNotEqual(got["dark"][3], got["bright"][3])


@unittest.skipUnless((MODERN.is_dir() and (PREVIEW / "render_real.py").is_file()), "preview tooling absent")
class BrightRenderTests(unittest.TestCase):
    """Render the real pages in bright and look for dark-hardcoded surfaces."""

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ)
        for script in ("render_real.py", "render_extra.py"):
            r = subprocess.run([sys.executable, str(PREVIEW / script), "bright"], env=env,
                               capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                raise AssertionError(f"{script} failed:\n{r.stdout[-800:]}\n{r.stderr[-800:]}")

    def _dark_fraction(self, name, skip=None):
        from PIL import Image
        im = Image.open(PREVIEW / "bright" / "_real" / f"{name}.png").convert("L")
        w, h = im.size
        px = im.load()
        dark = tot = 0
        for y in range(0, h, 2):
            for x in range(0, w, 2):
                if skip and skip[0] <= x / w < skip[2] and skip[1] <= y / h < skip[3]:
                    continue
                tot += 1
                dark += px[x, y] < 60
        return dark / tot

    def test_no_dark_surfaces(self):
        art = (0.05, 0.13, 0.95, 0.65)   # cover art box as frame fractions (art is dark by nature)
        limits = {"player": art, "osd": art, "album": (0.0, 0.0, 0.58, 0.33), "library": None, "sound": None,
                  "eq": None, "qs": None, "player-bio": None, "player-album": None, "player-spectrum": None,
                  "search": None, "settings-hub": None, "display": None, "wifi": None}
        for name, skip in limits.items():
            with self.subTest(page=name):
                self.assertLess(self._dark_fraction(name, skip), 0.08, f"{name} has large dark areas in bright mode")

    def test_corners_are_light(self):
        from PIL import Image
        for name in ("player", "album", "library", "sound", "eq", "search", "settings-hub", "theme"):
            im = Image.open(PREVIEW / "bright" / "_real" / f"{name}.png").convert("L")
            w, h = im.size
            for xy in ((3, 3), (w - 4, 3), (w // 2, h - 40)):
                with self.subTest(page=name, at=xy):
                    self.assertGreater(im.getpixel(xy), 200)

    def test_contact_sheets_written(self):
        for n in ("contact.png", "extra-contact.png", "player.png", "album.png", "player-spectrum.png"):
            self.assertTrue((PREVIEW / "bright" / "_real" / n).is_file(), n)


if __name__ == "__main__":
    unittest.main()
