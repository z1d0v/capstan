"""Match background to cover (modern): extractor contrast, grey fallback,
per-cover cache, worker, cross-fade, palette, render scope and the settings
toggle. All colours are computed by the device code from the cover file."""
from __future__ import annotations

import json
import math
import os
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import cairo

from capstan_ui import covercolor as CC
from capstan_ui import playerprefs as PP
from testsupport.paths import dev_theme, dev_themes_dir  # noqa: E402


def write_png(path: Path, regions: list[tuple[tuple[float, float, float], float]], size: int = 120) -> Path:
    """Horizontal bands: [(rgb, fraction), ...]."""
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
    cr = cairo.Context(surf)
    y = 0.0
    for rgb, frac in regions:
        cr.set_source_rgb(*rgb)
        cr.rectangle(0, y, size, frac * size + 1)
        cr.fill()
        y += frac * size
    surf.write_to_png(str(path))
    return path


def hue_deg(c) -> float:  # noqa: ANN001
    L, a, b = CC.srgb_to_oklab(c)
    return math.degrees(math.atan2(b, a)) % 360


class ContrastTests(unittest.TestCase):
    def test_every_background_meets_text_contrast(self):
        rnd = random.Random(7)
        for _ in range(600):
            c = (rnd.random(), rnd.random(), rnd.random())
            lab = CC.srgb_to_oklab(c)
            if math.hypot(lab[1], lab[2]) < CC.GREY_C:
                continue
            bg = CC.background_for(lab)
            self.assertGreaterEqual(CC.contrast(CC.PURE_WHITE, bg), CC.PRIMARY_MIN, (c, bg))
            self.assertGreaterEqual(CC.contrast(CC.secondary(bg), bg), CC.SECONDARY_MIN, (c, bg))
            self.assertTrue(all(0.0 <= x <= 1.0 for x in bg))
            L, a, b = CC.srgb_to_oklab(bg)
            self.assertLessEqual(L, CC.L_MAX + 0.005)
            self.assertLessEqual(math.hypot(a, b), CC.C_CAP + 0.005)

    def test_bright_yellow_cover_is_darkened_but_keeps_its_hue(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "y.png", [((1.0, 0.9, 0.1), 1.0)])
            bg = CC.extract(str(p))
        self.assertIsNotNone(bg)
        self.assertTrue(CC.text_ok(bg))
        self.assertLess(abs(hue_deg(bg) - hue_deg((1.0, 0.9, 0.1))), 25)

    def test_dominant_colour_wins_by_area_and_chroma(self):
        with tempfile.TemporaryDirectory() as td:
            # 60% near-black, 30% orange, 10% white text: orange wins (black / white ignored)
            p = write_png(Path(td) / "o.png", [((0.02, 0.02, 0.02), 0.6), ((0.95, 0.45, 0.1), 0.3),
                                                ((1.0, 1.0, 1.0), 0.1)])
            bg = CC.extract(str(p))
        self.assertIsNotNone(bg)
        self.assertLess(abs(hue_deg(bg) - hue_deg((0.95, 0.45, 0.1))), 20)


class ToneTests(unittest.TestCase):
    def test_default_tone_is_v3_flat_no_glow(self):
        self.assertEqual(CC.TONE, "v3")
        self.assertEqual(CC.V3_DARK_STEP, -0.12)
        self.assertFalse(CC.V3_GLOW)
        self.assertFalse(CC.V3_BRIGHT_GRADIENT)

    def test_every_tone_meets_its_targets(self):
        rnd = random.Random(11)
        for tone, spec in CC.TONES.items():
            ink = CC.PURE_WHITE if spec["ink"] == "white" else CC.DARK_INK
            for _ in range(200):
                lab = CC.srgb_to_oklab((rnd.random(), rnd.random(), rnd.random()))
                if math.hypot(lab[1], lab[2]) < CC.GREY_C:
                    continue
                bg = CC.background_for(lab, tone)
                self.assertEqual(CC.ink_for(bg), ink, (tone, bg))
                self.assertGreaterEqual(CC.contrast(ink, bg), spec["primary"], (tone, bg))
                self.assertGreaterEqual(CC.contrast(CC.secondary(bg), bg), spec["secondary"], (tone, bg))

    def test_mode_tone_follows_theme_mode(self):
        class Th:
            def __init__(self, mode):
                self.mode = mode

        with mock.patch("capstan_ui.theme.current", return_value=Th("light")):
            self.assertEqual(CC.resolve_tone("mode"), "bright")
        with mock.patch("capstan_ui.theme.current", return_value=Th("dark")):
            self.assertEqual(CC.resolve_tone("mode"), "mood")
        self.assertEqual(CC.resolve_tone("nonsense"), "current")

    def test_mood_is_darker_and_bright_is_light(self):
        lab = CC.srgb_to_oklab((0.8, 0.3, 0.2))
        self.assertLess(CC.srgb_to_oklab(CC.background_for(lab, "mood"))[0], 0.27)
        self.assertGreater(CC.srgb_to_oklab(CC.background_for(lab, "bright"))[0], 0.88)

    def test_cache_key_carries_the_tone(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "c.png", [((0.9, 0.2, 0.1), 1.0)])
            a = CC.cache_key(str(p))
            with mock.patch.object(CC, "TONE", "soft"):
                self.assertNotEqual(a, CC.cache_key(str(p)))

    def test_bright_pastel_keeps_dark_gold_for_graphics(self):
        from capstan_player_ui import covermatch as CM

        bg = CC.background_for(CC.srgb_to_oklab((0.8, 0.3, 0.2)), "bright")
        gold, dark_gold = (0.79, 0.64, 0.15), (0.52, 0.41, 0.06)  # modern bright #c9a227 / #85690f
        fill, text = CM.accents_for(bg, gold, dark_gold, CC.ink_for(bg))
        self.assertEqual(fill, dark_gold)
        self.assertGreaterEqual(CC.contrast(fill, bg), 3.0)
        self.assertGreaterEqual(CC.contrast(text, bg), 4.5)


