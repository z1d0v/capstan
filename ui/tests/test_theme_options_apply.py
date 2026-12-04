"""Theme Options page: Apply is a page-level pad, never inside a group card.

It sits at the same rect as the carousel's apply (anchored at the bottom, standard
pad height), so the primary action stays in one place on both pages."""
from __future__ import annotations

import unittest
from unittest import mock

import cairo

from capstan_settings import layout as L
from capstan_settings.render import draw_settings
from testsupport.theme_apply import THEMES, Home, state


def _overlaps(a, b) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _draw_options(st):
    """Draw the options page; return (card rects painted, theme pads drawn)."""
    from capstan_ui import listskin
    from capstan_settings import render as R

    cards, pads = [], []
    real_card, real_pad = listskin.paint_card, R.draw_theme_pad

    def card(cr, rect):
        cards.append(tuple(rect))
        real_card(cr, rect)

    def pad(cr, rect, label, **kw):
        pads.append((tuple(rect), label, kw))
        real_pad(cr, rect, label, **kw)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    with mock.patch.object(listskin, "paint_card", card), mock.patch.object(R, "draw_theme_pad", pad):
        draw_settings(cairo.Context(surf), st, battery="80%")
    return cards, pads


@unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "themes not next to this tree")
class OptionsApplyPlacementTests(unittest.TestCase):
    def _open(self, running: str, home):
        st = state(running, home=home)
        st.nav = ["hub", "theme"]
        st.theme_focus = [r.id for r in st.themes].index("modern")
        self.assertEqual(st.handle_hit("theme-options"), "redraw")
        self.assertEqual(st.page, "theme/options")
        return st

    def test_apply_is_not_a_row(self):
        with Home("modern") as h:
            st = self._open("modern", h)
            self.assertNotIn("theme-apply", [r.id for r in st.rows()])
            self.assertFalse(any(r.kind == "action" for r in st.rows()))

    def test_apply_never_inside_a_group_card(self):
        for running in ("modern", "midnight-gold"):          # list skin (cards) and pad theme
            with self.subTest(running=running), Home(running) as h:
                st = self._open(running, h)
                for draft in (False, True):                  # disabled and pending apply
                    if draft:
                        st.handle_hit("toggle:theme-cover")
                    cards, pads = _draw_options(st)
                    applies = [p for p in pads if p[1] == "apply"]
                    self.assertEqual(len(applies), 1, pads)
                    rect, _label, kw = applies[0]
                    self.assertTrue(kw.get("primary"))
                    # previewing another theme is already something to apply
                    self.assertEqual(kw.get("disabled"), not st.theme_pending())
                    if running == "modern":
                        self.assertEqual(kw.get("disabled"), not draft)
                    for c in cards:
                        self.assertFalse(_overlaps(rect, c), (running, rect, c))
                    for row, box in L.row_boxes(st.rows()):
                        self.assertFalse(_overlaps(rect, box), (running, row.id, rect, box))

    def test_apply_is_where_the_carousel_puts_it(self):
        from capstan_ui.controls import PAD_H

        with Home("modern") as h:
            st = self._open("modern", h)
            carousel = L.theme_geometry(st.themes, st.theme_index())["apply"]
            rect = L.theme_apply_rect(st.themes, st.theme_index())
            self.assertEqual(rect, carousel)
            self.assertEqual(rect[3], float(PAD_H))
            self.assertAlmostEqual(rect[1] + rect[3], float(L.GRID_BOTTOM) - 8)   # bottom anchor
            hits = dict(L.page_hits(st.page, st.rows(), st.themes, back=True, state=st))
            self.assertEqual(hits["theme-apply"], rect)
            self.assertNotIn("action:theme-apply", hits)
            # every theme: the carousel pads share the bottom anchor
            for i in range(len(st.themes)):
                g = L.theme_geometry(st.themes, i)
                self.assertAlmostEqual(g["apply"][1], L.theme_pad_y())
                if g["options"] is not None:
                    self.assertAlmostEqual(g["options"][1], L.theme_pad_y())

    def test_tap_apply_on_options_page_applies(self):
        with Home("modern") as h:
            st = self._open("modern", h)
            st.handle_hit("toggle:theme-cover")
            x, y, w, hh = L.theme_apply_rect(st.themes, st.theme_index())
            rid = L.hit_at(st.themes, x + w / 2, y + hh / 2, page=st.page, rows=st.rows(),
                           back=True, state=st)
            self.assertEqual(rid, "theme-apply")
            landed = []
            st.on_theme_applied = landed.append
            with mock.patch("capstan_settings.state_themes.set_theme") as sett:
                self.assertEqual(st.handle_hit(rid), "redraw")
                while st.jobs:
                    st.jobs.pop(0)()
            sett.assert_not_called()
            self.assertEqual(landed, ["player"])


if __name__ == "__main__":
    unittest.main()
