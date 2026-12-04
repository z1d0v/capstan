#!/usr/bin/env python3
"""Help sheets: every Sound hub row has help (PEQ and crossfeed too), and the
close bar is one design-system list row (100 px) with a centred label, on the
player and settings sheets alike, without squeezing the body out."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("capstan-widgets", "capstan-settings", "capstan-shell", "capstan-ui"):
    sys.path.insert(0, str(ROOT / sub))

from capstan_ui.controls import PAD_LIST_ROW_H  # noqa: E402
from capstan_ui.text import text_size  # noqa: E402
from capstan_ui.typography import T  # noqa: E402


class HelpTopics(unittest.TestCase):
    def test_peq_and_crossfeed_have_help(self):
        from capstan_player_ui.sound_help import has_topic, help_body, help_title

        self.assertEqual(help_title("peq"), "parametric EQ")
        self.assertEqual(help_title("crossfeed"), "crossfeed")
        for topic in ("peq", "crossfeed"):
            self.assertTrue(has_topic(topic))
            body = help_body(topic)
            self.assertIn("no longer bit-perfect", body)
            self.assertIn("DSD", body)
        self.assertIn("AutoEQ", help_body("peq"))
        self.assertIn("BS2B", help_body("crossfeed"))

    def test_every_hub_row_opens_help(self):
        from capstan_player_ui.libctl import LibraryControls
        from capstan_player_ui.model import UIState
        from capstan_player_ui.soundpage import EXTRA_SOUND_GROUPS, SOUND_PAGE_SECTIONS

        class Ctl(LibraryControls):
            def __init__(self):
                self.st = UIState()

        groups = [g for _name, gs in SOUND_PAGE_SECTIONS for g in gs] + list(EXTRA_SOUND_GROUPS)
        ids = [rid for group in groups for rid in group]
        self.assertIn("peq", ids)
        self.assertIn("crossfeed", ids)
        for rid in ids:
            ctl = Ctl()
            self.assertEqual(ctl.open_help(rid), f"help:{rid}", rid)
            self.assertEqual(ctl.st.help_topic, rid)


class CloseBar(unittest.TestCase):
    def test_player_close_bar_is_one_list_row(self):
        from capstan_player_ui import geometry_help as G

        self.assertEqual(PAD_LIST_ROW_H, 100)
        self.assertEqual(G.CLOSE_H, PAD_LIST_ROW_H)
        lh = text_size("close", T.body)[1]
        top = 500.0
        y = G.close_label_y(top, lh)
        self.assertAlmostEqual(y - top, top + G.CLOSE_H - (y + lh))  # centred
        self.assertGreaterEqual(y - top, 24)  # room above and below the label

    def test_settings_close_bar_matches_player(self):
        from capstan_player_ui import geometry_help as G
        from capstan_settings import layout as SL

        self.assertEqual(SL.CLOSE_H, G.CLOSE_H)
        x, y, w, h = SL.help_sheet_rect()
        (cid, (cx, cy, cw, ch)), *_ = SL.help_hits()
        self.assertEqual(cid, "help-close")
        self.assertEqual(ch, SL.CLOSE_H)
        self.assertAlmostEqual(cy + ch, y + h)  # flush with the card bottom, inside it
        self.assertEqual((cx, cw), (x, w))
        lh = text_size("close", T.body, bold=True)[1]
        ly = SL.close_label_y(cy, lh)
        self.assertAlmostEqual(ly - cy, cy + ch - (ly + lh))

    def test_player_sheets_keep_body_room_and_fit_the_screen(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.geometry_help import (
            BODY_GAP, CLOSE_H, SHEET_PAD, help_sheet_max_h, help_sheet_rect, wrap_help_text,
        )
        from capstan_player_ui.sound_help import HELP

        line_h = text_size("Ay", T.body)[1] + 8
        for topic, (title, body) in HELP.items():
            x, y, w, h = help_sheet_rect(title, body)
            self.assertLessEqual(h, help_sheet_max_h(), topic)
            self.assertGreaterEqual(y, 0, topic)
            self.assertLessEqual(y + h, L.H, topic)
            body_top = y + SHEET_PAD + text_size(title, T.title)[1] + 20
            body_h = (y + h - CLOSE_H) - body_top - BODY_GAP
            lines = wrap_help_text(body, w - 2 * SHEET_PAD)
            # Short texts show whole (no clipped last line); long ones keep >= 3 lines and scroll.
            if len(lines) * line_h <= help_sheet_max_h() - CLOSE_H - SHEET_PAD - BODY_GAP - 80:
                self.assertGreaterEqual(body_h + 0.5, len(lines) * line_h, topic)
            else:
                self.assertGreaterEqual(body_h, 3 * line_h, topic)


if __name__ == "__main__":
    unittest.main()
