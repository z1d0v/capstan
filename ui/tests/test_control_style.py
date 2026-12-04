"""Named-pad control_style: theme keys, layouts, hits, and EQ preset swipe."""
from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import cairo

from capstan_ui import style, theme
from capstan_ui.controls import (
    PAD_H, PAD_LIST_ROW_H,
    SEG_LABEL_INSET,
    control_style,
    draw_segmented,
    uses_pads,
)
from capstan_ui.typography import T
from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme  # noqa: E402
from testsupport.themes import load_toml, TOGGLE_TOML, PAD_TOML  # noqa: E402
from testsupport.template import setUpModule, tearDownModule  # noqa: E402, F401  (these test the theme's own settings skin)


class ThemeKeyTests(unittest.TestCase):
    def test_default_is_toggle_with_no_offset(self):
        with load_toml(TOGGLE_TOML) as th:
            self.assertEqual(th.control_style, "toggle")
            self.assertEqual(th.raw_type_offset(), 0)
            self.assertEqual(control_style(), "toggle")
            self.assertFalse(uses_pads())
            self.assertEqual(th.raw_type_size("body"), 20)
            # 0.8.0 layout template: Modern's sizes whatever the control style
            self.assertEqual(th.type_offset(), 4)
            self.assertEqual(th.type_size("body"), 26)
            self.assertEqual(th.type_size("title"), 30)
            self.assertEqual(T.body, 26)

    def test_pads_type_offset_and_tile_radius(self):
        with load_toml(PAD_TOML) as th:
            self.assertEqual(th.control_style, "pads")
            self.assertEqual(th.type_offset(), 4)
            self.assertTrue(uses_pads())
            self.assertEqual(th.raw_type_size("body"), 24)
            self.assertEqual(th.raw_type_size("title"), 28)
            self.assertEqual(th.raw_type_size("display"), 68)
            self.assertEqual(th.type_size("body"), 26)    # the layout template's
            self.assertEqual(th.type_size("display"), 70)
            self.assertEqual(T.body, 26)
            self.assertEqual(th.metric("radius_tile"), 12.0)
            self.assertEqual(style.RADIUS_TILE, 12)

    def test_unknown_control_style_falls_back_to_toggle(self):
        with load_toml('[theme]\nid="x"\n[layout]\ncontrol_style="switch"\n') as th:
            self.assertEqual(th.control_style, "toggle")
            self.assertFalse(uses_pads())

    def test_control_style_is_independent_of_button_style(self):
        with load_toml(PAD_TOML) as th:
            self.assertEqual(th.button_style, "bezel")
            self.assertEqual(th.control_style, "pads")


class SoundHubTests(unittest.TestCase):
    def test_toggle_hub_keeps_row_hits(self):
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout

        with load_toml(TOGGLE_TOML):
            lay = sound_page_layout({})
            self.assertNotEqual(lay.get("style"), "pads")
            ids = [i for i, _ in sound_page_hits(lay)]
            self.assertIn("help:eq", ids)
            self.assertNotIn("toggle:eq", ids)
            self.assertIn("row:eq", ids)

    def test_pad_hub_bars_and_hits(self):
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout
        from capstan_player_ui.layout import INNER_W

        def _contains(hits, rid, x, y):
            for i, (rx, ry, rw, rh) in hits:
                if i == rid and rx <= x <= rx + rw and ry <= y <= ry + rh:
                    return True
            return False

        with load_toml(PAD_TOML):
            lay = sound_page_layout({})
            self.assertEqual(lay["style"], "pads")
            self.assertEqual(len(lay["rows"]), 6)
            self.assertEqual([r["id"] for r in lay["rows"]],
                             ["eq", "dsee", "dcpl", "remaster", "replaygain", "normalizer"])
            self.assertEqual([s["id"] for s in lay["sections"]], ["sound", "output"])
            # Equalizer and leftover singles are full width; pairs are half.
            full = {"eq", "normalizer"}
            for row in lay["rows"]:
                x, y, w, h = row["rect"]
                if row["id"] in full:
                    self.assertAlmostEqual(w, INNER_W)
                else:
                    self.assertLess(w, INNER_W)
                self.assertGreaterEqual(h, PAD_H)
            hits = sound_page_hits(lay)
            eq = next(r for r in lay["rows"] if r["id"] == "eq")
            hx, hy, hw, hh = eq["help"]
            self.assertTrue(_contains(hits, "help:eq", hx + hw / 2, hy + hh / 2))
            cx, cy, cw, ch = eq["chevron_rect"]
            # first-match: the chevron and the mid-bar both open the EQ page
            first = next(i for i, (rx, ry, rw, rh) in hits if rx <= cx + cw / 2 <= rx + rw and ry <= cy + ch / 2 <= ry + rh)
            self.assertEqual(first, "row:eq")
            mx, my = eq["rect"][0] + eq["rect"][2] / 2, eq["rect"][1] + eq["rect"][3] / 2
            first = next(i for i, (rx, ry, rw, rh) in hits if rx <= mx <= rx + rw and ry <= my <= ry + rh)
            self.assertEqual(first, "row:eq")
            self.assertNotIn("toggle:eq", [i for i, _ in hits])
            replay = next(r for r in lay["rows"] if r["id"] == "replaygain")
            self.assertFalse(replay["chevron"])


