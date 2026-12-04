"""Settings matches the player app: same type
roles (section label, list values, description) and one header geometry /
top inset for the player's list pages and every Settings page."""
from __future__ import annotations

import unittest
from unittest import mock

from testsupport.themes import PAD_TOML, load_toml

LIST_TOML = PAD_TOML + 'settings_style = "list"\n[fonts]\ncontent_weight = 300\n'


def _row_texts(row, toml):
    import cairo
    from capstan_settings import layout as L
    from capstan_settings import render as SR

    got = []
    real = SR.show_text

    def spy(cr, x, y, text, size, bold=False, weight=None, **k):
        got.append((text, int(size), weight, bool(bold)))
        return real(cr, x, y, text, size, bold=bold, weight=weight, **k)

    with load_toml(toml):
        L._retheme()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 200)
        with mock.patch.object(SR, "show_text", side_effect=spy):
            SR._draw_row(cairo.Context(surf), row, (0, 0, 720, 80), [])
        from capstan_ui.typography import T
        tokens = {"small": int(T.small), "body": int(T.body), "content": int(T.content_weight)}
    return got, tokens


def _texts(page, toml):
    import cairo
    from capstan_settings import layout as L
    from capstan_settings import render as SR
    from capstan_settings.state import SettingsState

    got = []
    real = SR.show_text

    def spy(cr, x, y, text, size, bold=False, weight=None, **k):
        got.append((text, int(size), weight, bool(bold)))
        return real(cr, x, y, text, size, bold=bold, weight=weight, **k)

    with load_toml(toml):
        L._retheme()
        st = SettingsState(display_available=True, spawn=lambda fn: None)
        st.open_view(page)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 576, 1024)
        with mock.patch.object(SR, "show_text", side_effect=spy):
            SR.draw_settings(cairo.Context(surf), st, battery="80%")
        from capstan_ui.typography import T
        tokens = {"small": int(T.small), "body": int(T.body), "content": int(T.content_weight)}
    return got, tokens


class TopInset(unittest.TestCase):
    def test_one_title_line_for_player_and_settings(self):
        from capstan_settings import layout as SL
        from capstan_player_ui import layout as PL
        from capstan_ui import listskin

        self.assertEqual(PL.TITLE_Y, int(listskin.PAGE_TITLE_Y))
        self.assertEqual(SL.TITLE_Y, int(listskin.PAGE_TITLE_Y))

    def test_list_header_geometry_is_shared(self):
        from capstan_player_ui import layout as PL
        from capstan_ui import listskin
        from capstan_player_ui import listpage

        with load_toml(LIST_TOML):
            for back in (True, False):
                p = listpage.header_geometry("Preset", "Pick a starting curve.", back=back)
                s = listskin.header_geometry("Preset", "Pick a starting curve.", left=float(PL.LEFT),
                                             width=float(PL.INNER_W), title_y0=float(PL.TITLE_Y), back=back)
                for k in ("title_y", "back_cy", "desc_y", "line_h", "content_top", "title_size"):
                    self.assertEqual(p[k], s[k], k)
                self.assertEqual(p["back_cy"], listskin.PAGE_TITLE_Y + listskin.BACK_CY_DY)
                self.assertEqual(p["title_y"], listskin.PAGE_TITLE_Y + listskin.TITLE_DY)


class Roles(unittest.TestCase):
    def test_pad_section_label_is_the_players(self):
        from capstan_settings.model import Row

        got, tok = _row_texts(Row(id="s", label="device:", kind="section"), PAD_TOML)
        sec = [g for g in got if g[0].lower().startswith("device")]
        self.assertTrue(sec, got)
        text, size, weight, bold = sec[0]
        self.assertEqual((size, weight, bold), (tok["small"], 400, False))   # = soundpage.section_label_size, 400
        self.assertFalse(text.endswith(":"))

    def test_list_values_use_content_weight(self):
        from capstan_settings.model import Row

        got, tok = _texts("hub", LIST_TOML)
        vals = [g for g in got if g[0] in ("Off",)]
        got2, _ = _row_texts(Row(id="b", label="Brightness", kind="slider", value="50%", pct=50), LIST_TOML)
        vals += [g for g in got2 if g[0] == "50%"]
        self.assertEqual(len(vals), 2, (got, got2))
        self.assertEqual(tok["content"], 300)
        for text, size, weight, bold in vals:
            self.assertEqual((size, weight, bold), (tok["body"], tok["content"], False), text)

    def test_player_section_label_token(self):
        from capstan_player_ui.soundpage import section_label_size
        from capstan_ui.typography import T

        with load_toml(PAD_TOML):
            self.assertEqual(section_label_size(), int(T.small))


if __name__ == "__main__":
    unittest.main()
