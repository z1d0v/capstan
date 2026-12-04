"""Header W: one size constant for both full-screen apps, ink centred on the
title at any size, and the right cluster still packs at 44."""
from __future__ import annotations

import unittest

from capstan_settings import layout as SL
from capstan_player_ui import layout as PL
from capstan_ui import style
from capstan_ui.header import layout_header_right, slots_overlap


class WLogoTests(unittest.TestCase):
    def test_one_constant(self):
        # Header W size is computed from the battery figure height (font metrics),
        # one value for both apps; see test_header_w_height for the per-theme check.
        self.assertEqual(PL.W_SIZE, style.app_w_size())
        self.assertEqual(SL.W_SIZE, style.app_w_size())
        self.assertEqual(style.W_SIZE, 28)  # home tiles untouched

    def test_hit_centred_on_ink(self):
        self.assertEqual(style.app_w_y(38, 34), 35.0)  # the old 34 position is the same formula
        self.assertEqual(style.app_w_y(38, 44), 30.0)
        sz = PL.W_SIZE
        self.assertEqual(PL.w_hit(), (PL.RIGHT - sz, style.app_w_y(PL.TITLE_Y, sz) + sz / 2 - 24, 48, 48))
        ix, iy, iw, ih = style.w_ink(sz)
        _ix44, _iy44, iw44, ih44 = style.w_ink(44)
        self.assertGreaterEqual(iw44, 30)
        self.assertGreaterEqual(ih44, 34)
        self.assertLessEqual(abs(iw44 - ih44), 6)
        self.assertAlmostEqual(iy + ih / 2, sz / 2, delta=1)

    def test_centre_fixed_and_cluster_fits(self):
        for size in (34, 40, 44):
            for title, kw in (("library", {"show_search": True}), ("audio player", {}),
                              ("equalizer", {"extra": (86, 32)}), ("dc phase linearizer", {"extra": (42, 24)})):
                with self.subTest(size=size, title=title):
                    pack = layout_header_right(title, battery="100%", left=PL.LEFT, right=PL.RIGHT,
                                               title_y=PL.TITLE_Y, w_size=size, **kw)
                    w = next(s for s in pack.slots if s.name == "w")
                    self.assertAlmostEqual(w.y + w.h / 2, PL.TITLE_Y + style.APP_W_MID_DY)
                    self.assertEqual(pack.dropped, ())
                    sl = list(pack.slots)
                    for i, a in enumerate(sl):
                        for b in sl[i + 1:]:
                            self.assertFalse(slots_overlap(a, b), (a.name, b.name))
                    if kw.get("extra"):
                        self.assertAlmostEqual(pack.extra_rect[1] + pack.extra_rect[3] / 2, PL.TITLE_Y + 15)


class HeaderTapTargetTests(unittest.TestCase):
    """Header tap targets never overlap; neighbours meet at the ink-gap midpoint."""

    @staticmethod
    def _overlap(a, b, e=1e-6):
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        return ax + e < bx + bw and bx + e < ax + aw and ay + e < by + bh and by + e < ay + ah

    def _hits(self, st):
        import cairo

        from capstan_player_ui.render import draw_screen

        draw_screen(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)), st)
        return [(r, b) for r, b in st.lib.hits if b[1] < 90]

    def _assert_clean(self, name, hits):
        for i, (ra, a) in enumerate(hits):
            for rb, b in hits[i + 1:]:
                if ra.startswith("preset:") and rb.startswith("preset:"):
                    continue
                self.assertFalse(self._overlap(a, b), f"{name}: {ra} {a} overlaps {rb} {b}")

    def test_library_search_without_w(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_LIBRARY
        from capstan_player_ui.render_library import SEARCH_ICON, search_icon_center
        from capstan_ui import icons

        st = UIState()
        st.nav.screen = SCREEN_LIBRARY
        hits = self._hits(st)
        self._assert_clean("library", hits)
        d = dict(hits)
        cx, _cy = search_icon_center()
        sw, _sh = icons.painted_size("search", SEARCH_ICON, fit="ink")
        # No header W (2026-11-23): no home-w target; search is the rightmost
        # item and its target is not clipped to a W gap.
        self.assertNotIn("home-w", d)
        sx, _sy, sww, _sh2 = d["search"]
        self.assertAlmostEqual(sx + sww, cx - max(32, sw / 2 + 8) + max(64, sw + 16))
        self.assertLessEqual(sx + sww, 720)

    def test_eq_phase_sound_search(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_EQ, SCREEN_PHASE, SCREEN_SEARCH, SCREEN_SOUND

        for scr in (SCREEN_EQ, SCREEN_PHASE, SCREEN_SOUND, SCREEN_SEARCH):
            st = UIState()
            st.nav.screen = scr
            with self.subTest(screen=scr):
                self._assert_clean(scr, self._hits(st))

    def test_player_and_settings(self):
        from capstan_player_ui.model import UIState

        hits = [h for h in PL.hit_regions(UIState()) if h[1][1] < 140]
        self._assert_clean("player", hits)
        sh = [h for h in SL.hit_regions([]) if h[1][1] < 140]
        self._assert_clean("settings", sh)


if __name__ == "__main__":
    unittest.main()