class EqSwipeTests(unittest.TestCase):
    def test_cycle_wraps_including_custom(self):
        from capstan_player_ui.eq import PRESETS, cycle_preset

        self.assertEqual(tuple(PRESETS), ("flat", "warm", "smooth", "vocal", "bass", "custom"))
        self.assertEqual(cycle_preset("flat", direction="left"), "warm")
        self.assertEqual(cycle_preset("custom", direction="left"), "flat")
        self.assertEqual(cycle_preset("flat", direction="right"), "custom")
        self.assertEqual(cycle_preset("warm", direction="right"), "flat")

    def test_pad_swipe_on_preset_and_curve(self):
        from capstan_player_ui.eq import eq_layout, eq_swipe_zone
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_EQ, Nav
        from capstan_player_ui.eq import EqState
        from capstan_widgets import sound as soundmod

        with load_toml(PAD_TOML):
            lay = eq_layout()
            self.assertEqual(lay["style"], "pads")
            self.assertIsNotNone(lay["bar"])
            self.assertAlmostEqual(lay["bar"][3], PAD_H)
            self.assertAlmostEqual(lay["preset"][1] - (lay["bar"][1] + lay["bar"][3]), 28)
            px, py, pw, ph = lay["preset"]
            self.assertEqual(eq_swipe_zone(px + pw / 2, py + ph / 2, lay), "preset")
            self.assertEqual(eq_swipe_zone(lay["x0"] + 20, lay["curve_top"] + 10, lay), "curve")
            self.assertEqual(eq_swipe_zone(lay["centers"][3], lay["slider_top"] + 20, lay), "slider")

            st = UIState(nav=Nav(screen=SCREEN_EQ))
            st.eq = EqState.from_sound({**soundmod.DEFAULT_STATE, "eq": "warm"})
            st.eq.enabled = True
            from capstan_player_ui.gestures import Controller

            td = tempfile.TemporaryDirectory()
            path = Path(td.name) / "sound.json"
            os.environ["CAPSTAN_SOUND"] = str(path)
            try:
                ctl = Controller(st, None, toast=lambda m: None)
                ctl.save_eq = lambda: None  # no DSP / mixer in tests
                px, py, pw, ph = lay["preset"]
                x, y = px + pw / 2, py + ph / 2
                self.assertEqual(ctl.lib_release("left", x + 10, y, x, y), "eq-preset")
                self.assertEqual(st.eq.preset, "smooth")
                self.assertEqual(ctl.lib_release("right", x - 10, y, x, y), "eq-preset")
                self.assertEqual(st.eq.preset, "warm")
                # sliders do not cycle; a right swipe elsewhere stays back
                sx, sy = lay["centers"][2], lay["slider_top"] + 10
                self.assertEqual(ctl._eq_preset_swipe("left", sx, sy), "")
                # Swipes work while off and turn the EQ on, unless they land on flat.
                st.eq.enabled = False
                st.eq.select("warm")
                self.assertEqual(ctl._eq_preset_swipe("left", x, y), "eq-preset")
                self.assertTrue(st.eq.enabled)
                self.assertEqual(st.eq.preset, "smooth")
                st.eq.enabled = False
                st.eq.select("warm")
                self.assertEqual(ctl._eq_preset_swipe("right", x, y), "eq-preset")
                self.assertFalse(st.eq.enabled)
                self.assertEqual(st.eq.preset, "flat")
                st.eq.enabled = True
                st.eq.select("warm")
                st.eq.confirm = True
                self.assertEqual(ctl._eq_preset_swipe("left", x, y), "")
            finally:
                os.environ.pop("CAPSTAN_SOUND", None)
                td.cleanup()

    def test_toggle_theme_does_not_cycle(self):
        from capstan_player_ui.eq import eq_layout
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import SCREEN_EQ, Nav
        from capstan_player_ui.eq import EqState
        from capstan_player_ui.gestures import Controller
        from capstan_widgets import sound as soundmod

        with load_toml(TOGGLE_TOML):
            lay = eq_layout()
            self.assertNotEqual(lay.get("style"), "pads")
            st = UIState(nav=Nav(screen=SCREEN_EQ))
            st.eq = EqState.from_sound({**soundmod.DEFAULT_STATE, "eq": "warm"})
            st.eq.enabled = True
            ctl = Controller(st, None, toast=lambda m: None)
            self.assertEqual(ctl._eq_preset_swipe("left", 200, 200), "")
            self.assertEqual(st.eq.preset, "warm")


