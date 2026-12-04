"""Modern (list skin) EQ page and preset radio list, built from the approved
mockups dev/preview/modern/dark/eq.png and eq-presets.png.

The EQ page: big 'Equalizer' title with '?' and the switch on the title row
(no toggle card, no subtitle, no curve box, no segmented preset strip), a
'Preset' row card with the current preset and a chevron, ten slider lines,
outlined 'reset' / 'save as preset'. The preset row opens a Speakers-style
radio list; a tap selects with the usual EQ rules and returns. Pad and toggle
themes keep their pages."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import cairo

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml
from testsupport.paths import dev_themes_dir  # noqa: E402
from testsupport.template import theme_skin  # noqa: E402

LIST_TOML = PAD_TOML + 'settings_style = "list"\n'
NAMES = ("flat", "warm", "smooth", "vocal", "bass", "custom")


def _state(preset="warm", on=True):
    from capstan_player_ui.eq import EqState
    from capstan_player_ui.model import UIState
    from capstan_player_ui.pages import SCREEN_EQ, Nav
    from capstan_widgets import sound as soundmod

    st = UIState(nav=Nav(screen=SCREEN_EQ))
    st.nav.stack = ["sound"]
    st.eq = EqState.from_sound({**soundmod.DEFAULT_STATE, "eq": preset})
    st.eq.select(preset)
    st.eq.enabled = on
    return st


def _ctl(st):
    from capstan_player_ui.gestures import Controller

    ctl = Controller(st, None, toast=lambda m: None)
    ctl.save_eq = lambda: None      # no DSP / sound.json in tests
    ctl._eq_timeout_add = lambda ms, fn: "pending"
    ctl._eq_timeout_remove = lambda token: None
    return ctl


def _draw(st, screen=None):
    from capstan_player_ui import layout as L
    from capstan_player_ui.render import draw_screen

    if screen:
        st.nav.screen = screen
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
    draw_screen(cairo.Context(surf), st)
    return surf


def _px(surf, x, y):
    surf.flush()
    d = surf.get_data()
    i = int(y) * surf.get_stride() + int(x) * 4
    b, g, r = d[i], d[i + 1], d[i + 2]
    return r, g, b


def _close(rgb, color01, tol=14):
    return all(abs(a - round(c * 255)) <= tol for a, c in zip(rgb, color01[:3]))


def _center(rect):
    x, y, w, h = rect
    return x + w / 2, y + h / 2


class EqListLayoutTests(unittest.TestCase):
    def test_title_row_preset_row_sliders_buttons_in_order(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            lay = eq_layout()
            self.assertEqual(lay["style"], "list")
            self.assertIsNone(lay["bar"])               # no separate toggle card
            self.assertEqual(lay["curve_h"], 0.0)       # no curve box
            geo = lay["list_header"]
            self.assertEqual(geo["title"], "Equalizer")
            self.assertEqual(geo["desc_lines"], [])
            px, py, pw, ph = lay["preset"]
            self.assertEqual((px, pw), (float(L.LEFT), float(L.INNER_W)))
            self.assertGreater(py, lay["switch"][1] + lay["switch"][3])
            self.assertGreater(lay["value_y"], py + ph)
            self.assertGreater(lay["slider_top"], lay["value_y"])
            self.assertGreater(lay["freq_y"], lay["slider_top"] + lay["slider_h"])
            b0, b1 = lay["buttons"]
            self.assertGreater(b0[1], lay["freq_y"])
            self.assertEqual(b0[1], b1[1])
            self.assertAlmostEqual(b0[2], b1[2])
            self.assertLessEqual(b0[1] + b0[3], L.MINI[1] - L.MINI_GAP)
            self.assertEqual(len(lay["centers"]), 10)
            self.assertLessEqual(lay["centers"][-1] + lay["slot"] / 2, L.RIGHT + 0.5)

    def test_switch_and_help_on_the_title_row(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            lay = eq_layout()
            hx, hy, hw, hh = lay["help"]
            sx, sy, sw, sh = lay["switch"]
            self.assertAlmostEqual(hy + hh / 2, lay["title_cy"], delta=0.5)
            self.assertAlmostEqual(sy + sh / 2, lay["title_cy"], delta=0.5)
            self.assertLess(hx + hw, sx)
            # the back/title hit ends before the '?'
            bx, _by, bw, _bh = lay["list_header"]["back_hit"]
            self.assertLess(bx + bw, hx - 16 + 1)

    @theme_skin   # the theme's own settings skin
    def test_other_themes_keep_their_eq_pages(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(PAD_TOML):
            lay = eq_layout()
            self.assertEqual(lay["style"], "pads")
            self.assertIsNotNone(lay["bar"])
            self.assertGreater(lay["curve_h"], 0)
        with load_toml(TOGGLE_TOML):
            self.assertEqual(eq_layout()["style"], "toggle")


class EqListDrawTests(unittest.TestCase):
    def test_hits_of_the_page(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            st = _state("warm")
            _draw(st)
            ids = [i for i, _ in st.lib.hits]
            for rid in ("title", "help:eq", "eq-switch", "eq-presets"):
                self.assertIn(rid, ids)
            self.assertEqual([i for i in ids if i.startswith("band:")], [f"band:{i}" for i in range(10)])
            self.assertFalse([i for i in ids if i.startswith("preset:")])   # no segmented strip
            self.assertNotIn("eq-toggle", ids)
            # not edited: reset / save are shown disabled, with no hits
            self.assertNotIn("eq-reset", ids)
            self.assertNotIn("eq-save", ids)
            st.eq.set_band(5, 3.0)
            _draw(st)
            ids = [i for i, _ in st.lib.hits]
            self.assertIn("eq-reset", ids)
            self.assertIn("eq-save", ids)
            rects = dict(st.lib.hits)
            self.assertEqual(rects["eq-presets"], eq_layout()["preset"])

    def test_selected_band_is_gold_with_ring_others_fg(self):
        from capstan_ui import style
        from capstan_player_ui.eq import LIST_RING_R, db_to_y, eq_layout

        with load_toml(LIST_TOML):
            st = _state("flat", on=True)
            st.eq.sel_band = 3
            surf = _draw(st)
            lay = eq_layout()
            y0 = db_to_y(0, lay["slider_top"], lay["slider_h"])
            self.assertTrue(_close(_px(surf, lay["centers"][3], y0), style.GOLD))
            self.assertTrue(_close(_px(surf, lay["centers"][6], y0), style.FG))
            # the ring: gold just inside its radius, left of the knob
            ring = [_px(surf, lay["centers"][3] - LIST_RING_R + d, y0 - 6) for d in (-1, 0, 1)]
            self.assertTrue(any(_close(p, style.GOLD, 60) for p in ring))

    def test_gold_fill_from_zero(self):
        from capstan_ui import style
        from capstan_player_ui.eq import db_to_y, eq_layout

        with load_toml(LIST_TOML):
            st = _state("bass", on=True)        # band 0 = +4 dB
            st.eq.sel_band = 9
            surf = _draw(st)
            lay = eq_layout()
            cx = lay["centers"][0]
            mid = db_to_y(2.0, lay["slider_top"], lay["slider_h"])
            self.assertTrue(_close(_px(surf, cx, mid), style.GOLD))
            below = db_to_y(-5.0, lay["slider_top"], lay["slider_h"])
            self.assertFalse(_close(_px(surf, cx, below), style.GOLD, 30))

    def test_drag_selects_the_band(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            st = _state("warm")
            ctl = _ctl(st)
            _draw(st)
            lay = eq_layout()
            x = lay["centers"][7]
            y = lay["slider_top"] + 20
            ctl.lib_press(x, y)
            self.assertEqual(st.eq.sel_band, 7)
            self.assertEqual(ctl.lib_release("drag", x, y, x, y), "eq-band")
            self.assertEqual(st.eq.drag_band, -1)
            self.assertEqual(st.eq.sel_band, 7)

    def test_renders_in_dark_list_without_ellipsis(self):
        from capstan_player_ui.render import render_png

        with load_toml(LIST_TOML):
            for preset in NAMES:
                st = _state(preset)
                st.eq.set_band(0, -10.0)
                with tempfile.TemporaryDirectory() as td:
                    p = render_png(st, Path(td) / "e.png")
                    self.assertGreater(Path(p).stat().st_size, 1000)


class EqPresetListTests(unittest.TestCase):
    def test_layout_one_card_six_rows(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.eq import PRESET_DESC, PRESET_TITLE, preset_list_layout

        with load_toml(LIST_TOML):
            lay = preset_list_layout()
            self.assertEqual(lay["header"]["title"], PRESET_TITLE)
            self.assertEqual(" ".join(lay["header"]["desc_lines"]), PRESET_DESC)
            self.assertEqual(PRESET_DESC, "Pick a starting curve. Moving any band makes it custom.")
            self.assertEqual([r["id"] for r in lay["rows"]], list(NAMES))
            cx, cy, cw, ch = lay["card"]
            self.assertAlmostEqual(ch, lay["row_h"] * 6)
            for r in lay["rows"]:
                x, y, w, h = r["rect"]
                self.assertTrue(cy <= y and y + h <= cy + ch + 0.01)
                sx, _sy, sw, _sh = r["spark"]
                self.assertLessEqual(sx + sw, x + w)          # right-aligned preview inside the row
            self.assertLessEqual(cy + ch, L.MINI[1] - L.MINI_GAP)

    def test_hits_and_gold_bullet_and_preview(self):
        from capstan_player_ui import listpage
        from capstan_ui import listskin as S
        from capstan_ui import style
        from capstan_player_ui.eq import preset_list_layout
        from capstan_player_ui.pages import SCREEN_EQ_PRESETS

        with load_toml(LIST_TOML):
            st = _state("warm")
            surf = _draw(st, SCREEN_EQ_PRESETS)
            ids = [i for i, _ in st.lib.hits]
            self.assertEqual([i for i in ids if i.startswith("preset:")], [f"preset:{n}" for n in NAMES])
            self.assertIn("title", ids)
            lay = preset_list_layout()
            rows = {r["id"]: r for r in lay["rows"]}
            for name in ("warm", "smooth"):
                x, y, w, h = rows[name]["rect"]
                c = _px(surf, x + listpage.CARD_PAD + S.RADIO_R, y + h / 2)
                self.assertEqual(_close(c, style.GOLD), name == "warm")
            # warm preview (left end at +2 dB) is gold; flat's is not
            sx, sy, sw, sh = rows["flat"]["spark"]
            pf = _px(surf, sx + sw / 2, sy + sh / 2)
            self.assertFalse(_close(pf, style.GOLD, 30))
            self.assertTrue(_close(pf, style.MUTED, 60))

    def test_preset_row_opens_list_and_tap_selects_and_returns(self):
        from capstan_player_ui.eq import eq_layout
        from capstan_player_ui.pages import SCREEN_EQ, SCREEN_EQ_PRESETS

        with load_toml(LIST_TOML):
            st = _state("flat", on=False)
            ctl = _ctl(st)
            _draw(st)
            x, y = _center(eq_layout()["preset"])
            self.assertEqual(ctl.lib_tap(x, y), "open:eq-presets")
            self.assertEqual(st.nav.screen, SCREEN_EQ_PRESETS)
            self.assertEqual(st.nav.stack[-1], SCREEN_EQ)
            _draw(st)
            rect = dict(st.lib.hits)["preset:vocal"]
            self.assertEqual(ctl.lib_tap(*_center(rect)), "eq-preset")
            self.assertEqual(st.nav.screen, SCREEN_EQ)
            self.assertEqual(st.eq.preset, "vocal")
            self.assertTrue(st.eq.enabled)                 # a non-flat preset turns the EQ on
            # flat turns it off again (the usual rule)
            ctl.eq_tap("eq-presets")
            _draw(st)
            self.assertEqual(ctl.lib_tap(*_center(dict(st.lib.hits)["preset:flat"])), "eq-preset")
            self.assertFalse(st.eq.enabled)
            self.assertEqual(st.eq.preset, "flat")
            # an all-zero custom also turns it off
            ctl.eq_tap("eq-presets")
            _draw(st)
            ctl.lib_tap(*_center(dict(st.lib.hits)["preset:custom"]))
            self.assertEqual(st.eq.preset, "custom")
            self.assertFalse(st.eq.enabled)

    def test_back_and_swipe_return_to_eq_and_sound_tab_pops_to_root(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.pages import SCREEN_EQ, SCREEN_SOUND

        with load_toml(LIST_TOML):
            st = _state("warm")
            st.nav.stack = [SCREEN_SOUND]
            ctl = _ctl(st)
            ctl.eq_tap("eq-presets")
            _draw(st)
            self.assertEqual(ctl.lib_tap(*_center(dict(st.lib.hits)["title"])), "screen")
            self.assertEqual(st.nav.screen, SCREEN_EQ)
            self.assertEqual(st.eq.preset, "warm")           # back changes nothing
            ctl.eq_tap("eq-presets")
            ctl.lib_swipe("right")
            self.assertEqual(st.nav.screen, SCREEN_EQ)
            ctl.eq_tap("eq-presets")
            self.assertEqual(ctl.lib_key("Escape"), "screen")
            self.assertEqual(st.nav.screen, SCREEN_EQ)
            ctl.eq_tap("eq-presets")
            self.assertTrue(L.dock_visible(st))
            sound_tab = dict(L.dock_tab_rects())["sound"]
            self.assertEqual(ctl.dock_tap(*_center(sound_tab)), "dock")
            self.assertEqual(st.nav.screen, SCREEN_SOUND)
            self.assertEqual(st.nav.stack, [])

    def test_switch_on_title_row_toggles(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            st = _state("warm", on=True)
            ctl = _ctl(st)
            _draw(st)
            x, y = _center(eq_layout()["switch"])
            self.assertEqual(ctl.lib_tap(x, y), "eq-toggle")
            self.assertFalse(st.eq.enabled)
            self.assertEqual(st.eq.preset, "flat")           # off resets to flat (Nov 16 rule)
            _draw(st)
            self.assertEqual(ctl.lib_tap(x, y), "eq-toggle")
            self.assertTrue(st.eq.enabled)

    def test_swipe_on_preset_row_cycles(self):
        from capstan_player_ui.eq import eq_layout, eq_swipe_zone

        with load_toml(LIST_TOML):
            st = _state("warm")
            ctl = _ctl(st)
            lay = eq_layout()
            x, y = _center(lay["preset"])
            self.assertEqual(eq_swipe_zone(x, y, lay), "preset")
            self.assertEqual(eq_swipe_zone(lay["centers"][2], lay["slider_top"] + 30, lay), "slider")
            self.assertEqual(ctl.lib_release("left", x + 30, y, x, y), "eq-preset")
            self.assertEqual(st.eq.preset, "smooth")
            # a right swipe below the sliders goes back
            bx, by = _center(lay["buttons"][0])
            self.assertEqual(ctl._eq_preset_swipe("right", bx, by), "")

    def test_help_opens_eq_topic(self):
        from capstan_player_ui.eq import eq_layout

        with load_toml(LIST_TOML):
            st = _state("warm")
            ctl = _ctl(st)
            _draw(st)
            self.assertEqual(ctl.lib_tap(*_center(eq_layout()["help"])), "help:eq")

    def test_preset_page_is_a_sound_screen(self):
        from capstan_player_ui.dock import tab_for_screen
        from capstan_player_ui.pages import SCREEN_EQ_PRESETS, SCREENS, SOUND_SCREENS

        self.assertIn(SCREEN_EQ_PRESETS, SOUND_SCREENS)
        self.assertIn(SCREEN_EQ_PRESETS, SCREENS)
        self.assertEqual(tab_for_screen(SCREEN_EQ_PRESETS), "sound")


MODERN = dev_themes_dir() / "modern"


@unittest.skipUnless((MODERN / "theme.toml").is_file(), "modern theme not on this box")
class ModernGoldTests(unittest.TestCase):
    """With the real modern theme: the active bullet uses the theme gold
    (#C39F64 dark, #C9A227 bright)."""

    def _run(self, mode, hexgold):
        from capstan_ui import style, theme
        from capstan_player_ui import listpage
        from capstan_ui import listskin as S
        from capstan_player_ui.eq import preset_list_layout
        from capstan_player_ui.pages import SCREEN_EQ_PRESETS

        keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE")
        old = {k: os.environ.get(k) for k in keys}
        os.environ["CAPSTAN_THEME_DIR"] = str(MODERN)
        os.environ["CAPSTAN_THEME_MODE"] = mode
        try:
            style.retheme(theme.reload(MODERN))
            self.assertEqual(theme.to_hex(style.GOLD).lower(), hexgold)
            st = _state("warm")
            surf = _draw(st, SCREEN_EQ_PRESETS)
            r = {x["id"]: x for x in preset_list_layout()["rows"]}["warm"]["rect"]
            c = _px(surf, r[0] + listpage.CARD_PAD + S.RADIO_R, r[1] + r[3] / 2)
            self.assertTrue(_close(c, style.GOLD, 6), c)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            style.retheme(theme.reload())

    def test_dark(self):
        self._run("dark", "#c39f64")

    def test_bright(self):
        self._run("bright", "#c9a227")


if __name__ == "__main__":
    unittest.main()
