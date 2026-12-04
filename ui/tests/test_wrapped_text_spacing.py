"""Wrapped text keeps real line spacing: no vertical overlap, ever.

A device photo (Tokyo Night, bio page) showed wrapped paragraph lines
touching and the wrapped meta line's second line drawn on top of the first.
These tests render a long made-up bio in a DejaVu Sans Mono theme and an
IBM Plex Sans pad theme (type offset 4) and check every line box: each
line starts below the previous one, and the advance is the font's real
line height x 1.35 (paragraphs) or x 1.25 (meta lines).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / pkg))

import cairo  # noqa: E402

from capstan_player_ui import layout as L  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402
from testsupport.themes import themed, PLEX_TOML, PLEX_DIR, DEJAVU_TOML  # noqa: E402


# Invented fixture text (not library data).
FACTS = "Northport · 1991– · slow-motion electronica, harbour-town sound"
PARAS = [
    "The Lantern Rooms began as two friends trading tape loops between flats above a "
    "closed ferry office, layering field recordings of gulls and cranes under a warm, "
    "unhurried bass line that never seemed to resolve.",
    "Their second record was made in a borrowed church hall over one wet winter, with a "
    "detuned upright piano, a drum machine bought for twelve pounds and a choir of "
    "neighbours who were paid in soup and train tickets home.",
    "Later albums leaned on long instrumental passages and slow vocal harmonies, and the "
    "group still tours small venues every autumn, playing each night in near darkness.",
]
LIBRARY = ["Low Tide Static (1994)", "Ferry Office Tapes, Volume Two: The Long Winter Sessions (1997)"]


def _ctx(scale: float = 1.0):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    cr = cairo.Context(surf)
    if scale != 1.0:
        cr.scale(scale, scale)
    return surf, cr


def _line_boxes(lay):
    """(top, bottom) of every line's logical and ink box, in px."""
    from capstan_player_ui.render import _pango
    Pango, _ = _pango()
    it = lay.get_iter()
    out = []
    while True:
        ink, logical = it.get_line_extents()
        out.append((logical.y / Pango.SCALE, (logical.y + logical.height) / Pango.SCALE,
                    ink.y / Pango.SCALE, (ink.y + ink.height) / Pango.SCALE,
                    it.get_baseline() / Pango.SCALE))
        if not it.next_line():
            break
    return out


class WrappedLineSpacingTests(unittest.TestCase):
    THEMES = (("DejaVu Sans Mono", DEJAVU_TOML, None), ("IBM Plex Sans", PLEX_TOML, PLEX_DIR))

    def _check_layout(self, cr, text, size, spacing, width):
        from capstan_player_ui.render import _layout, line_height
        lay = _layout(cr, text, size, 400, width=width, spacing=spacing)
        boxes = _line_boxes(lay)
        self.assertGreater(len(boxes), 1, "fixture text should wrap")
        lh = line_height(cr, size, 400)
        for a, b in zip(boxes, boxes[1:]):
            self.assertGreaterEqual(b[0] + 0.01, a[1], f"logical line boxes overlap: {a} {b}")
            self.assertGreaterEqual(b[2] + 0.01, a[3], f"ink of consecutive lines overlaps: {a} {b}")
            advance = b[4] - a[4]
            self.assertGreaterEqual(advance + 1.0, lh * spacing,
                                    f"line advance {advance:.1f} < {spacing} x line height {lh:.1f}")

    def test_paragraph_and_meta_lines_do_not_overlap(self):
        from capstan_player_ui.render import META_SPACING, PARA_SPACING
        from capstan_ui.typography import T
        for family, toml, fonts in self.THEMES:
            if fonts is not None and not fonts.is_dir():
                continue
            with self.subTest(family=family), themed(toml, fonts) as th:
                self.assertEqual(th.font_family, family)
                for scale in (1.0, 0.5):
                    _surf, cr = _ctx(scale)
                    width = L.BOX[2] - 2 * L.BOX_PAD - 10
                    for p in PARAS:
                        self._check_layout(cr, p, T.body, PARA_SPACING, width)
                    self._check_layout(cr, FACTS, T.body, META_SPACING, width * 0.6)

    def test_bio_page_blocks_do_not_overlap(self):
        """Every block drawn on the bio page (label, heading, facts, each
        paragraph, footer lines) starts below the previous one ends."""
        from capstan_player_ui import render
        from capstan_player_ui.model import UIState
        for family, toml, fonts in self.THEMES:
            if fonts is not None and not fonts.is_dir():
                continue
            with self.subTest(family=family), themed(toml, fonts):
                blocks = []
                real_para, real_text = render._para, render._text

                def para(cr, x, y, text, size, width, color=None, spacing=1.0, draw=True, weight=400):
                    h = real_para(cr, x, y, text, size, width, color, spacing, draw, weight)
                    if draw:
                        blocks.append((y, y + h, text[:24]))
                    return h

                def text(cr, x, y, t, size, color=None, weight=400, alpha=1.0):
                    w = real_text(cr, x, y, t, size, color, weight, alpha)
                    if x < L.BOX[0] + L.BOX[2] and L.BOX[1] <= y <= L.BOX[1] + L.BOX[3]:
                        blocks.append((y, y + render.line_height(cr, size, weight) * 0.999, t[:24]))
                    return w

                st = UIState(np=NowPlaying(title="Harbour Lights", artist="The Lantern Rooms",
                                           album="Low Tide Static"))
                st.bio = {"name": "The Lantern Rooms", "facts": FACTS, "paragraphs": PARAS,
                          "library": LIBRARY}
                render._para, render._text = para, text
                try:
                    _surf, cr = _ctx()
                    render.draw_bio(cr, st)
                finally:
                    render._para, render._text = real_para, real_text
                blocks.sort()
                self.assertGreaterEqual(len(blocks), 6)
                for a, b in zip(blocks, blocks[1:]):
                    self.assertGreaterEqual(b[0] + 0.5, a[1], f"{a} overlaps {b}")

    def test_line_advance_helper(self):
        from capstan_player_ui.render import TITLE_SPACING, line_advance, line_height
        from capstan_ui.typography import T
        with themed(PLEX_TOML, PLEX_DIR if PLEX_DIR.is_dir() else None):
            _surf, cr = _ctx()
            self.assertGreaterEqual(line_advance(cr, T.title, 600, TITLE_SPACING), line_height(cr, T.title, 600))
            self.assertGreater(line_height(cr, T.title, 600), 32)  # the old fixed album-title step


if __name__ == "__main__":
    unittest.main()