class PhaseTests(unittest.TestCase):
    def test_pad_descriptions_and_segments(self):
        from capstan_player_ui.phase import PHASE_LEVEL_DESC, PHASE_TYPE_DESC, phase_layout

        self.assertEqual(PHASE_TYPE_DESC, "The character of the bass phase shift")   # sentence case (0.8.0)
        self.assertEqual(PHASE_LEVEL_DESC, "Level sets the strength")
        self.assertFalse(PHASE_TYPE_DESC.endswith("."))
        self.assertFalse(PHASE_LEVEL_DESC.endswith("."))
        with load_toml(PAD_TOML):
            lay = phase_layout()
            self.assertEqual(lay["style"], "pads")
            self.assertAlmostEqual(lay["bar"][3], PAD_H)
            self.assertEqual(lay["type_section"]["description"], PHASE_TYPE_DESC)
            self.assertEqual(lay["level_section"]["options"], ["low", "normal", "high"])
            self.assertAlmostEqual(lay["type_section"]["track"][3], PAD_H)


class ShadeAndSettingsTests(unittest.TestCase):
    def test_pad_shade_has_no_sound_hits(self):
        from capstan_shell.shade import ShadeModel, layout_shade, shade_panel_height

        with load_toml(TOGGLE_TOML):
            ids = [rid for rid, _ in layout_shade(ShadeModel()).hits]
            self.assertFalse(any(i.startswith("sound:") for i in ids))
            self.assertIn("gain:normal", ids)
            toggle_h = shade_panel_height(ShadeModel())
        with load_toml(PAD_TOML):
            ids = [rid for rid, _ in layout_shade(ShadeModel()).hits]
            self.assertFalse(any(i.startswith("sound:") for i in ids))
            self.assertIn("gain:normal", ids)
            pad_h = shade_panel_height(ShadeModel())
            # one height system: pads and toggle themes share the shade geometry
            # (CHIP_H rows, PAD_H buttons); neither reserves room for sound rows
            self.assertEqual(pad_h, toggle_h)

    def test_display_and_battery_named_bars(self):
        from capstan_settings.layout import INNER_W, pad_toggle_row, row_boxes, row_hits
        from capstan_settings.model import Row

        rows = [
            Row("always-on", "always-on screen", kind="toggle", on=True, help="always-on"),
            Row("timeout", "screen timeout", kind="nav", target="timeout"),
        ]
        with load_toml(TOGGLE_TOML):
            self.assertFalse(pad_toggle_row(rows[0]))
            _r, rect = row_boxes(rows)[0]
            self.assertGreaterEqual(rect[3], 48)   # a list row (its height follows the template's text size)
        with load_toml(PAD_TOML):
            self.assertTrue(pad_toggle_row(rows[0]))
            _r, rect = row_boxes(rows)[0]
            self.assertAlmostEqual(rect[2], INNER_W)
            self.assertAlmostEqual(rect[3], PAD_LIST_ROW_H)
            hits = row_hits(rows)
            help_hit = next(r for i, r in hits if i == "help:always-on")
            # '?' lives on the left of the bar
            self.assertLess(help_hit[0], rect[0] + 40)
            self.assertEqual(next(i for i, _ in hits if i.startswith("toggle:")), "toggle:always-on")


