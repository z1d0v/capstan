"""[layout] settings_style = "list": phone-style Sound / EQ pages (modern).
Other themes keep the current pad / toggle Sound page."""
from __future__ import annotations

import unittest

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
from testsupport.template import theme_skin  # noqa: E402

LIST_TOML = PAD_TOML + 'settings_style = "list"\n'


def _state(**extra):
    from capstan_widgets import sound

    raw = {
        **sound.DEFAULT_STATE, "eq": "smooth", "dcpl": "off", "replaygain": "off",
        "normalizer": {"enabled": False, "mode": "normal"}, "dsee": {"enabled": True},
        "vinyl_available": True, "vinyl": 1, "vinyl_last": 1,
        "dsp_capabilities": list(getattr(sound, "DEFAULT_CAPABILITIES", ())) + ["vinyl"],
        "remaster_available": True,
    }
    raw.update(extra)
    snd = sound._normalize(raw)
    snd["vinyl_available"] = extra.get("vinyl_available", True)
    return snd


class FlagTests(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_flag_values(self):
        from capstan_ui import theme

        with load_toml(LIST_TOML) as th:
            self.assertEqual(th.settings_style(), "list")
            self.assertTrue(theme.list_settings())
        with load_toml(PAD_TOML) as th:
            self.assertEqual(th.settings_style(), "default")
            self.assertFalse(theme.list_settings())
        with load_toml(PAD_TOML + 'settings_style = "bogus"\n') as th:
            self.assertEqual(th.settings_style(), "default")

    @theme_skin   # the theme's own settings skin
    def test_other_themes_keep_the_old_sound_page(self):
        from capstan_player_ui.soundpage import sound_page_layout

        with load_toml(PAD_TOML):
            self.assertEqual(sound_page_layout(_state())["style"], "pads")
        with load_toml(TOGGLE_TOML):
            self.assertNotIn(sound_page_layout(_state()).get("style"), ("list", "pads"))


class SoundListTests(unittest.TestCase):
    def test_two_cards_in_order_with_sentence_case(self):
        from capstan_player_ui.soundpage import sound_page_layout

        with load_toml(LIST_TOML):
            lay = sound_page_layout(_state())
            self.assertEqual(lay["style"], "list")
            self.assertEqual([c["label"] for c in lay["cards"]], ["Sound", "Output"])
            self.assertEqual(
                [r["id"] for r in lay["rows"]],
                ["eq", "dsee", "dcpl", "vinyl", "remaster", "replaygain", "normalizer"],
            )
            labels = {r["id"]: r["label"] for r in lay["rows"]}
            self.assertEqual(labels["eq"], "Equalizer")
            self.assertEqual(labels["dsee"], "DSEE Ultimate")      # brand capitals (case.PHRASES)
            self.assertEqual(labels["dcpl"], "Phase Linearizer")
            self.assertEqual(labels["vinyl"], "Vinyl Processor")
            self.assertEqual(labels["normalizer"], "Dynamic Normalizer")
            self.assertEqual(labels["replaygain"], "Volume leveling")  # not a brand name: sentence case
            self.assertEqual(lay["header"]["desc_lines"] and " ".join(lay["header"]["desc_lines"]),
                             "Tune the sound and output for your listening")
            vals = {r["id"]: r["value"] for r in lay["rows"]}
            # Values are sentence case too, as in Settings (player-sentence-case 2026-11-29).
            self.assertEqual(vals["eq"], "Smooth")
            self.assertEqual(vals["vinyl"], "Type 1")

    def test_rows_fit_between_header_and_mini_bar_with_tap_height(self):
        from capstan_player_ui.soundpage import sound_page_layout

        with load_toml(LIST_TOML):
            lay = sound_page_layout(_state())
            self.assertEqual(lay["row_h"], 100.0)   # the Settings token; overflow scrolls (listview.Body)
            self.assertNotIn("footer_y", lay)         # audio status is a line under the description
            self.assertGreater(lay["header"]["status_y"], lay["header"]["bottom"])
            self.assertGreater(lay["header"]["content_top"], lay["header"]["status_y"])
            self.assertGreaterEqual(lay["cards"][0]["rect"][1], lay["header"]["content_top"])

    def test_hidden_when_unavailable(self):
        from capstan_player_ui.soundpage import sound_page_layout

        with load_toml(LIST_TOML):
            lay = sound_page_layout(_state(vinyl_available=False, vinyl=0))
            ids = [r["id"] for r in lay["rows"]]
            self.assertNotIn("vinyl", ids)
            self.assertEqual(len(lay["cards"][0]["row_rects"]), 3)

    def test_hit_ids_match_the_pad_hub(self):
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout

        with load_toml(PAD_TOML):
            pads = {i.split(":")[0] + ":" + i.split(":")[1] for i, _ in sound_page_hits(sound_page_layout(_state()))}
        with load_toml(LIST_TOML):
            lay = sound_page_layout(_state())
            hits = sound_page_hits(lay)
            ids = {i for i, _ in hits}
            self.assertEqual(ids, pads)
            self.assertNotIn("toggle:eq", ids)         # equalizer only opens its page
            self.assertIn("toggle:vinyl", ids)         # vinyl: switch plus subpage
            self.assertIn("row:vinyl", ids)
            self.assertIn("toggle:remaster", ids)
            self.assertNotIn("row:remaster", ids)
            # the switch of a chevron row wins over the row (first match)
            first = {}
            for rid, r in hits:
                first.setdefault(rid, r)
            order = [i for i, _ in hits]
            self.assertLess(order.index("toggle:vinyl"), order.index("row:vinyl"))

    def test_switches_share_one_column_and_chevrons_their_own(self):
        from capstan_player_ui.soundpage import sound_page_layout

        with load_toml(LIST_TOML):
            rows = sound_page_layout(_state())["rows"]
            sw = {r["toggle"][0] for r in rows if "toggle" in r}
            self.assertEqual(len(sw), 1)
            self.assertEqual(len({r["chevron_rect"][0] for r in rows}), 1)
            sx = sw.pop()
            for r in rows:
                self.assertLess(sx + 48, r["chevron_rect"][0])
                if r["value"]:
                    self.assertLessEqual(r["value_right"], (sx if "toggle" in r else r["chevron_rect"][0]) )
            eq = [r for r in rows if r["id"] == "eq"][0]
            self.assertNotIn("toggle", eq)

    def test_eq_switch_sits_on_the_title_row(self):
        # 2026-11-23: the EQ switch moved from its own card to the title row
        # (approved mockup); it keeps the Sound page's switch size.
        from capstan_player_ui.eq import eq_layout
        from capstan_player_ui import layout as L
        from capstan_player_ui import listpage as LP

        with load_toml(LIST_TOML):
            lay = eq_layout()
            sx, sy, sw, sh = lay["switch"]
            self.assertEqual((sw, sh), (LP.SWITCH_W, LP.SWITCH_H))
            self.assertAlmostEqual(sy + sh / 2, lay["title_cy"], delta=0.5)
            self.assertLessEqual(sx + sw, L.RIGHT)
            self.assertIsNone(lay["bar"])

    def test_unavailable_row_has_no_hits(self):
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout

        with load_toml(LIST_TOML):
            lay = sound_page_layout(_state(), dsd=True)
            rows = {r["id"]: r for r in lay["rows"]}
            self.assertFalse(rows["dcpl"]["available"])
            ids = [i for i, _ in sound_page_hits(lay)]
            self.assertFalse([i for i in ids if i.endswith(":dcpl")])

    def test_renders_png_without_ellipsis(self):
        import tempfile
        from pathlib import Path

        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_SOUND
        from capstan_player_ui.render import render_png

        with load_toml(LIST_TOML):
            st = UIState()
            st.sound = _state()
            st.nav.screen = SCREEN_SOUND
            with tempfile.TemporaryDirectory() as td:
                p = render_png(st, Path(td) / "s.png")
                self.assertGreater(Path(p).stat().st_size, 1000)
            self.assertNotIn("title", [i for i, _ in st.lib.hits])


class EqHeaderTests(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_eq_header_only_under_list(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            lay = eq_layout()
            geo = lay["list_header"]
            self.assertEqual(geo["title"], "Equalizer")
            self.assertEqual(geo["desc_lines"], [])   # no "Shape the tone ..." subtitle
            self.assertGreaterEqual(lay["preset"][1], geo["content_top"] - 4)
            self.assertLessEqual(lay["slider_top"] + lay["slider_h"], lay["action"][1])
        with load_toml(PAD_TOML):
            self.assertIsNone(eq_layout()["list_header"])

if __name__ == "__main__":
    unittest.main()