class V2Tests(unittest.TestCase):
    def covers(self, td):
        return [
            write_png(Path(td) / "orange.png", [((0.95, 0.55, 0.1), 0.6), ((0.8, 0.1, 0.1), 0.4)]),
            write_png(Path(td) / "blue.png", [((0.1, 0.2, 0.7), 0.7), ((0.9, 0.5, 0.2), 0.3)]),
            write_png(Path(td) / "yellow.png", [((0.95, 0.85, 0.2), 1.0)]),
            write_png(Path(td) / "teal.png", [((0.0, 0.5, 0.55), 0.8), ((0.02, 0.02, 0.02), 0.2)]),
        ]

    def test_roles_meet_contrast_both_modes(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                for tone in CC.V2_TONES:
                    sc = CC.extract_scheme(str(p), tone)
                    self.assertIsNotNone(sc, (p.name, tone))
                    bg, fg, dim, acc, acc_text, bar = sc
                    self.assertGreaterEqual(CC.contrast(fg, bg), 7.0, (p.name, tone))
                    self.assertGreaterEqual(CC.contrast(dim, bg), 4.5, (p.name, tone))
                    self.assertGreaterEqual(CC.contrast(acc_text, bg), 4.5, (p.name, tone))
                    self.assertGreaterEqual(CC.contrast(bar, bg), 3.0, (p.name, tone))
                    self.assertGreaterEqual(abs(CC.apca(fg, bg)), 75, (p.name, tone))

    def test_dark_is_deep_but_chromatic_and_never_brown(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                L, C, h = CC._lch(CC.extract_scheme(str(p), "v2-dark")[0])
                self.assertTrue(0.25 <= L <= 0.36, (p.name, L))
                self.assertGreaterEqual(C, 0.04, p.name)
                self.assertFalse(45 <= h <= 100 and C < CC.MUDDY_C, (p.name, h, C))
                self.assertFalse(CC.disliked(L, C, h), p.name)

    def test_bright_is_light_but_tinted(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                L, C, h = CC._lch(CC.extract_scheme(str(p), "v2-bright")[0])
                self.assertGreater(L, 0.9, p.name)
                self.assertGreaterEqual(C, 0.025, p.name)

    def test_background_is_a_supporting_tone_not_the_dominant(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "two.png", [((0.1, 0.2, 0.75), 0.7), ((0.85, 0.2, 0.15), 0.3)])
            cands = CC.score_candidates(CC.load_pixels(str(p)))
            self.assertGreaterEqual(len(cands), 2)
            self.assertGreater(CC.hue_diff(cands[0][3], cands[1][3]), 60)
            src, why = CC.secondary_source(cands, dark=False)
            self.assertEqual(why, "cover's 2nd colour")
            bg = CC.extract_scheme(str(p), "v2-bright")[0]
            self.assertLess(CC.hue_diff(CC._lch(bg)[2], src[3]), 25)
            self.assertGreater(CC.hue_diff(CC._lch(bg)[2], cands[0][3]), 60)

    def test_one_colour_cover_uses_its_secondary_palette(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "one.png", [((0.2, 0.3, 0.8), 1.0)])
            cands = CC.score_candidates(CC.load_pixels(str(p)))
            self.assertEqual(CC.secondary_source(cands)[1], "secondary palette of the dominant")

    def test_grey_cover_falls_back(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "g.png", [((i / 10, i / 10, i / 10), 0.1) for i in range(10)])
            self.assertIsNone(CC.extract_scheme(str(p), "v2-dark"))

    def test_mode_aware_resolution_and_cache_roundtrip(self):
        class Th:
            def __init__(self, mode):
                self.mode = mode

        with mock.patch("capstan_ui.theme.current", return_value=Th("light")):
            self.assertEqual(CC.resolve_tone("v2"), "v2-bright")
        with mock.patch("capstan_ui.theme.current", return_value=Th("dark")):
            self.assertEqual(CC.resolve_tone("v2"), "v2-dark")
        with tempfile.TemporaryDirectory() as td:
            p = self.covers(td)[0]
            cache = CC.ColorCache(Path(td) / "c.json")
            with mock.patch.object(CC, "TONE", "v2"), \
                    mock.patch("capstan_ui.theme.current", return_value=Th("dark")):
                a = CC.cover_color(str(p), cache)
                self.assertEqual(len(a), 6)
                fresh = CC.ColorCache(Path(td) / "c.json")
                with mock.patch.object(CC, "extract_scheme", side_effect=AssertionError("again")):
                    b = CC.cover_color(str(p), fresh)
            self.assertEqual(CC.encode(a), CC.encode(b))

    def test_gold_is_only_checked(self):
        from capstan_player_ui import covermatch as CM

        with tempfile.TemporaryDirectory() as td:
            p = self.covers(td)[1]
            sc = CC.extract_scheme(str(p), "v2-dark")
            gold = (0.70, 0.60, 0.42)
            report = CC.gold_check(sc[0], gold, gold)
            self.assertIn(report["relation"], ("analogous", "complementary", "neutral"))
            self.assertEqual(CC.extract_scheme(str(p), "v2-dark"), sc)  # unchanged by the check
            pal = CM.cover_palette(sc)
            self.assertEqual(pal["FULL_BG"], sc[0])
            self.assertEqual(pal["GOLD_TEXT"], sc[4])
            with mock.patch.object(CC, "V2_ACCENT", "gold"):
                gpal = CM.cover_palette(sc, {**CM.theme_palette(), "GOLD": gold, "GOLD_TEXT": gold})
            self.assertEqual(gpal["FULL_BG"], sc[0])
            if report["reads"]:
                self.assertEqual(gpal["GOLD_TEXT"], gold)


class V3Tests(unittest.TestCase):
    def covers(self, td):
        return [
            write_png(Path(td) / "orange.png", [((0.95, 0.55, 0.1), 0.6), ((0.8, 0.1, 0.1), 0.4)]),
            write_png(Path(td) / "blue.png", [((0.1, 0.2, 0.7), 0.7), ((0.9, 0.5, 0.2), 0.3)]),
            write_png(Path(td) / "yellow.png", [((0.95, 0.85, 0.2), 1.0)]),
            write_png(Path(td) / "pastel.png", [((0.80, 0.86, 0.95), 0.7), ((0.95, 0.85, 0.88), 0.3)]),
            write_png(Path(td) / "darkteal.png", [((0.0, 0.25, 0.28), 0.8), ((0.02, 0.02, 0.02), 0.2)]),
        ]

    def test_roles_meet_contrast_on_every_gradient_stop(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                for tone in CC.V3_TONES:
                    sc = CC.extract_v3(str(p), tone)
                    self.assertIsNotNone(sc, (p.name, tone))
                    self.assertEqual(len(sc), 8)
                    bg, fg, dim, acc, _at, bar, top, bot = sc
                    dark = tone.endswith("-dark")
                    for stop in (bg, top, bot):
                        self.assertGreaterEqual(CC.contrast(fg, stop), 7.0 if dark else 5.5, (p.name, tone))
                        self.assertGreaterEqual(CC.contrast(dim, stop), 4.5 if dark else 3.0, (p.name, tone))
                        self.assertGreaterEqual(CC.contrast(acc, stop), 4.5 if dark else 3.0, (p.name, tone))
                        self.assertGreaterEqual(CC.contrast(bar, stop), 3.0, (p.name, tone))

    def test_background_keeps_the_cover_hue(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                px = CC.load_pixels(str(p))
                h, _c = CC.v3_seed(CC.cover_character(px))
                for dark in (True, False):
                    bh = CC._lch(CC.v3_scheme(px, dark)[0])[2]
                    # warm hues (40-110) may turn toward red on purpose (amber in the
                    # dark, more at depth); everything else keeps its hue
                    limit = 22.0 + (CC.V3_DEEP_WARM_DEG if (dark and 40.0 <= h <= 110.0) else 0.0)
                    self.assertLess(CC.hue_diff(bh, h), limit, (p.name, dark))

    def test_character_pale_cover_soft_vivid_cover_rich(self):
        with tempfile.TemporaryDirectory() as td:
            orange, _b, _y, pastel, _t = self.covers(td)
            vivid = CC._lch(CC.extract_v3(str(orange), "v3-dark")[0])[1]
            soft = CC._lch(CC.extract_v3(str(pastel), "v3-dark")[0])[1]
            self.assertGreater(vivid, soft + 0.03)
            self.assertGreaterEqual(soft, CC.V3_DARK_C[0] - 1e-6)

    def test_light_cover_gets_deeper_ground_than_dark_cover(self):
        with tempfile.TemporaryDirectory() as td:
            _o, _b, _y, pastel, teal = self.covers(td)
            lp = CC._lch(CC.extract_v3(str(pastel), "v3-dark")[0])[0]
            lt = CC._lch(CC.extract_v3(str(teal), "v3-dark")[0])[0]
            self.assertLess(lp, lt)

    def test_gradient_is_gentle_and_light_from_above(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                for tone, grad in (("v3-dark", False), ("v3-bright", True)):
                    with mock.patch.object(CC, "V3_BRIGHT_GRADIENT", grad):
                        bg, *_r, top, bot = CC.extract_v3(str(p), tone)
                    Lm, Lt, Lb = CC._lch(bg)[0], CC._lch(top)[0], CC._lch(bot)[0]
                    self.assertTrue(Lb < Lm < Lt, (p.name, tone))
                    self.assertLess(Lt - Lb, 0.08)
                    self.assertLess(CC.hue_diff(CC._lch(top)[2], CC._lch(bot)[2]), 2 * CC.V3_GRAD_DH + 25)

    def test_flat_option_and_bright_mode_band(self):
        with tempfile.TemporaryDirectory() as td:
            p = self.covers(td)[1]
            with mock.patch.object(CC, "V3_GRADIENT", False):
                bg, *_r, top, bot = CC.extract_v3(str(p), "v3-dark")
                self.assertEqual(top, bg)
                self.assertEqual(bot, bg)
                self.assertEqual(CC._scheme_salt(), "|flat")
            L, C, _h = CC._lch(CC.extract_v3(str(p), "v3-bright")[0])
            self.assertTrue(0.40 <= L <= 0.55, L)   # Tidal-like mid-tone, not white based
            self.assertTrue(0.06 <= C <= 0.15, C)

    def test_bright_is_flat_and_punchy_by_default(self):
        """Tidal-like: one flat fill, chroma near the gamut edge, white text >= 6:1."""
        self.assertFalse(CC.V3_BRIGHT_GRADIENT)
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                bg, *_r, top, bot = CC.extract_v3(str(p), "v3-bright")
                self.assertEqual(top, bg, p.name)
                self.assertEqual(bot, bg, p.name)
                self.assertGreaterEqual(CC.contrast(CC.PURE_WHITE, bg), CC.V3_BRIGHT_WHITE - 1e-6, p.name)
                L, C, h = CC._lch(bg)
                self.assertTrue(0.35 <= L <= 0.52, (p.name, L))
                self.assertLessEqual(C, CC.gamut_max_c(L, h) + 1e-3, p.name)

    def test_bright_is_a_lighter_more_vivid_mid_tone_with_white_text(self):
        with tempfile.TemporaryDirectory() as td:
            for p in self.covers(td):
                b, d = CC.extract_v3(str(p), "v3-bright"), CC.extract_v3(str(p), "v3-dark")
                Lb, Cb, _ = CC._lch(b[0])
                Ld, Cd, _ = CC._lch(d[0])
                self.assertGreater(Lb, Ld, p.name)
                self.assertGreaterEqual(Cb, Cd - 1e-6, p.name)
                self.assertLess(Lb, 0.6, p.name)
                for stop in (b[0], b[6], b[7]):
                    self.assertGreaterEqual(CC.contrast(CC.PURE_WHITE, stop), 6.0 - 1e-6, p.name)

    def test_vivid_yellow_never_goes_olive_in_the_dark(self):
        with tempfile.TemporaryDirectory() as td:
            p = self.covers(td)[2]
            L, C, h = CC._lch(CC.extract_v3(str(p), "v3-dark")[0])
            self.assertFalse(CC.disliked(L, C, h))
            self.assertLess(h, 95.0)

    def test_palette_and_render_gradient(self):
        from capstan_player_ui import covermatch as CM

        with tempfile.TemporaryDirectory() as td:
            sc = CC.extract_v3(str(self.covers(td)[0]), "v3-dark")
            pal = CM.cover_palette(sc)
            self.assertEqual(pal["FULL_BG_TOP"], sc[6])
            self.assertEqual(pal["FULL_BG_BOTTOM"], sc[7])
            base = CM.theme_palette()
            self.assertEqual(base["FULL_BG_TOP"], base["FULL_BG"])
            mid = CM.blend(base, pal, 0.5)
            self.assertEqual(set(mid), set(CM.NAMES))
            back = CC.decode(CC.encode(sc))
            self.assertEqual(len(back), 8)
            self.assertEqual(CC.encode(back), CC.encode(sc))

    def test_oklab_crossfade_has_no_grey_dip(self):
        blue, orange = (0.1, 0.25, 0.75), (0.85, 0.45, 0.1)
        mid_ok = CC._lch(CC.mix_ok(blue, orange, 0.5))[1]
        mid_rgb = CC._lch(CC.mix(blue, orange, 0.5))[1]
        self.assertGreater(mid_ok, mid_rgb)
        self.assertEqual(CC.mix_ok(blue, orange, 0.0), CC.mix_ok(blue, blue, 0.3))

    def test_resolves_by_mode_and_default_unchanged(self):
        class Th:
            def __init__(self, mode):
                self.mode = mode

        with mock.patch("capstan_ui.theme.current", return_value=Th("light")):
            self.assertEqual(CC.resolve_tone("v3"), "v3-bright")
        with mock.patch("capstan_ui.theme.current", return_value=Th("dark")):
            self.assertEqual(CC.resolve_tone("v3"), "v3-dark")
            self.assertEqual(CC.resolve_tone(), "v3-dark")   # the default follows the mode
        self.assertEqual(CC.TONE, "v3")

    def test_grey_cover_falls_back(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "g.png", [((i / 10, i / 10, i / 10), 0.1) for i in range(10)])
            self.assertIsNone(CC.extract_v3(str(p), "v3-dark"))


class BrandMarkTests(unittest.TestCase):
    """The Capstan brand mark is untouchable: cover match never recolours,
    tints, swaps or fades it, in any TONE, mode or cover (settled or mid-fade)."""

    def test_logo_pixels_identical_with_cover_match_on_and_off(self):
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[1]
        modern = dev_themes_dir() / "modern"
        if not modern.is_dir():
            self.skipTest("modern theme not in the dev tree")
        with tempfile.TemporaryDirectory() as td:
            covers = [
                write_png(Path(td) / "orange.png", [((0.95, 0.55, 0.1), 0.6), ((0.8, 0.1, 0.1), 0.4)]),
                write_png(Path(td) / "blue.png", [((0.1, 0.2, 0.7), 0.7), ((0.9, 0.5, 0.2), 0.3)]),
                write_png(Path(td) / "yellow.png", [((0.95, 0.85, 0.2), 1.0)]),
                write_png(Path(td) / "pastel.png", [((0.80, 0.86, 0.95), 0.7), ((0.95, 0.85, 0.88), 0.3)]),
                write_png(Path(td) / "gold.png", [((0.70, 0.60, 0.42), 1.0)]),
            ]
            preview = root / "dev" / "preview" / "modern" / "covermatch" / "covers"
            if preview.is_dir():
                covers += sorted(preview.iterdir())
            env = {k: v for k, v in os.environ.items() if k not in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE")}
            r = subprocess.run([sys.executable, str((Path(__file__).parent / "testsupport" / "logo_untouched_check.py")),
                                str(modern), *map(str, covers)], capture_output=True, text=True, env=env, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        res = json.loads(r.stdout.strip().splitlines()[-1])
        if not res.get("no_header_w"):
            self.assertGreater(res["logo_px"], 20)
        self.assertGreater(res["checked"], 20 if res.get("no_header_w") else 100)
        self.assertEqual(res["failures"], [])


class GlowTests(unittest.TestCase):
    """v3 glow (V3_GLOW): cached with the colour, painted behind the cover only,
    every text role keeps its contrast target over it, and the Capstan mark
    and header band are untouched."""

    def test_glow_tile_cached_and_clamped(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_png(Path(td) / "orange.png", [((0.95, 0.55, 0.1), 0.6), ((0.98, 0.95, 0.9), 0.4)])
            cache = CC.ColorCache(Path(td) / "c.json")
            with mock.patch.object(CC, "TONE", "v3-bright"), mock.patch.object(CC, "V3_GLOW", True):
                value = CC.cover_color(str(p), cache)
                tile = CC.glow_lookup(str(p), cache)
                self.assertIsNotNone(tile)
                self.assertEqual(len(tile), CC.V3_GLOW_TILE ** 2)
                targets = CC.glow_targets(value, False)
                for px in tile:
                    for a in (CC.V3_GLOW_ALPHA, CC.V3_GLOW_ALPHA / 2):
                        for role, t in targets:
                            self.assertGreaterEqual(CC.contrast(role, CC._over(value[0], px, a)), t - 1e-6)
                # the salt keys the glow: switching it off never reads a glow tile
                with mock.patch.object(CC, "V3_GLOW", False):
                    self.assertIsNone(CC.glow_lookup(str(p), cache))
            with mock.patch.object(CC, "TONE", "current"):
                self.assertIsNone(CC.glow_lookup(str(p), cache))

    def test_glow_keeps_text_contrast_and_logo_untouched(self):
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[1]
        modern = dev_themes_dir() / "modern"
        if not modern.is_dir():
            self.skipTest("modern theme not in the dev tree")
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed (the glow needs it)")
        with tempfile.TemporaryDirectory() as td:
            covers = [
                write_png(Path(td) / "orange.png", [((0.95, 0.55, 0.1), 0.6), ((0.98, 0.95, 0.9), 0.4)]),
                write_png(Path(td) / "blue.png", [((0.1, 0.2, 0.7), 0.7), ((0.9, 0.5, 0.2), 0.3)]),
                write_png(Path(td) / "yellow.png", [((0.95, 0.85, 0.2), 1.0)]),
                write_png(Path(td) / "pastel.png", [((0.80, 0.86, 0.95), 0.7), ((0.95, 0.85, 0.88), 0.3)]),
            ]
            preview = root / "dev" / "preview" / "modern" / "covermatch" / "covers"
            if preview.is_dir():
                covers += sorted(preview.iterdir())
            env = {k: v for k, v in os.environ.items() if k not in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE")}
            r = subprocess.run([sys.executable, str((Path(__file__).parent / "testsupport" / "glow_check.py")),
                                str(modern), *map(str, covers)], capture_output=True, text=True, env=env, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        res = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(res["failures"], [])
        self.assertGreaterEqual(res["checked"], 8)
        self.assertEqual(res["glow_painted"], res["checked"])
        self.assertGreater(res["glow_px"], 50)
        if not res.get("no_header_w"):   # no header W on player pages since 2026-11-23
            self.assertGreater(res["logo_px"], 20)
        self.assertGreaterEqual(res["worst"], 0.999)


class FallbackTests(unittest.TestCase):
    def test_grey_and_monochrome_covers_fall_back(self):
        with tempfile.TemporaryDirectory() as td:
            grey = write_png(Path(td) / "g.png", [((i / 10, i / 10, i / 10), 0.1) for i in range(10)])
            mono = write_png(Path(td) / "m.png", [((0.0, 0.0, 0.0), 0.5), ((1.0, 1.0, 1.0), 0.5)])
            # a tiny touch of colour (3%) on grey is still a grey cover
            speck = write_png(Path(td) / "s.png", [((0.5, 0.5, 0.5), 0.97), ((0.9, 0.1, 0.1), 0.03)])
            for p in (grey, mono, speck):
                self.assertIsNone(CC.extract(str(p)), p.name)

    def test_unreadable_cover_is_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.jpg"
            bad.write_bytes(b"not an image")
            self.assertIsNone(CC.extract(str(bad)))
            self.assertIsNone(CC.cover_color(str(Path(td) / "missing.png"), CC.ColorCache(Path(td) / "c.json")))

    def test_fallback_palette_is_the_theme(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui import covermatch as CM

        st = UIState()
        st.cover_match = True
        st.cover_fade.set(None, time.monotonic(), animate=False)
        self.assertIsNone(CM.palette(st))


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.cover = write_png(self.dir / "cover.png", [((0.2, 0.4, 0.8), 1.0)])
        self.cache = CC.ColorCache(self.dir / "cache" / CC.CACHE_FILE)
        tone = mock.patch.object(CC, "TONE", "current")   # cache mechanics, v1 single colour
        tone.start()
        self.addCleanup(tone.stop)

    def tearDown(self):
        self.td.cleanup()

    def test_v3_default_scheme_is_cached_and_not_decoded_again(self):
        with mock.patch.object(CC, "TONE", "v3"):
            first = CC.cover_color(str(self.cover), self.cache)
            self.assertIsNotNone(first)
            self.assertEqual(len(first), 8)
            fresh = CC.ColorCache(self.dir / "cache" / CC.CACHE_FILE)
            with mock.patch.object(CC, "extract_v3", side_effect=AssertionError("decoded again")):
                again = CC.cover_color(str(self.cover), fresh)
            self.assertEqual(CC.encode(again), CC.encode(first))

    def test_second_lookup_does_not_decode(self):
        first = CC.cover_color(str(self.cover), self.cache)
        self.assertIsNotNone(first)
        data = json.loads((self.dir / "cache" / CC.CACHE_FILE).read_text())
        self.assertEqual(list(data.values()), [CC.to_hex(first)])
        fresh = CC.ColorCache(self.dir / "cache" / CC.CACHE_FILE)  # as after a restart
        with mock.patch.object(CC, "extract", side_effect=AssertionError("decoded again")):
            again = CC.cover_color(str(self.cover), fresh)
        self.assertEqual(CC.to_hex(again), CC.to_hex(first))

    def test_grey_result_is_cached_too(self):
        grey = write_png(self.dir / "grey.png", [((0.5, 0.5, 0.5), 1.0)])
        self.assertIsNone(CC.cover_color(str(grey), self.cache))
        with mock.patch.object(CC, "extract", side_effect=AssertionError("decoded again")):
            self.assertIsNone(CC.cover_color(str(grey), self.cache))

    def test_new_cover_file_invalidates(self):
        a = CC.cover_color(str(self.cover), self.cache)
        write_png(self.cover, [((0.9, 0.2, 0.1), 1.0)])
        os.utime(self.cover, ns=(time.time_ns() + 5_000_000_000,) * 2)
        b = CC.cover_color(str(self.cover), self.cache)
        self.assertNotEqual(CC.to_hex(a), CC.to_hex(b))

    def test_cache_dir_is_the_user_cache(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/x/cache"}, clear=False):
            os.environ.pop("CAPSTAN_CACHE_DIR", None)
            self.assertEqual(CC.cache_dir(), Path("/x/cache/capstan"))

    def test_extract_is_fast(self):
        big = self.dir / "big.png"
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 640, 640)
        cr = cairo.Context(surf)
        for i in range(64):
            cr.set_source_rgb((i * 37 % 255) / 255, (i * 91 % 255) / 255, (i * 13 % 255) / 255)
            cr.rectangle((i % 8) * 80, (i // 8) * 80, 80, 80)
            cr.fill()
        surf.write_to_png(str(big))
        CC.extract(str(big))  # warm imports
        t0 = time.perf_counter()
        CC.extract(str(big))
        # box budget; the device (Cortex-A53) is several times slower, see report
        self.assertLess(time.perf_counter() - t0, 0.05)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tone = mock.patch.object(CC, "TONE", "current")
        tone.start()
        self.addCleanup(tone.stop)

    def test_worker_delivers_off_thread_latest_wins(self):
        with tempfile.TemporaryDirectory() as td:
            a = write_png(Path(td) / "a.png", [((0.9, 0.2, 0.1), 1.0)])
            got, done = [], threading.Event()
            main = threading.get_ident()

            def deliver(path, color):
                got.append((path, color, threading.get_ident() != main))
                done.set()

            w = CC.Worker(deliver, CC.ColorCache(Path(td) / "c.json"))
            self.assertEqual(w.lookup(str(a)), (False, None))
            w.request(str(a))
            self.assertTrue(done.wait(5))
            self.assertEqual(got[-1][0], str(a))
            self.assertIsNotNone(got[-1][1])
            self.assertTrue(got[-1][2])
            hit, color = w.lookup(str(a))
            self.assertTrue(hit)
            self.assertEqual(CC.to_hex(color), CC.to_hex(got[-1][1]))


class FadeTests(unittest.TestCase):
    def test_cross_fade_300ms(self):
        f = CC.BgFade()
        red, blue = (0.4, 0.1, 0.1), (0.1, 0.1, 0.4)
        f.set(red, 0.0, animate=False)
        self.assertTrue(f.set(blue, 10.0))
        self.assertFalse(f.set(blue, 10.0))
        src, dst, t = f.at(10.0)
        self.assertEqual((src, dst, t), (red, blue, 0.0))
        self.assertTrue(0.0 < f.at(10.15)[2] < 1.0)
        self.assertEqual(f.at(10.3)[2], 1.0)
        self.assertFalse(f.running(10.31))


class PaletteTests(unittest.TestCase):
    def test_tokens_and_accent_rule(self):
        from capstan_player_ui import covermatch as CM

        base = CM.theme_palette()
        bg = (0.39, 0.25, 0.10)
        pal = CM.cover_palette(bg, base)
        self.assertEqual(pal["FULL_BG"], bg)
        self.assertEqual(pal["FG"], CC.PURE_WHITE)
        self.assertGreaterEqual(CC.contrast(pal["DIM"], bg), 4.5)
        self.assertGreaterEqual(CC.contrast(pal["SPECTRUM_BAR"], bg), 3.0)
        gold, gold_text = (0.70, 0.60, 0.42), (0.70, 0.60, 0.42)
        dark_gold_pal = CM.cover_palette(bg, {**base, "GOLD": gold, "GOLD_TEXT": gold_text})
        self.assertEqual(dark_gold_pal["GOLD"], CC.PURE_WHITE)  # modern gold on brown: < 4.5:1 -> white
        light = CM.cover_palette((0.05, 0.05, 0.2), {**base, "GOLD": (1.0, 0.85, 0.3), "GOLD_TEXT": (1.0, 0.85, 0.3)})
        self.assertEqual(light["GOLD"], (1.0, 0.85, 0.3))  # gold that reads stays gold

    def test_off_means_theme(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui import covermatch as CM

        st = UIState()
        st.cover_fade.set((0.3, 0.1, 0.1), time.monotonic(), animate=False)
        self.assertIsNone(CM.palette(st))  # option off
        st.cover_match = True
        self.assertEqual(CM.palette(st)["FULL_BG"], (0.3, 0.1, 0.1))

    def test_render_scope_restores_tokens_and_spares_other_screens(self):
        from capstan_player_ui import render
        from capstan_player_ui.model import UIState

        before = {k: getattr(render, k) for k in render._PAL_GLOBALS}
        st = UIState()
        st.cover_match = True
        st.cover_fade.set((0.3, 0.12, 0.1), time.monotonic(), animate=False)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        render.draw_screen(cairo.Context(surf), st)
        surf.flush()
        px = bytes(surf.get_data())[4 * (5 * 720 + 5): 4 * (5 * 720 + 5) + 3]  # BGRA
        for got, want in zip(px, (0.1, 0.12, 0.3)):
            self.assertLessEqual(abs(got - want * 255), 1.0)
        self.assertEqual({k: getattr(render, k) for k in render._PAL_GLOBALS}, before)
        self.assertIsNone(render._COVER_PAL)
        st.nav.screen = "library"
        seen = []
        real = render._CoverPalette.__init__

        def spy(self, pal):  # noqa: ANN001
            seen.append(pal)
            real(self, pal)

        with mock.patch.object(render._CoverPalette, "__init__", spy):
            try:
                render.draw_screen(cairo.Context(surf), st)
            except Exception:
                pass
        self.assertEqual(seen, [None])

    def test_frame_key_changes_with_colour(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.render import player_frame_key

        st = UIState()
        st.cover_match = True
        st.cover_fade.set((0.3, 0.1, 0.1), time.monotonic(), animate=False)
        a = player_frame_key(st)
        st.cover_fade.set((0.1, 0.1, 0.3), time.monotonic(), animate=False)
        self.assertNotEqual(a, player_frame_key(st))

    def test_retheme_does_not_rebind_pure_white(self):
        from capstan_ui import style

        style.retheme()
        self.assertEqual(CC.PURE_WHITE, (1.0, 1.0, 1.0))

    def test_analysis_prefers_the_small_thumbnail(self):
        from capstan_player_ui import covermatch as CM

        with tempfile.TemporaryDirectory() as td:
            big = Path(td) / "abc-640.png"
            big.write_bytes(b"x")
            self.assertEqual(CM.analysis_source(str(big)), str(big))
            (Path(td) / "abc-256.png").write_bytes(b"x")
            self.assertEqual(CM.analysis_source(str(big)), str(Path(td) / "abc-256.png"))
            (Path(td) / "abc-96.png").write_bytes(b"x")
            self.assertEqual(CM.analysis_source(str(big)), str(Path(td) / "abc-96.png"))
            orig = Path(td) / "abc.jpg"
            orig.write_bytes(b"x")
            self.assertEqual(CM.analysis_source(str(orig)), str(Path(td) / "abc-96.png"))
            self.assertEqual(CM.analysis_source(str(Path(td) / "cover.jpg")), str(Path(td) / "cover.jpg"))


class PrefsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "player.json"

    def tearDown(self):
        self.td.cleanup()

    def test_default_off_and_roundtrip(self):
        self.assertFalse(PP.load(self.path)["cover_match"])
        self.assertFalse(PP.cover_match_pref(self.path))
        PP.set_cover_match(True, self.path)
        self.assertEqual(json.loads(self.path.read_text())["cover_match"], True)
        self.assertTrue(PP.cover_match_pref(self.path, now=time.monotonic() + 10))
        self.path.write_text('{"cover_match": "yes", "later": 1}')
        self.assertFalse(PP.load(self.path)["cover_match"])  # only a real bool counts
        PP.set_cover_match(True, self.path)
        self.assertEqual(json.loads(self.path.read_text())["later"], 1)  # unknown keys kept

    def test_every_theme_offers_it(self):
        class Th:
            def __init__(self, i):
                self.id = i

        for tid in ("modern", "midnight-gold", "tokyo-night", "atlas-liner", "sage-bureau", "washi"):
            self.assertTrue(PP.theme_offers_cover_match(Th(tid)), tid)
        PP.set_cover_match(True, self.path)
        self.assertTrue(PP.cover_match_active(self.path))
        with mock.patch.object(PP, "theme_offers_cover_match", return_value=False):
            self.assertFalse(PP.cover_match_active(self.path))


class SettingsToggleTests(unittest.TestCase):
    def setUp(self):
        from capstan_settings.state import SettingsState

        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "player.json"
        self.st = SettingsState(display_available=True, spawn=lambda fn: fn(), player_path=str(self.path))
        self.st.load_player()

    def tearDown(self):
        self.td.cleanup()

    def ids(self):
        return [r.id for r in self.st.rows("display")]

    def test_hidden_outside_modern(self):
        with mock.patch.object(PP, "theme_offers_cover_match", return_value=False):
            self.assertNotIn("cover-match", self.ids())
            self.st.page = "display"
            self.st.handle_hit("toggle:cover-match")
        self.assertFalse(self.path.exists())

    def test_row_moved_to_theme_options_same_key(self):
        """Approved split: Display keeps screen/global settings; "match background
        to cover" lives on modern's theme options page, previewed, written by
        apply to the same key (player.json cover_match)."""
        from capstan_settings.themes import ThemeRecord

        if not (dev_theme("modern") / "theme.toml").is_file():
            self.skipTest("modern theme not in the dev tree")
        with mock.patch.object(PP, "theme_offers_cover_match", return_value=True):
            self.assertNotIn("cover-match", self.ids())          # gone from Display
        modern_dir = str(dev_theme("modern"))
        self.st.themes = [ThemeRecord(id="modern", name="modern", current=True, modes=("dark", "bright"), mode="dark",
                                      path=modern_dir),
                          ThemeRecord(id="boxed-toggle", name="boxed toggle")]
        self.st.page = "theme"
        self.assertEqual(self.st.handle_hit("theme-options"), "redraw")
        rows = {r.id: r for r in self.st.rows()}
        self.assertEqual((rows["theme-cover"].kind, rows["theme-cover"].label, rows["theme-cover"].on),
                         ("toggle", "match background to cover", False))
        self.assertFalse(self.st.theme_pending())                # apply (page-level pad) disabled
        self.assertEqual(self.st.handle_hit("toggle:theme-cover"), "redraw")
        self.assertFalse(self.path.exists() and PP.load(self.path)["cover_match"])   # preview only
        rows = {r.id: r for r in self.st.rows()}
        self.assertTrue(rows["theme-cover"].on)
        self.assertTrue(self.st.theme_pending())
        landed = []
        self.st.on_theme_applied = landed.append
        with mock.patch("capstan_settings.state_themes.set_theme") as sett:
            self.assertEqual(self.st.handle_hit("action:theme-apply"), "redraw")
        sett.assert_not_called()                                 # same theme: no capstan-theme set
        self.assertTrue(PP.load(self.path)["cover_match"])       # same stored key
        self.assertTrue(self.st.cover_match)
        self.assertEqual(landed, ["player"])                     # modern has no home: the player

    def test_help(self):
        from capstan_settings.help import help_body, help_title

        self.assertEqual(help_title("cover-match"), "match background to cover")
        self.assertTrue(help_body("cover-match"))


if __name__ == "__main__":
    unittest.main()