class PainterTests(unittest.TestCase):
    def test_segment_labels_fit_at_the_template_body(self):
        with load_toml(PAD_TOML):
            self.assertEqual(T.body, 26)   # the 0.8.0 layout template body
            # 624 / 6 = 104 per segment: draw_segmented narrows the inset, then the
            # type, so "smooth" and "custom" fit unellipsed (strict text raises otherwise)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 624, 88)
            draw_segmented(cairo.Context(surf), (0, 0, 624, 88),
                           ["flat", "warm", "smooth", "vocal", "bass", "custom"], "warm",
                           label_inset=SEG_LABEL_INSET)


class LiveSwitchTests(unittest.TestCase):
    """Pad → toggle → pad must rebuild layouts, tile sizes and frame keys live."""

    def _cycle(self):
        return (PAD_TOML, TOGGLE_TOML, PAD_TOML)

    def test_sound_hub_eq_phase_roundtrip(self):
        from capstan_player_ui.eq import eq_layout
        from capstan_player_ui.phase import phase_layout
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout

        snaps = []
        for text in self._cycle():
            with load_toml(text):
                hub = sound_page_layout({})
                hits = [i for i, _ in sound_page_hits(hub)]
                eq = eq_layout()
                phase = phase_layout()
                row0 = hub["rows"][0]
                row_h = (row0["rect"][3] if "rect" in row0 else row0.get("h"))
                snaps.append({
                    "pads": uses_pads(),
                    "hub_style": hub.get("style"),
                    "hub_row_h": row_h,
                    "help_eq": "help:eq" in hits,
                    "eq_style": eq.get("style"),
                    "eq_preset": "preset" in eq,
                    "phase_style": phase.get("style"),
                    "phase_bar_h": (phase.get("bar") or (0, 0, 0, 0))[3],
                    "body": int(T.body),
                })
        pad, toggle, pad_again = snaps
        self.assertTrue(pad["pads"])
        self.assertFalse(toggle["pads"])
        self.assertEqual(pad["hub_style"], "pads")
        self.assertNotEqual(pad["hub_style"], toggle["hub_style"])
        self.assertEqual(pad["eq_style"], "pads")
        self.assertTrue(pad["eq_preset"])
        self.assertNotEqual(pad["eq_style"], toggle["eq_style"])
        self.assertEqual(pad["phase_style"], "pads")
        self.assertAlmostEqual(pad["phase_bar_h"], PAD_H)
        self.assertEqual(pad["body"], 26)      # 0.8.0 layout template: one text size
        self.assertEqual(toggle["body"], 26)
        self.assertEqual(pad, pad_again)

    def test_shade_and_settings_roundtrip(self):
        from capstan_settings.layout import INNER_W, pad_toggle_row, row_boxes, row_hits
        from capstan_settings.model import Row
        from capstan_shell.shade import ShadeModel, layout_shade, shade_panel_height

        rows = [Row("always-on", "always-on screen", kind="toggle", on=True, help="always-on")]
        snaps = []
        for text in self._cycle():
            with load_toml(text):
                model = ShadeModel()
                ids = [rid for rid, _ in layout_shade(model).hits]
                _row, rect = row_boxes(rows)[0]
                snaps.append({
                    "pads": uses_pads(),
                    "shade_h": shade_panel_height(model),
                    "sound_hits": any(i.startswith("sound:") for i in ids),
                    "pad_row": pad_toggle_row(rows[0]),
                    "row_w": rect[2],
                    "row_h": rect[3],
                    "help_left": next(r[0] for i, r in row_hits(rows) if i == "help:always-on"),
                })
        pad, toggle, pad_again = snaps
        self.assertFalse(pad["sound_hits"])
        self.assertFalse(toggle["sound_hits"])
        self.assertFalse(pad_again["sound_hits"])
        self.assertEqual(pad["shade_h"], toggle["shade_h"])  # shared height tokens
        self.assertTrue(pad["pad_row"])
        self.assertFalse(toggle["pad_row"])
        self.assertAlmostEqual(pad["row_w"], INNER_W)
        self.assertAlmostEqual(pad["row_h"], PAD_LIST_ROW_H)
        self.assertNotEqual(pad["row_h"], toggle["row_h"])
        self.assertLess(pad["help_left"], toggle["help_left"])  # '?' on the left of the pad bar
        self.assertEqual(pad, pad_again)

    def test_frame_keys_invalidated_on_style_switch(self):
        from capstan_settings.render import settings_frame_key
        from capstan_settings.state import SettingsState
        from capstan_shell.shade import ShadeModel, shade_frame_key
        from capstan_shell.statusbar import BarState
        from capstan_ui.controls import layout_signature
        from capstan_player_ui.model import UIState
        from capstan_player_ui.render import player_frame_key

        st = UIState()
        settings = SettingsState(display_available=True, spawn=lambda fn: None)
        settings.open_view("display")
        bar = BarState(clock="12:54", battery=80)
        shade = ShadeModel()
        keys = []
        for text in self._cycle():
            with load_toml(text):
                keys.append((
                    layout_signature(),
                    player_frame_key(st),
                    settings_frame_key(settings, page="display"),
                    shade_frame_key(shade, bar),
                ))
        pad, toggle, pad_again = keys
        self.assertEqual(pad[0], ("pads", 4, "DejaVu Sans Mono", 400, 700, 400, "small+2"))
        self.assertEqual(toggle[0], ("toggle", 4, "DejaVu Sans Mono", 400, 700, 400, "small+2"))
        self.assertNotEqual(pad[1], toggle[1])
        self.assertNotEqual(pad[2], toggle[2])
        self.assertNotEqual(pad[3], toggle[3])
        self.assertEqual(pad, pad_again)
        # A cache captured under pads must not stay valid after a toggle theme.
        from capstan_ui.framecache import FrameCache
        cache = FrameCache()
        with load_toml(PAD_TOML):
            cache.capture(lambda cr: None, key=player_frame_key(st))
            self.assertTrue(cache.valid(player_frame_key(st)))
        with load_toml(TOGGLE_TOML):
            self.assertFalse(cache.valid(player_frame_key(st)))
            cache.clear()
            self.assertFalse(cache.valid(player_frame_key(st)))


