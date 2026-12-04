"""Cover match v3, dark-cover rule (2026-11-23): a cover that is mostly near-black
gets a black page (dark and bright mode) with the theme's accents, instead of a
ground built from its small vivid detail; 45-60 % near-black blends toward black."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from capstan_ui import covercolor as CC


def _cover(black: float, colour=(230, 90, 20), size=40) -> str:
    """A cover with `black` of its rows near-black (#080808) and the rest one vivid colour."""
    from PIL import Image

    im = Image.new("RGB", (size, size), colour)
    rows = round(size * black)
    for y in range(rows):
        for x in range(size):
            im.putpixel((x, y), (8, 8, 8))
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    im.save(path)
    return path


class DarkCoverRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.paths: list[str] = []

    def tearDown(self) -> None:
        for p in self.paths:
            os.unlink(p)

    def cover(self, black, **kw):  # noqa: ANN001, ANN003, ANN202
        p = _cover(black, **kw)
        self.paths.append(p)
        return p

    def test_share_and_weight(self):
        px = CC.load_pixels(self.cover(0.70))
        self.assertAlmostEqual(CC.black_share(px), 0.70, delta=0.03)
        self.assertEqual(CC.black_weight(px), 1.0)
        self.assertEqual(CC.black_weight(CC.load_pixels(self.cover(0.30))), 0.0)
        w = CC.black_weight(CC.load_pixels(self.cover(0.53)))
        self.assertGreater(w, 0.0)
        self.assertLess(w, 1.0)

    def test_mostly_black_cover_is_pure_black_in_both_modes(self):
        p = self.cover(0.70)
        for tone in ("v3-dark", "v3-bright"):
            with self.subTest(tone=tone):
                sc = CC.extract_v3(p, tone)
                self.assertTrue(CC.is_black_scheme(sc))
                self.assertEqual(CC.encode(sc[0]), "#000000")
                self.assertGreaterEqual(CC.contrast(sc[1], sc[0]), 7.0)
                self.assertGreaterEqual(CC.contrast(sc[2], sc[0]), 4.5)
                self.assertEqual(CC.decode(CC.encode(sc))[0], (0.0, 0.0, 0.0))  # survives the cache text

    def test_mostly_black_grey_cover_is_black_too(self):
        """Before: grey / monochrome -> theme page (light in bright mode)."""
        p = self.cover(0.85, colour=(200, 200, 200))
        self.assertTrue(CC.is_black_scheme(CC.extract_v3(p, "v3-bright")))

    def test_controls_keep_their_colour(self):
        p = self.cover(0.30)
        px = CC.load_pixels(p)
        for dark in (True, False):
            self.assertEqual(CC.v3_scheme(px, dark), CC._v3_scheme(px, dark))
            self.assertFalse(CC.is_black_scheme(CC.v3_scheme(px, dark)))

    def test_soft_zone_darkens_monotonically(self):
        last = None
        for share in (0.40, 0.50, 0.55, 0.60):
            px = CC.load_pixels(self.cover(share))
            sc = CC.v3_scheme(px, True)
            L = CC.srgb_to_oklab(sc[0])[0]
            if last is not None:
                self.assertLessEqual(L, last + 1e-6, share)
            last = L
        self.assertLess(last, 0.01)

    def test_soft_zone_keeps_text_contrast(self):
        px = CC.load_pixels(self.cover(0.52))
        for dark in (True, False):
            sc = CC.v3_scheme(px, dark)
            for stop in (sc[0], sc[6], sc[7]):
                self.assertGreaterEqual(CC.contrast(sc[1], stop), 4.5)

    def test_black_page_uses_the_theme_accents(self):
        from capstan_player_ui import covermatch

        base = covermatch.theme_palette()
        pal = covermatch.cover_palette(CC.black_scheme(), base)
        self.assertEqual(pal["GOLD"], base["GOLD"])
        self.assertEqual(tuple(pal["FULL_BG"]), (0.0, 0.0, 0.0))
        self.assertEqual(tuple(pal["FULL_BG_TOP"]), (0.0, 0.0, 0.0))
        self.assertEqual(tuple(pal["FULL_BG_BOTTOM"]), (0.0, 0.0, 0.0))

    def test_no_glow_on_a_black_page(self):
        p = self.cover(0.70)
        d = tempfile.mkdtemp()
        cache = CC.ColorCache(os.path.join(d, "covercolor.json"))
        with mock.patch.object(CC, "V3_GLOW", True), mock.patch.object(CC, "TONE", "v3-dark"), \
                mock.patch.object(CC, "glow_tile", side_effect=AssertionError("glow on black")):
            sc = CC.cover_color(p, cache)
        self.assertTrue(CC.is_black_scheme(sc))

    def test_cache_version_bumped(self):
        self.assertGreaterEqual(CC.VERSION, 2)


if __name__ == "__main__":
    unittest.main()
