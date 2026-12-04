"""One subtitle -> first group gap token.

[capstan] header_content_gap (default 36 = space_xl) is the gap from the last
subtitle line box to the first group on every Settings page and on the player's
big-title pages (Preset, Vinyl, Phase, EQ), so both apps match."""
from __future__ import annotations

import unittest

from testsupport.themes import PAD_TOML, load_toml

LIST_TOML = PAD_TOML + 'settings_style = "list"\n[fonts]\ncontent_weight = 300\n'


class HeaderGapTests(unittest.TestCase):
    def test_default_is_space_xl(self):
        from capstan_ui import listskin, theme
        with load_toml(LIST_TOML):
            self.assertEqual(listskin.header_content_gap(), 36.0)
            self.assertEqual(listskin.header_content_gap(), float(theme.current().metric("space_xl")))

    def test_token_overrides(self):
        from capstan_ui import listskin
        with load_toml(LIST_TOML + "[capstan]\nheader_content_gap = 50\n"):
            self.assertEqual(listskin.header_content_gap(), 50.0)
            geo = listskin.header_geometry("T", "d", left=0, width=600, title_y0=38, back=True)
            self.assertEqual(geo["content_top"] - geo["bottom"], 50.0)

    def test_settings_and_player_pages_share_the_gap(self):
        from capstan_settings import layout as SL
        from capstan_ui import listskin
        from capstan_player_ui import eq, listpage
        with load_toml(LIST_TOML):
            SL._retheme()
            gap = listskin.header_content_gap()
            hub = SL.list_header(None, "x", back=False)
            self.assertEqual(float(SL.ROWS_TOP) - hub["bottom"], gap)
            pre = eq.preset_list_layout()
            self.assertEqual(pre["card"][1] - pre["header"]["bottom"], gap)
            p = listpage.header_geometry("Preset", "Pick a starting curve.")
            self.assertEqual(p["content_top"] - p["bottom"], gap)

    def test_leading_section_label_keeps_its_place(self):
        """A page that opens with a section label: label row starts gap - 28
        below ROWS_TOP-equivalent, so the label sits gap + 16 under the subtitle."""
        from capstan_settings import layout as SL
        from capstan_settings.model import Row
        from capstan_ui import listskin
        with load_toml(LIST_TOML):
            SL._retheme()
            boxes = SL.row_boxes([Row("s", "device:", kind="section"), Row("a", "a")])
            label_top = boxes[0][1][1] + listskin.SECTION_TOP
            bottom = SL.list_header(None, "x", back=False)["bottom"]
            self.assertEqual(label_top - bottom, listskin.header_content_gap() + 16.0)


if __name__ == "__main__":
    unittest.main()