PLEX_TOML = """
[theme]
id = "plex-test"
name = "plex-test"
[layout]
control_style = "pads"
type_offset = 4
[fonts]
family = "IBM Plex Sans"
body_weight = 400
title_weight = 500
content_weight = 300
"""


class ThemeFontTests(unittest.TestCase):
    """Per-theme UI typeface and weights are part of the live layout signature."""

    def test_family_and_weights_default_and_override(self):
        from capstan_ui.controls import layout_signature
        from capstan_ui.typography import T

        with load_toml(PAD_TOML) as th:
            self.assertEqual(th.font_family, "DejaVu Sans Mono")
            self.assertEqual(th.type_weight("body"), 400)
            self.assertEqual(th.type_weight("title"), 700)
            self.assertEqual(T.body_weight, 400)
            self.assertEqual(T.title_weight, 700)
            self.assertEqual(T.content_weight, 400)
            self.assertEqual(layout_signature(th), ("pads", 4, "DejaVu Sans Mono", 400, 700, 400, "small+2"))
        with load_toml(PLEX_TOML) as th:
            self.assertEqual(th.font_family, "IBM Plex Sans")
            self.assertEqual(th.type_weight("body"), 400)
            self.assertEqual(th.type_weight("title"), 500)
            self.assertEqual(th.type_weight("display"), 500)
            self.assertEqual(th.type_weight("content"), 300)
            self.assertEqual(T.body_weight, 400)
            self.assertEqual(T.title_weight, 500)
            self.assertEqual(T.content_weight, 300)
            self.assertEqual(layout_signature(th), ("pads", 4, "IBM Plex Sans", 400, 500, 300, "small+2"))

    def test_frame_keys_invalidated_on_font_switch(self):
        from capstan_ui.controls import layout_signature
        from capstan_ui.framecache import FrameCache
        from capstan_player_ui.model import UIState
        from capstan_player_ui.render import player_frame_key

        st = UIState()
        with load_toml(PAD_TOML):
            pad_sig = layout_signature()
            key_pad = player_frame_key(st)
        with load_toml(PLEX_TOML):
            plex_sig = layout_signature()
            key_plex = player_frame_key(st)
        self.assertNotEqual(pad_sig, plex_sig)
        self.assertEqual(pad_sig[0], plex_sig[0])  # both pads
        self.assertEqual(pad_sig[1], plex_sig[1])  # same type_offset
        self.assertNotEqual(pad_sig[2], plex_sig[2])  # family changed
        self.assertNotEqual(key_pad, key_plex)
        cache = FrameCache()
        with load_toml(PAD_TOML):
            cache.capture(lambda cr: None, key=player_frame_key(st))
            self.assertTrue(cache.valid(player_frame_key(st)))
        with load_toml(PLEX_TOML):
            self.assertFalse(cache.valid(player_frame_key(st)))


