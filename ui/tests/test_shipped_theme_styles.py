"""The shipped Tokyo Night and Midnight Gold manifests (capstan-repo recipes).

Tokyo Night uses named pads and IBM Plex Sans like the gold themes, but
Regular (400) for content, and ships the Plex files plus OFL. Its dim text
colour is lifted to WCAG AA on its cards. A toggle theme on top of Tokyo Night
(the boxed-toggle fixture; Retro 82 until 0.8.0) keeps its own toggles and
DejaVu Sans Mono. Skipped when the public repo checkout is not next to this tree.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from capstan_ui import theme
from testsupport.paths import BOXED_TOGGLE, FIXTURES, repo_packages

PKGS = repo_packages()
TOKYO = PKGS / "capstan-theme-tokyo-night" / "files"
GOLD = PKGS / "capstan-theme-midnight-gold" / "theme"


def _lum(h: str) -> float:
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


@unittest.skipUnless((TOKYO / "theme.toml").is_file(),
                     "capstan-repo theme recipes not available")
class ShippedThemeStyleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="shipped-themes-")
        root = Path(self._tmp)
        # The boxed-toggle fixture inherits tokyo-night: the same chain Retro 82 had.
        for name, src in (("tokyo-night", TOKYO), ("midnight-gold", GOLD), (BOXED_TOGGLE, FIXTURES / BOXED_TOGGLE)):
            if (src / "theme.toml").is_file():
                (root / name).mkdir()
                shutil.copy2(src / "theme.toml", root / name / "theme.toml")
        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEMES_DIR"] = str(root)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        self.root = root

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _sig(self, name):
        th = theme.load_theme(self.root / name)
        return (th.control_style, th.type_offset(), th.font_family,
                th.type_weight("body"), th.type_weight("title"), th.type_weight("content"))

    def test_tokyo_night_pads_and_plex(self):
        self.assertEqual(self._sig("tokyo-night"), ("pads", 4, "IBM Plex Sans", 400, 500, 400))

    def test_boxed_toggle_on_tokyo_night_keeps_toggles_and_dejavu(self):
        """A toggle theme that inherits tokyo-night must pin toggles and DejaVu
        Sans Mono itself or it would pick up pads and Plex (what Retro 82
        checked until 0.8.0; the boxed layout now lives in the fixture)."""
        # (type offset 4: the 0.8.0 layout template's, whatever the control style)
        self.assertEqual(self._sig(BOXED_TOGGLE), ("toggle", 4, "DejaVu Sans Mono", 400, 700, 400))

    def test_tokyo_night_matches_gold_setup_but_regular_content(self):
        if not (self.root / "midnight-gold").is_dir():
            self.skipTest("midnight-gold recipe not available")
        tn, mg = self._sig("tokyo-night"), self._sig("midnight-gold")
        self.assertEqual(tn[:5], mg[:5])
        self.assertEqual((tn[5], mg[5]), (400, 300))

    def test_tokyo_night_dim_text_reaches_aa_on_cards(self):
        import tomllib

        add = tomllib.loads((TOKYO.parent / "capstan-additions.toml").read_text())
        dim = add["dark_foreground"]
        surface, bg, fg = "#24283b", "#1a1b26", "#a9b1d6"   # Omarchy v4.5.0 tokyo-night
        self.assertGreaterEqual(_contrast(dim, surface), 4.5)
        self.assertGreaterEqual(_contrast(dim, bg), 4.5)
        self.assertGreaterEqual(_contrast(fg, dim), 1.4, "dim must stay clearly dimmer than text")
        # Same blue-grey family as upstream #565f89 (hue ~230).
        import colorsys
        r, g, b = (int(dim[i:i + 2], 16) / 255 for i in (1, 3, 5))
        self.assertAlmostEqual(colorsys.rgb_to_hls(r, g, b)[0] * 360, 230, delta=6)

    def test_tokyo_night_ships_plex_and_ofl(self):
        fonts = TOKYO / "fonts"
        for f in ("IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf", "IBMPlexSans-Light.ttf", "OFL.txt"):
            self.assertTrue((fonts / f).is_file(), f)
        gold = GOLD / "fonts"
        if gold.is_dir():
            for f in fonts.iterdir():
                self.assertEqual(f.read_bytes(), (gold / f.name).read_bytes(), f.name)
        recipe = (TOKYO.parent / "generate-theme.py").read_text()
        self.assertIn('files_dir / "fonts"', recipe)
        self.assertIn("OFL", (TOKYO.parent / "PKGBUILD").read_text())


if __name__ == "__main__":
    unittest.main()