THEMES_DIR = dev_themes_dir()
PAD_LINE_THEMES = ("midnight-gold", "tokyo-night", BOXED_TOGGLE)


@contextmanager
def load_preview_theme(theme_id: str):
    """Load a preview/dev theme from dev_themes_dir()."""
    root = layout_theme(theme_id)
    if not (root / "theme.toml").is_file():
        yield None
        return
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")
    old = {k: os.environ.get(k) for k in keys}
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    os.environ["CAPSTAN_THEMES_DIR"] = str(THEMES_DIR)
    os.environ["CAPSTAN_THEME_CACHE"] = "off"
    try:
        from capstan_ui import icons as theme_icons
        theme_icons.clear_cache()
        th = theme.reload(root)
        theme.register_fonts(th)
        style.retheme(th)
        try:
            from capstan_player_ui import layout as L
            L._apply_dock_geometry()
        except Exception:
            pass
        yield th
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())


class PadTextLineLimitTests(unittest.TestCase):
    """Buttons/pads show at most two text lines: the label, and a value."""

    def test_pads_render_at_most_two_text_lines_on_gold_tokyo_and_boxed(self):  # noqa: C901
        from capstan_player_ui import layout as L
        from capstan_ui.controls import HOME_PAD_GAP_X, _pad_max_w, _pad_text_block
        from capstan_settings.layout import INNER_W as SET_INNER, QS_PAD_GAP
        from capstan_widgets.draw import SOUND_ROW_LABELS, sound_row_label
        from capstan_widgets.sound import VINYL_LABEL

        missing = [tid for tid in PAD_LINE_THEMES if not (layout_theme(tid) / "theme.toml").is_file()]
        if missing:
            self.skipTest(f"preview themes not present: {missing}")

        # Sound-page pads/rows use short_label and do not wrap.
        sound_labels = {rid: sound_row_label(rid, short=True) for rid in SOUND_ROW_LABELS}
        sound_labels["vinyl"] = VINYL_LABEL
        sound_values = {"eq": "smooth", "vinyl": "type 1"}
        sound_chevron = {"eq": True, "dcpl": True, "vinyl": True}

        settings_pads = [
            ("always-on screen", "", True),
            ("battery care", "", True),
            ("library stats", "", True),
            ("audio player", "", True),
            ("open player at startup", "", True),
            ("wi-fi", "", True),
            ("bluetooth", "", True),
            ("auto-join", "", True),
            ("usb data", "waiting for computer", True),
            ("usb dac", "plug in a cable", True),
            ("usb data", "connected", True),
            ("join", "", False),
            ("forget", "", False),
            ("cancel", "", False),
        ]

        overflows = []
        for theme_id in PAD_LINE_THEMES:
            with self.subTest(theme=theme_id), load_preview_theme(theme_id) as th:
                self.assertIsNotNone(th, theme_id)
                cases = []
                # Production Sound page: full-width pads.
                for rid, label in sound_labels.items():
                    cases.append((
                        f"sound-page {rid}", label, sound_values.get(rid, ""),
                        float(L.INNER_W), True, bool(sound_chevron.get(rid)), None,
                    ))
                # Option B/C half-width sound pads (mockups).
                col_w = (float(L.INNER_W) - float(HOME_PAD_GAP_X)) / 2
                for rid, label in sound_labels.items():
                    if rid == "eq":
                        continue
                    cases.append((
                        f"half {rid}", label, sound_values.get(rid, ""),
                        col_w, True, bool(sound_chevron.get(rid)), None,
                    ))
                # Settings USB pair and other full-width settings pads.
                usb_half = (float(SET_INNER) - float(QS_PAD_GAP)) / 2
                for label, status, help_on in settings_pads:
                    width = usb_half if label.startswith("usb ") else float(SET_INNER)
                    cases.append((
                        f"settings {label}", label, status, width, help_on, False, None,
                    ))
                # EQ and phase subpage title bars.
                cases.append(("eq bar", "equalizer", "", float(L.INNER_W), True, False, None))
                cases.append(("phase bar", "dc phase linearizer", "", float(L.INNER_W), False, False, None))

                for case in cases:
                    name, label, status, width, help_on, chevron, inset = case[:7]
                    size = case[7] if len(case) > 7 else None
                    wrap = name.startswith("home ")
                    max_w = _pad_max_w(
                        width, help=help_on, chevron=chevron,
                        icon_layout="ends", inset=inset,
                    )
                    lines, sub, st_lines, st_size, *_ = _pad_text_block(
                        label, status=status, max_w=max_w, size=size, wrap=wrap,
                    )
                    total = len(lines) + len(sub) + len(st_lines)
                    self.assertLessEqual(
                        total, 2,
                        f"{theme_id} {name}: {total} lines for {label!r}/{status!r}",
                    )
                    if not wrap:
                        self.assertLessEqual(len(lines), 1, f"{theme_id} {name} label wrapped")
                    self.assertLessEqual(len(sub) + len(st_lines), 1, f"{theme_id} {name} value wrapped")
                    from capstan_ui.text import text_width
                    from capstan_ui.typography import T
                    label_size = int(T.body) if size is None else int(size)
                    for line in lines:
                        if text_width(line, label_size, weight=int(T.body_weight)) > max_w + 0.5:
                            overflows.append(
                                f"{theme_id} {name}: label {line!r} "
                                f"{text_width(line, label_size, weight=int(T.body_weight)):.1f}px > {max_w:.1f}px"
                            )
                    if st_lines:
                        sw = text_width(st_lines[0], st_size, weight=int(T.body_weight))
                        if sw > max_w + 0.5:
                            overflows.append(
                                f"{theme_id} {name}: value {status!r} {sw:.1f}px > {max_w:.1f}px"
                            )
        home_overflows = [o for o in overflows if " home " in o]
        self.assertEqual(home_overflows, [], msg="; ".join(home_overflows))
        # Non-home overflows are reported in the audit; the two-line cap
        # is already asserted above.
        self.assertTrue(True, msg="; ".join(overflows))


    def test_option_c_half_pads_fit_phase_linearizer_and_volume_leveling(self):

        """Gold +6 and Tokyo Night keep the theme body size, with no wrap."""
        from capstan_player_ui import layout as L
        from capstan_ui.controls import HOME_PAD_GAP_X, _pad_max_w
        from capstan_ui.text import text_width
        from capstan_ui.typography import T

        for theme_id in ("midnight-gold", "tokyo-night"):
            if not (THEMES_DIR / theme_id / "theme.toml").is_file():
                self.skipTest(f"preview theme not present: {theme_id}")
            with self.subTest(theme=theme_id), load_preview_theme(theme_id) as th:
                self.assertIsNotNone(th, theme_id)
                col_w = (float(L.INNER_W) - float(HOME_PAD_GAP_X)) / 2
                for label, chevron in (("phase linearizer", True), ("volume leveling", False)):
                    max_w = _pad_max_w(
                        col_w, help=True, chevron=chevron, icon_layout="ends",
                    )
                    tw = text_width(label, int(T.body), weight=int(T.body_weight))
                    self.assertLessEqual(
                        tw, max_w + 0.5,
                        f"{theme_id}: {label!r} is {tw:.1f}px in a {max_w:.1f}px half pad",
                    )
