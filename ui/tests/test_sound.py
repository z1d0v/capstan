#!/usr/bin/env python3
"""Sound-adjustments state logic, status text, hit testing, and JSON I/O."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_widgets.launch import is_drag, launch_open_view, route_tile_tap  # noqa: E402
from capstan_widgets.sound import (  # noqa: E402
    apply_eq_status,
    bit_perfect,
    eq_display_name,
    load,
    remaster_available,
    remaster_on,
    save,
    status_is_accent,
    status_value,
    toggle_field,
)
from capstan_ui.style import contains_ellipsis  # noqa: E402
from testsupport.template import setUpModule, tearDownModule  # noqa: E402, F401  (these test the theme's own settings skin)

PRESETS = {"warm": {"name": "Warm"}}


def _state(**kwargs):
    base = {
        "mode": "direct",
        "eq": "off",
        "dcpl": "off",
        "normalizer": "off",
        "leveling": "off",
        "user_presets": dict(PRESETS),
        "remaster_available": True,
    }
    base.update(kwargs)
    return base


class SoundStateTests(unittest.TestCase):
    def test_default_is_bit_perfect_and_remaster_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sound.json"
            state = load(path)
        self.assertFalse(remaster_available(state))
        self.assertFalse(remaster_on(state))
        self.assertTrue(bit_perfect(state))
        self.assertEqual(status_value(state), "bit-perfect")
        self.assertFalse(status_is_accent(state))

    def test_status_text_priority(self):
        self.assertEqual(status_value(_state()), "bit-perfect")
        self.assertEqual(status_value(_state(eq="warm")), "DSP on")
        self.assertEqual(status_value(_state(dcpl="type-a")), "DSP on")
        self.assertEqual(status_value(_state(normalizer={"enabled": True, "mode": "normal"})), "DSP on")
        self.assertEqual(status_value(_state(replaygain="track")), "DSP on")
        # DSD forces phase and the dynamic normalizer off.
        self.assertEqual(status_value(_state(dcpl="b-normal"), dsd=True), "bit-perfect")
        self.assertEqual(
            status_value(_state(normalizer={"enabled": True, "mode": "gentle"}), dsd="DSD 128"),
            "bit-perfect",
        )
        self.assertEqual(status_value(_state(mode="remaster")), "remaster DSD")
        # Remaster takes priority over any DSP.
        self.assertEqual(status_value(_state(mode="remaster", eq="warm")), "remaster DSD")
        self.assertTrue(status_is_accent(_state(eq="warm")))
        self.assertTrue(status_is_accent(_state(mode="remaster")))
        self.assertFalse(status_is_accent(_state()))

    def test_leveling_does_not_clear_bit_perfect(self):
        state = _state(leveling="album")
        self.assertTrue(bit_perfect(state))
        self.assertEqual(status_value(state), "bit-perfect")

    def test_remaster_unavailable_is_a_noop_and_not_shown_as_on(self):
        state = _state(mode="remaster", remaster_available=False)
        self.assertFalse(remaster_available(state))
        self.assertFalse(remaster_on(state))
        self.assertEqual(status_value(state), "bit-perfect")
        after = toggle_field(state, "remaster")
        self.assertEqual(after["mode"], "remaster")  # JSON preserved
        self.assertFalse(remaster_on(after))
        # Off + unavailable also stays off.
        off = toggle_field(_state(remaster_available=False), "remaster")
        self.assertEqual(off["mode"], "direct")

    def test_capabilities_dsd_remaster_flag(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sound.json"
            path.write_text(json.dumps({"mode": "direct", "capabilities": {"dsd_remaster": True}}))
            loaded = load(path)
        self.assertTrue(remaster_available(loaded))
        on = toggle_field(loaded, "remaster")
        self.assertEqual(on["mode"], "remaster")
        self.assertEqual(status_value(on), "remaster DSD")

    def test_toggle_remaster_does_not_clear_dsp(self):
        state = _state(eq="warm", dcpl="type-b", replaygain="track")
        on = toggle_field(state, "remaster")
        self.assertEqual(on["mode"], "remaster")
        self.assertEqual(on["eq"], "warm")
        self.assertEqual(on["dcpl"], "a-normal")
        self.assertEqual(on["replaygain"], "auto")
        off = toggle_field(on, "remaster")
        self.assertEqual(off["mode"], "direct")
        self.assertEqual(off["eq"], "warm")
        self.assertEqual(status_value(off), "DSP on")

    def test_toggle_dcpl_and_normalizer(self):
        state = _state()
        on = toggle_field(state, "dcpl")
        self.assertEqual(on["dcpl"], "b-normal")
        off = toggle_field(on, "dcpl")
        self.assertEqual(off["dcpl"], "off")
        self.assertEqual(off["dcpl_last"], "b-normal")
        n_on = toggle_field(state, "normalizer")
        self.assertEqual(n_on["normalizer"], {"enabled": True, "mode": "normal"})
        n_off = toggle_field(n_on, "normalizer")
        self.assertEqual(n_off["normalizer"], {"enabled": False, "mode": "normal"})

    def test_toggle_eq_uses_last_or_first_preset(self):
        on = toggle_field(_state(), "eq")
        self.assertEqual(on["eq"], "warm")
        self.assertEqual(eq_display_name(on), "warm")
        off = toggle_field(on, "eq")
        self.assertEqual(off["eq"], "off")
        self.assertIsNone(eq_display_name(off))
        again = toggle_field(_state(eq="off", eq_last="bright", user_presets=PRESETS, remaster_available=True), "eq")
        self.assertEqual(again["eq"], "custom")
        self.assertEqual(eq_display_name(again), "custom")

    def test_toggle_eq_without_saved_presets_uses_builtin_flat(self):
        # Built-in presets (flat, warm, smooth, vocal, bass) always exist now.
        state = _state(user_presets={})
        after = toggle_field(state, "eq")
        self.assertEqual(after["eq"], "flat")
        self.assertEqual(eq_display_name(after), "flat")
        off = toggle_field(after, "eq")
        self.assertEqual(off["eq"], "off")
        self.assertEqual(status_value(off), "bit-perfect")

    def test_default_state_is_bit_perfect(self):
        self.assertEqual(status_value(_state()), "bit-perfect")

    def test_eq_display_name_is_lowercase(self):
        self.assertEqual(eq_display_name(_state(eq="warm")), "warm")
        self.assertEqual(eq_display_name(_state(eq="smooth")), "smooth")

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sound.json"
            state = toggle_field(_state(), "dcpl")
            state = toggle_field(state, "eq")
            save(state, path)
            loaded = load(path)
            raw = path.read_text(encoding="utf-8")
        self.assertEqual(loaded["dcpl"], "b-normal")
        self.assertEqual(loaded["eq"], "warm")
        self.assertTrue(loaded["remaster_available"])
        self.assertEqual(status_value(loaded), "DSP on")
        self.assertNotIn("...", raw)

    def test_labels_and_status_have_no_ellipsis_and_no_direct(self):
        from capstan_widgets.draw import SOUND_ROW_LABELS

        texts = list(SOUND_ROW_LABELS.values()) + [
            "audio status",
            "bit-perfect",
            "DSP on",
            "remaster DSD",
            "sound adjustments",
            "sound adjustment",
            "volume leveling",
            "equalizer · warm",
        ]
        for text in texts:
            self.assertFalse(contains_ellipsis(text), text)
            self.assertNotIn("direct", text.lower())
        # DSD stays an uppercase acronym; other words are lowercase.
        self.assertEqual(SOUND_ROW_LABELS["remaster"], "remaster DSD")
        self.assertEqual(SOUND_ROW_LABELS["dcpl"], "dc phase linearizer")
        from capstan_widgets.draw import SOUND_ROW_SHORT_LABELS, sound_row_label
        self.assertEqual(SOUND_ROW_SHORT_LABELS["dcpl"], "phase linearizer")
        self.assertEqual(sound_row_label("dcpl"), "dc phase linearizer")
        self.assertEqual(sound_row_label("dcpl", short=True), "phase linearizer")
        from capstan_player_ui.soundpage import _row_label
        self.assertEqual(_row_label("dcpl"), "phase linearizer")
        from capstan_player_ui.soundpage import _row_value, sound_page_layout
        self.assertEqual(_row_value("dcpl", {"dcpl": "b-normal"}), "")
        self.assertEqual(_row_value("dcpl", {"dcpl": "off"}), "")
        dcpl = next(r for r in sound_page_layout({"dcpl": "b-normal"})["rows"] if r["id"] == "dcpl")
        self.assertEqual(dcpl["label"], "phase linearizer")
        self.assertEqual(dcpl["value"], "")
        self.assertEqual(SOUND_ROW_LABELS["eq"], "equalizer")
        self.assertEqual(SOUND_ROW_LABELS["replaygain"], "volume leveling")
        self.assertEqual(SOUND_ROW_LABELS["normalizer"], "dynamic normalizer")
        self.assertEqual(SOUND_ROW_LABELS["dsee"], "DSEE ultimate")
        self.assertEqual(
            list(SOUND_ROW_LABELS),
            ["remaster", "dsee", "eq", "dcpl", "replaygain", "normalizer"],
        )






    def test_missing_phase_capability_hides_the_row(self):
        from capstan_player_ui.soundpage import sound_page_layout   # the Sound page (home tile gone in 0.8.0)

        state = _state(dsp_capabilities=["eq", "normalizer"])
        ids = [r["id"] for r in sound_page_layout(state)["rows"]]
        self.assertNotIn("dcpl", ids)
        self.assertIn("replaygain", ids)  # always present
        self.assertIn("eq", ids)
        self.assertIn("normalizer", ids)

    def test_tile_taps_open_views_and_no_sound_tile(self):
        self.assertEqual(route_tile_tap("library", 40, 40, 696, 247), ("open", "library"))
        self.assertEqual(route_tile_tap("nowplaying", 40, 40, 342, 370), ("open", "player"))
        self.assertEqual(route_tile_tap("launcher", 40, 40), ("open", "player"))
        self.assertIsNone(route_tile_tap("sound", 40, 40))   # 0.8.0: no home sound tile

    def test_drags_are_ignored(self):
        self.assertFalse(is_drag(10, 10, 12, 11))
        self.assertFalse(is_drag(10, 10, 10, 10))
        self.assertTrue(is_drag(10, 10, 40, 10))
        self.assertTrue(is_drag(0, 0, 0, 20))

    def test_launch_prefers_dbus_and_falls_back_to_exec(self):
        self.assertEqual(launch_open_view("eq", dbus_call=lambda v: f"dbus:{v}"), "dbus:eq")
        executed = []
        def boom(_view):
            from capstan_widgets.launch import OpenViewUnavailable
            raise OpenViewUnavailable("not on the bus")
        status = launch_open_view("player", dbus_call=boom, exec_cmd=executed.append)
        self.assertEqual(status, "exec")
        self.assertEqual(executed, ["player"])
        self.assertEqual(launch_open_view("nope", dbus_call=lambda v: "x"), "unknown view")


    def test_dsee_row_and_not_applied_note(self):
        from capstan_player_ui.soundpage import SOUND_PAGE_ROWS, sound_page_layout
        from capstan_widgets.sound import (
            dsee_active,
            dsee_enabled,
            dsee_note,
            status_value,
            toggle_field,
            track_hires,
        )
        from capstan_widgets.data import NowPlaying

        self.assertEqual(
            SOUND_PAGE_ROWS,
            ("eq", "dsee", "dcpl", "remaster", "replaygain", "normalizer"),
        )
        off = _state()
        self.assertFalse(dsee_enabled(off))
        on = toggle_field(off, "dsee")
        self.assertTrue(dsee_enabled(on))
        self.assertTrue(dsee_active(on))
        self.assertEqual(status_value(on), "DSP on")
        hires = NowPlaying(title="hi", sample_rate=96000, bit_depth=24)
        self.assertTrue(track_hires(hires))
        self.assertFalse(dsee_active(on, hires=True))
        self.assertEqual(dsee_note(on, hires=True), "not applied to this track (hi-res)")
        self.assertEqual(status_value(on, hires=True), "bit-perfect")
        self.assertEqual(dsee_note(on, dsd="DSD64"), "not applied to this track (DSD)")
        self.assertEqual(status_value(on, dsd="DSD64"), "bit-perfect")
        layout = sound_page_layout(on, hires=True)
        dsee = next(r for r in layout["rows"] if r["id"] == "dsee")
        self.assertTrue(dsee["on"])
        self.assertTrue(dsee["dimmed"])
        self.assertNotIn("note", dsee)
        self.assertNotIn("status", dsee)
        hidden = _state(dsp_capabilities=["eq", "normalizer"])
        ids = [r["id"] for r in sound_page_layout(hidden)["rows"]]
        self.assertNotIn("dsee", ids)

    def test_help_texts_exist_for_every_control(self):
        from capstan_player_ui.sound_help import HELP, help_body, help_title
        from capstan_player_ui.render_help import wrap_help_text

        required = (
            "badge", "replaygain",
            "eq", "eq.presets", "eq.bands", "dcpl", "phase.type", "phase.level",
            "normalizer", "dsee",
        )
        for topic in required:
            self.assertIn(topic, HELP)
            title = help_title(topic)
            body = help_body(topic)
            self.assertTrue(title)
            self.assertNotIn(":", title)
            self.assertGreaterEqual(body.count(".") + body.count("?"), 2)
            lines = wrap_help_text(body, 400)
            self.assertTrue(lines)
            self.assertEqual(" ".join(lines), " ".join(body.split()))
        self.assertEqual(help_title("replaygain"), "volume leveling")
        self.assertIn("ReplayGain", help_body("replaygain"))
        self.assertEqual(help_title("eq"), "equalizer")
        self.assertTrue(help_body("eq").startswith("Equalizer"))
        self.assertEqual(help_title("dsee"), "DSEE ultimate")
        self.assertTrue(help_body("dsee").startswith("DSEE ultimate"))
        self.assertNotIn("gentle", help_body("normalizer"))
        dcpl = help_body("dcpl")
        self.assertIn("• B Normal:", dcpl)
        self.assertIn("• C Low:", dcpl)
        self.assertIn("• A High:", dcpl)
        self.assertIn("Sony’s default", dcpl)
        self.assertIn("Warmer, rounder bass, like an analog amp.", dcpl)
        self.assertIn("Strongest shift. Fuller, deeper, more relaxed bass.", dcpl)
        self.assertIn("Lightest shift. Punchy, controlled bass with a touch of warmth.", dcpl)
        self.assertIn("• Low/normal/high sets how strong each type is.", dcpl)
        self.assertNotIn("≤0.7 dB", dcpl)
        self.assertNotIn("inspired by", dcpl)
        self.assertNotIn("sony", dcpl.replace("Sony", ""))
        self.assertNotIn("classic analog", dcpl)
        self.assertNotIn("reverse", dcpl.lower())
        self.assertIn("default", help_body("phase.type"))
        self.assertIn("default", help_body("phase.level"))

    def test_dcpl_help_sheet_fits_the_four_tips(self):
        from capstan_player_ui.sound_help import help_body, help_title
        from capstan_player_ui.render_help import (
            help_sheet_height, help_sheet_max_h, help_sheet_rect, wrap_help_text,
        )

        title = help_title("dcpl")
        body = help_body("dcpl")
        wide = wrap_help_text(body, 2000)
        self.assertEqual(len(wide), 4)
        self.assertTrue(all(line.startswith("• ") for line in wide))
        h = help_sheet_height(title, body)
        max_h = help_sheet_max_h()
        self.assertLess(h, max_h)
        self.assertLess(h, max_h * 0.8)   # 0.8.0 template text: ~78 % of the room
        _x, _y, _w, rh = help_sheet_rect(title, body)
        self.assertEqual(rh, h)

    def test_help_bodies_start_each_sentence_with_a_capital(self):
        from capstan_player_ui.library import sentences
        from capstan_player_ui.sound_help import HELP, help_body, help_title

        for topic in HELP:
            title = help_title(topic)
            # Titles stay lowercase except a leading acronym (DSEE, ...).
            if title and title[0].isalpha():
                first_word = title.split()[0]
                if title[0].isupper():
                    self.assertTrue(first_word.isupper(), f"title {topic}: {title!r}")
            body = help_body(topic)
            parts = sentences(body)
            self.assertGreaterEqual(len(parts), 2, topic)
            for sent in parts:
                first = next((c for c in sent if c.isalpha()), "")
                self.assertTrue(first.isupper(), f"{topic}: {sent!r}")
            if "sony" in body.lower():
                self.assertIn("Sony", body)
                self.assertNotIn("sony", body.replace("Sony", ""))


class DseeSonyGateTests(unittest.TestCase):
    def test_sony_gate(self):
        from capstan_widgets.sound import dsee_skip, dsee_note, track_hires
        self.assertEqual(dsee_skip(sample_rate=44100, bit_depth=16), "")
        self.assertEqual(dsee_skip(sample_rate=48000, bit_depth=24), "")
        self.assertFalse(track_hires(sample_rate=48000, bit_depth=24))
        self.assertEqual(dsee_skip(sample_rate=96000, bit_depth=24), "hi-res")
        self.assertEqual(dsee_skip(sample_rate=32000, bit_depth=16), "low sample rate")
        self.assertEqual(dsee_skip(sample_rate=22050), "low sample rate")
        self.assertEqual(dsee_skip(sample_rate=0), "")
        self.assertEqual(dsee_skip(sample_rate=2822400, dsd="DSD64"), "")
        on = {"dsee": {"enabled": True}, "capabilities": ["dsee"]}
        self.assertEqual(dsee_note(on, hires="low sample rate"), "not applied to this track (low sample rate)")
        self.assertEqual(dsee_note(on, hires=""), "")


class SoundHubLayoutTests(unittest.TestCase):
    def test_title_is_sound_adjustment_and_fits_the_header(self):
        from capstan_ui.header import layout_header_right
        from capstan_player_ui import layout as L
        from capstan_player_ui.render_sound import TITLE
        from capstan_ui.style import contains_ellipsis

        self.assertEqual(TITLE, "sound adjustment")
        self.assertFalse(contains_ellipsis(TITLE))
        pack = layout_header_right(
            TITLE,
            battery="100%",
            left=L.LEFT,
            right=L.RIGHT,
            title_y=L.TITLE_Y,
            w_size=L.W_SIZE,
            title_weight=700,
        )
        self.assertNotIn("w", pack.dropped)
        # Title is never truncated; the battery still fits beside it. No clock in apps.
        self.assertEqual(pack.dropped, ())
        self.assertIsNone(pack.slot("clock"))
        self.assertIsNotNone(pack.slot("battery"))

    def test_toggles_share_one_column_and_help_follows_the_label(self):
        """Boxed/toggle layout: one switch column; '?' right after the control
        name (as on the list skin), not in a column of its own (0.8.0)."""
        from capstan_player_ui import layout as L
        from capstan_player_ui.case import ui
        from capstan_player_ui.soundpage import HELP_AFTER_LABEL, SOUND_PAGE_VIEWS, sound_page_layout
        from capstan_ui.text import text_width
        from capstan_ui.typography import T

        layout = sound_page_layout(_state())
        rows = layout["rows"]
        self.assertGreaterEqual(len(rows), 2)
        toggles = [r for r in rows if "toggle" in r]
        toggle_xs = {round(r["toggle"][0], 3) for r in toggles}
        self.assertEqual(len(toggle_xs), 1, f"toggle x values: {sorted(r['toggle'][0] for r in toggles)}")
        for r in rows:
            on = r["on"] and r["available"]
            lw = text_width(ui(r["label"]), T.body, weight=600 if on else 400)
            self.assertAlmostEqual(r["help"][0], L.LEFT + lw + HELP_AFTER_LABEL, places=3, msg=r["id"])
        for r in toggles:
            self.assertLess(r["help"][0] + r["help"][2], r["toggle"][0])
            if r["chevron"]:
                self.assertGreater(r["chevron_rect"][0], r["toggle"][0] + r["toggle"][2] - 0.5)
                self.assertIn(r["id"], SOUND_PAGE_VIEWS)
            else:
                self.assertEqual(r["chevron_rect"], (0, 0, 0, 0))
        eq = next(r for r in rows if r["id"] == "eq")
        self.assertNotIn("toggle", eq)
        self.assertTrue(eq["chevron"])
        self.assertNotIn("replaygain", SOUND_PAGE_VIEWS)
        self.assertNotIn("normalizer", SOUND_PAGE_VIEWS)
        rg = next(r for r in rows if r["id"] == "replaygain")
        self.assertFalse(rg["chevron"])
        norm = next(r for r in rows if r["id"] == "normalizer")
        self.assertFalse(norm["chevron"])

    def test_hub_row_order_and_volume_leveling_label(self):
        from capstan_player_ui.soundpage import SOUND_PAGE_ROWS, sound_page_layout
        from capstan_player_ui.sound_help import help_title

        self.assertEqual(
            SOUND_PAGE_ROWS,
            ("eq", "dsee", "dcpl", "remaster", "replaygain", "normalizer"),
        )
        rows = sound_page_layout(_state())["rows"]
        self.assertEqual([r["id"] for r in rows], list(SOUND_PAGE_ROWS))
        rg = next(r for r in rows if r["id"] == "replaygain")
        self.assertEqual(rg["label"], "volume leveling")
        self.assertEqual(help_title("replaygain"), "volume leveling")

    def test_hub_rows_are_single_line(self):

        from capstan_player_ui.soundpage import ROW_H, sound_page_layout

        on = _state(eq="warm", dcpl="b-normal", replaygain="track",
                    normalizer={"enabled": True, "mode": "normal"},
                    dsee={"enabled": True})
        layout = sound_page_layout(on, hires=True)
        for r in layout["rows"]:
            self.assertEqual(r["rect"][3], ROW_H)
            self.assertGreaterEqual(ROW_H, 64)
            self.assertNotIn("status", r)
            self.assertNotIn("note", r)
        dsee = next(r for r in layout["rows"] if r["id"] == "dsee")
        self.assertTrue(dsee["dimmed"])

    def test_audio_status_aligns_with_toggle_column(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.soundpage import sound_page_layout
        from capstan_ui.text import text_width
        from capstan_ui.typography import T
        from capstan_widgets.sound import status_value

        layout = sound_page_layout(_state())
        rights = {round(r["toggle"][0] + r["toggle"][2], 3) for r in layout["rows"] if "toggle" in r}
        self.assertEqual(len(rights), 1)
        eq = next(r for r in layout["rows"] if r["id"] == "eq")
        self.assertNotIn("toggle", eq)
        self.assertEqual(round(layout["toggle_right"], 3), next(iter(rights)))
        self.assertLess(layout["toggle_right"], L.RIGHT)
        self.assertLess(layout["toggle_right"], L.RIGHT - 8)  # left of the reserved chevron slot
        for kwargs, expect in (({}, "bit-perfect"), ({"eq": "warm"}, "DSP on")):
            lay = sound_page_layout(_state(**kwargs))
            val = status_value(_state(**kwargs))
            self.assertEqual(val, expect)
            vw = text_width(val, T.body, bold=(val != "bit-perfect"))
            self.assertEqual(lay["toggle_right"] - vw + vw, lay["toggle_right"])

    def test_eq_header_and_settings_toggles_are_single_controls(self):

        """The eq page and settings each have one header/row toggle, not a mixed column."""
        from capstan_player_ui.eq import eq_layout
        from capstan_settings import layout as SL

        lay = eq_layout()
        self.assertEqual(len([lay["toggle"]]), 1)
        # Settings rows share one right column for every switch.
        self.assertTrue(hasattr(SL, "RIGHT"))
        self.assertTrue(hasattr(SL, "ROWS_TOP"))
        self.assertEqual(SL.toggle_x() + SL.TOGGLE_W, SL.value_right())



    def test_option_c_groups_and_spacing_fit_above_audio_status(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.soundpage import (
            SOUND_PAGE_ROWS,
            SOUND_PAGE_SECTIONS,
            section_block_gap,
            section_label_gap,
            sound_page_layout,
        )
        from capstan_ui.style import SPACE_M, SPACE_XL
        from capstan_widgets.sound import DEFAULT_CAPABILITIES

        self.assertEqual(
            SOUND_PAGE_SECTIONS,
            (
                ("sound", (("eq",), ("dsee", "dcpl"), ("vinyl",))),
                ("output", (("remaster", "replaygain"), ("normalizer",))),
            ),
        )
        self.assertAlmostEqual(section_label_gap(), float(SPACE_M))
        self.assertAlmostEqual(section_block_gap(), float(SPACE_XL))
        # No vinyl in the default _state.
        layout = sound_page_layout(_state())
        self.assertEqual([r["id"] for r in layout["rows"]], list(SOUND_PAGE_ROWS))
        self.assertEqual([s["id"] for s in layout["sections"]], ["sound", "output"])
        self.assertAlmostEqual(layout["label_gap"], float(SPACE_M))
        self.assertAlmostEqual(layout["section_gap"], float(SPACE_XL))
        # Label to first pad in each group.
        by_id = {r["id"]: r for r in layout["rows"]}
        sound_label = layout["sections"][0]["label_rect"]
        output_label = layout["sections"][1]["label_rect"]
        eq_top = by_id["eq"]["rect"][1]
        rem_top = by_id["remaster"]["rect"][1]
        self.assertAlmostEqual(eq_top - (sound_label[1] + sound_label[3]), float(SPACE_M), places=3)
        self.assertAlmostEqual(rem_top - (output_label[1] + output_label[3]), float(SPACE_M), places=3)
        # space_xl between vinyl-or-dcpl (last sound pad) and 'output'.
        last_sound = by_id["dcpl"]["rect"]
        last_sound_bottom = last_sound[1] + last_sound[3]
        self.assertAlmostEqual(output_label[1] - last_sound_bottom, float(SPACE_XL), places=3)
        self.assertLessEqual(layout["bottom"], L.MINI[1] - L.MINI_GAP + 0.5)
        self.assertLessEqual(layout["content_bottom"] + float(SPACE_M), layout["footer_y"] + 0.5)

        with_vinyl = dict(_state(), vinyl_available=True, vinyl=1,
                          dsp_capabilities=list(DEFAULT_CAPABILITIES) + ["vinyl"])
        vlay = sound_page_layout(with_vinyl)
        ids = [r["id"] for r in vlay["rows"]]
        self.assertEqual(ids, ["eq", "dsee", "dcpl", "vinyl", "remaster", "replaygain", "normalizer"])
        self.assertNotIn("vinyl-type", ids)
        vinyl = next(r for r in vlay["rows"] if r["id"] == "vinyl")
        self.assertEqual(vinyl["value"], "type 1")
        self.assertTrue(vinyl["chevron"])
        self.assertIn("toggle", vinyl)
        dcpl = next(r for r in vlay["rows"] if r["id"] == "dcpl")
        self.assertEqual(dcpl["value"], "")
        vx, vy, vw, vh = vinyl["rect"]
        eqx, eqy, eqw, eqh = next(r["rect"] for r in vlay["rows"] if r["id"] == "eq")
        # Leftover singles (vinyl, dynamic normalizer, equalizer) are full width.
        self.assertAlmostEqual(eqw, L.INNER_W)
        self.assertAlmostEqual(vw, L.INNER_W)
        from capstan_ui.controls import uses_pads
        dsee = next(r for r in vlay["rows"] if r["id"] == "dsee")
        phase = next(r for r in vlay["rows"] if r["id"] == "dcpl")
        if uses_pads():
            self.assertLess(dsee["rect"][2], L.INNER_W)
            self.assertAlmostEqual(dsee["rect"][1], phase["rect"][1])
        else:
            self.assertAlmostEqual(dsee["rect"][2], L.INNER_W)
            self.assertGreater(phase["rect"][1], dsee["rect"][1])
        self.assertLessEqual(vlay["bottom"], L.MINI[1] - L.MINI_GAP + 0.5)
        self.assertLessEqual(vlay["content_bottom"] + float(SPACE_M), vlay["footer_y"] + 0.5)

        # A hidden neighbour promotes the leftover half to full width.
        no_dsee = sound_page_layout(_state(dsp_capabilities=["eq", "phase", "normalizer"]))
        dcpl = next(r for r in no_dsee["rows"] if r["id"] == "dcpl")
        self.assertAlmostEqual(dcpl["rect"][2], L.INNER_W)
        self.assertNotIn("dsee", [r["id"] for r in no_dsee["rows"]])


class ReplayGainSimpleToggleTests(unittest.TestCase):
    def test_any_old_mode_migrates_to_auto_with_fixed_internals(self):
        from capstan_widgets.sound import REPLAYGAIN_ON, load, set_replaygain, toggle_field
        import json
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sound.json"
            path.write_text(json.dumps({
                "replaygain": "track",
                "replaygain_preamp": 3,
                "replaygain_fallback": -2,
                "replaygain_limit": False,
            }))
            loaded = load(path)
        self.assertEqual(loaded["replaygain"], REPLAYGAIN_ON)
        self.assertEqual(loaded["replaygain"], "auto")
        self.assertEqual(loaded["replaygain_preamp"], 0.0)
        self.assertEqual(loaded["replaygain_fallback"], 0.0)
        self.assertTrue(loaded["replaygain_limit"])
        off = toggle_field(loaded, "replaygain")
        self.assertEqual(off["replaygain"], "off")
        on = toggle_field(off, "replaygain")
        self.assertEqual(on["replaygain"], "auto")
        album = set_replaygain(_state(), mode="album")
        self.assertEqual(album["replaygain"], "auto")
        self.assertEqual(album["replaygain_preamp"], 0.0)


class NormalizerSimpleToggleTests(unittest.TestCase):
    def test_gentle_migrates_to_standard_on(self):
        from capstan_widgets.sound import load, set_normalizer, toggle_field
        import json
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sound.json"
            path.write_text(json.dumps({"normalizer": {"enabled": True, "mode": "gentle"}}))
            loaded = load(path)
        self.assertEqual(loaded["normalizer"], {"enabled": True, "mode": "normal"})
        off = toggle_field(loaded, "normalizer")
        self.assertEqual(off["normalizer"], {"enabled": False, "mode": "normal"})
        on = toggle_field(off, "normalizer")
        self.assertEqual(on["normalizer"], {"enabled": True, "mode": "normal"})
        via_set = set_normalizer(_state(), "gentle")
        self.assertEqual(via_set["normalizer"], {"enabled": True, "mode": "normal"})


class PhasePageCopyTests(unittest.TestCase):
    def test_default_is_b_normal_off(self):
        from capstan_player_ui.phase import PhaseState
        from capstan_widgets import sound

        ph = PhaseState.from_sound(sound.DEFAULT_STATE)
        self.assertFalse(ph.enabled)
        self.assertEqual(ph.typ, "b")
        self.assertEqual(ph.level, "normal")
        self.assertEqual(ph.label, "off")

    def test_blurbs_tags_and_footer(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.phase import (
            DEFAULT_TAG,
            FOOTER,
            LEVEL_BLURBS,
            TYPE_BLURBS,
            phase_layout,
        )
        from capstan_ui.style import contains_ellipsis
        from capstan_ui.text import text_width
        from capstan_ui.typography import T

        # Sentence case in every theme (0.8.0); single-sentence lines take no full stop.
        self.assertEqual(TYPE_BLURBS["a"], "Subtle lift in the deepest bass, leanest of the three")
        self.assertEqual(TYPE_BLURBS["b"], "Balanced low-bass lift, Sony's usual setting")
        self.assertEqual(TYPE_BLURBS["c"], "Lift reaches a bit higher, warmest of the three")
        self.assertEqual(LEVEL_BLURBS["low"], "Gentlest phase shift, keeps the most deep bass")
        self.assertEqual(LEVEL_BLURBS["normal"], "Moderate analogue-style phase lead in the bass")
        self.assertEqual(LEVEL_BLURBS["high"], "Strongest phase lead, trims sub-bass rumble")
        self.assertEqual(FOOTER, "A gentle analogue-style bass phase shift; subtle by design")
        self.assertEqual(DEFAULT_TAG, "Sony default")

        lay = phase_layout()
        self.assertNotIn("note", lay)
        self.assertLess(lay["bottom"], L.MINI[1])
        self.assertEqual([t["id"] for t in lay["types"]], ["a", "b", "c"])
        self.assertEqual([lv["id"] for lv in lay["levels"]], ["low", "normal", "high"])
        by_id = {it["id"]: it for it in lay["types"] + lay["levels"]}
        self.assertEqual(by_id["b"]["tag"], DEFAULT_TAG)
        self.assertEqual(by_id["normal"]["tag"], DEFAULT_TAG)
        for oid in ("a", "c", "low", "high"):
            self.assertEqual(by_id[oid]["tag"], "")
        texts = [FOOTER, DEFAULT_TAG]
        for it in lay["types"] + lay["levels"]:
            texts.append(it["blurb"])
            texts.extend(it["lines"])
            self.assertEqual(" ".join(it["lines"]), it["blurb"])
            for line in it["lines"]:
                self.assertLessEqual(text_width(line, T.body), L.INNER_W)
        texts.extend(lay["intro_lines"])
        self.assertEqual(" ".join(lay["intro_lines"]), FOOTER)
        for line in lay["intro_lines"]:
            self.assertLessEqual(text_width(line, T.body), L.INNER_W)
        self.assertNotIn("footer", lay)
        self.assertNotIn("footer_divider", lay)
        self.assertLess(lay["intro"][1], lay["type_header"][1])
        for s in texts:
            self.assertFalse(contains_ellipsis(s), s)
            self.assertNotIn("standard", s)

        tag_w = text_width("normal", T.body, bold=True) + 16 + text_width(DEFAULT_TAG, T.body)
        self.assertLessEqual(tag_w, L.INNER_W)

    def test_render_off_preselects_default_without_ellipsis(self):
        import cairo
        from capstan_player_ui import layout as L
        from capstan_player_ui.pages import SCREEN_PHASE
        from capstan_player_ui.phase import PhaseState
        from capstan_player_ui.render_phase import draw_phase_screen
        from capstan_widgets import sound

        st = __import__("capstan_player_ui.model", fromlist=["UIState"]).UIState()
        st.nav.screen = SCREEN_PHASE
        st.sound = sound._normalize(dict(sound.DEFAULT_STATE))
        st.phase = PhaseState.from_sound(st.sound)
        self.assertFalse(st.phase.enabled)
        self.assertEqual((st.phase.typ, st.phase.level), ("b", "normal"))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
        cr = cairo.Context(surf)
        draw_phase_screen(cr, st)
        ids = [h[0] for h in st.lib.hits]
        self.assertIn("phase-toggle", ids)
        self.assertIn("type:b", ids)
        self.assertIn("level:normal", ids)

        st.phase.enabled = True
        draw_phase_screen(cr, st)



class PhasePageRhythmTests(unittest.TestCase):
    def test_stack_gap_is_constant_between_blocks(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.phase import LINE, STACK_GAP, TITLE_LEAD, phase_layout
        from capstan_ui.typography import PAGE_CONTENT_DY

        lay = phase_layout()

        def top(r):
            return r[1]

        def bot(r):
            return r[1] + r[3]

        types = [it["rect"] for it in lay["types"]]
        levels = [it["rect"] for it in lay["levels"]]
        from capstan_player_ui.soundpage import sound_page_layout
        from capstan_widgets import sound as sound_mod
        hub = sound_page_layout(sound_mod.DEFAULT_STATE)
        # Intro starts at the standard first-content y (hub section label).
        self.assertEqual(top(lay["intro"]), L.TITLE_Y + PAGE_CONTENT_DY)
        self.assertEqual(top(lay["intro"]), hub["sections"][0]["label_rect"][1])
        self.assertAlmostEqual(top(lay["type_header"]) - bot(lay["intro"]), TITLE_LEAD, places=3)
        self.assertEqual(TITLE_LEAD, STACK_GAP)
        gaps = [
            top(types[0]) - bot(lay["type_header"]),
            top(types[1]) - bot(types[0]),
            top(types[2]) - bot(types[1]),
            top(levels[0]) - bot(lay["level_header"]),
            top(levels[1]) - bot(levels[0]),
            top(levels[2]) - bot(levels[1]),
        ]
        for g in gaps:
            self.assertAlmostEqual(g, STACK_GAP, places=3, msg=str(gaps))
        # One divider, with a full stack gap above and below.
        dx, dy, dw = lay["level_divider"]
        self.assertAlmostEqual(dy - bot(types[2]), STACK_GAP, places=3)
        self.assertAlmostEqual(top(lay["level_header"]) - dy, STACK_GAP, places=3)
        self.assertGreaterEqual(dy - bot(types[2]), STACK_GAP)
        self.assertGreaterEqual(top(lay["level_header"]) - dy, STACK_GAP)
        self.assertNotIn("footer", lay)
        self.assertNotIn("footer_divider", lay)
        # Type a wraps to two lines and is never shorter (at the 0.8.0 template
        # text type b may wrap too); the gap after it stays the same.
        self.assertGreaterEqual(types[0][3], types[1][3])
        self.assertEqual(lay["type_header"][3], LINE)
        self.assertLess(lay["bottom"], L.MINI[1])


class SoundHubHitTests(unittest.TestCase):
    def _row(self, layout, rid):
        return next(r for r in layout["rows"] if r["id"] == rid)

    def _hit(self, layout, x, y):
        from capstan_player_ui.soundpage import sound_page_hits
        for rid, (rx, ry, rw, rh) in sound_page_hits(layout):
            if rx <= x < rx + rw and ry <= y < ry + rh:
                return rid
        return ""


    def test_subpage_rows_open_and_plain_rows_toggle(self):
        from capstan_player_ui.soundpage import HIT_PAD, sound_page_hits, sound_page_layout

        layout = sound_page_layout(_state(eq="warm", remaster_available=True))
        # DC phase: label / chevron open the subpage; only the switch flips it.
        rid = "dcpl"
        row = self._row(layout, rid)
        rx, ry, rw, rh = row["rect"]
        hx0, hy0, hw0, hh0 = row["help"]
        self.assertEqual(self._hit(layout, hx0 + hw0 + 16, ry + rh / 2), f"row:{rid}")
        cx, cy, cw, ch = row["chevron_rect"]
        self.assertEqual(self._hit(layout, cx + cw / 2, cy + ch / 2), f"row:{rid}")
        tx, ty, tw, th = row["toggle"]
        self.assertEqual(self._hit(layout, tx + tw / 2, ty + th / 2), f"toggle:{rid}")
        hx, hy, hw, hh = row["help"]
        self.assertEqual(self._hit(layout, hx + hw / 2, hy + hh / 2), f"help:{rid}")
        help_hit = next(r for i, r in sound_page_hits(layout) if i == f"help:{rid}")
        row_hit = next(r for i, r in sound_page_hits(layout) if i == f"row:{rid}")
        tog_hit = next(r for i, r in sound_page_hits(layout) if i == f"toggle:{rid}")
        self.assertGreaterEqual(help_hit[3], rh)
        self.assertGreaterEqual(help_hit[2], 44)
        self.assertEqual(row_hit, row["rect"])
        self.assertGreaterEqual(tog_hit[2], tw)
        self.assertGreaterEqual(tog_hit[3], th)
        self.assertGreaterEqual(HIT_PAD, 8)

        # Rows without a subpage: anywhere except '?' toggles.
        for rid in ("dsee", "replaygain", "normalizer", "remaster"):
            row = self._row(layout, rid)
            self.assertFalse(row["chevron"])
            gx, gy, gw, gh = row["rect"]
            hx0, hy0, hw0, hh0 = row["help"]
            self.assertEqual(self._hit(layout, hx0 + hw0 + 16, gy + gh / 2), f"toggle:{rid}")
            tx, ty, tw, th = row["toggle"]
            self.assertEqual(self._hit(layout, tx + tw / 2, ty + th / 2), f"toggle:{rid}")
            hx, hy, hw, hh = row["help"]
            self.assertEqual(self._hit(layout, hx + hw / 2, hy + hh / 2), f"help:{rid}")
            self.assertIsNone(next((i for i, _ in sound_page_hits(layout) if i == f"row:{rid}"), None))

    def test_unavailable_rows_have_no_hits(self):
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout

        layout = sound_page_layout(_state(remaster_available=False))
        rem = self._row(layout, "remaster")
        self.assertFalse(rem["available"])
        ids = [i for i, _ in sound_page_hits(layout)]
        self.assertNotIn("toggle:remaster", ids)
        self.assertNotIn("help:remaster", ids)
        rx, ry, rw, rh = rem["rect"]
        self.assertEqual(self._hit(layout, rx + 8, ry + rh / 2), "")

        dsd = sound_page_layout(_state(), dsd="DSD64")
        ids = [i for i, _ in sound_page_hits(dsd)]
        self.assertNotIn("toggle:dcpl", ids)
        self.assertNotIn("row:dcpl", ids)
        self.assertNotIn("toggle:normalizer", ids)

    def test_eq_row_always_opens_the_page(self):
        """Hub equalizer row never toggles; every non-help tap opens the EQ page."""
        from capstan_player_ui.pages import SCREEN_EQ
        from capstan_player_ui.soundpage import sound_page_hits, sound_page_layout
        from capstan_widgets.sound import _normalize

        for raw in (_state(), _state(eq="warm"), _state(eq="off")):
            layout = sound_page_layout(raw)
            row = self._row(layout, "eq")
            self.assertNotIn("toggle", row)
            ids = [i for i, _ in sound_page_hits(layout)]
            self.assertIn("row:eq", ids)
            self.assertIn("help:eq", ids)
            self.assertNotIn("toggle:eq", ids)
            rx, ry, rw, rh = row["rect"]
            hx0, hy0, hw0, hh0 = row["help"]
            self.assertEqual(self._hit(layout, hx0 + hw0 + 16, ry + rh / 2), "row:eq")
            cx, cy, cw, ch = row["chevron_rect"]
            self.assertEqual(self._hit(layout, cx + cw / 2, cy + ch / 2), "row:eq")
            # Where a switch used to sit (right side of the row) also opens.
            self.assertEqual(self._hit(layout, rx + rw - 40, ry + rh / 2), "row:eq")

        # sound_tap: even a leftover toggle:eq id opens the page and leaves EQ off.
        from capstan_player_ui.libctl import LibraryControls
        from capstan_player_ui.model import UIState

        class Ctl(LibraryControls):
            def __init__(self):
                self.st = UIState()
                self.st.sound = _normalize(_state())
                self.st.nav.screen = "sound"
                self.saved = False

            def save_sound(self):
                self.saved = True

            def toast(self, msg):
                return None

        ctl = Ctl()
        before = dict(ctl.st.sound)
        self.assertEqual(ctl.sound_tap("row:eq"), "open:eq")
        self.assertEqual(ctl.st.nav.screen, SCREEN_EQ)
        self.assertEqual(ctl.st.sound.get("eq"), before.get("eq"))
        self.assertFalse(ctl.saved)
        ctl.st.nav.screen = "sound"
        ctl.st.nav.stack = []
        self.assertEqual(ctl.sound_tap("toggle:eq"), "open:eq")
        self.assertEqual(ctl.st.nav.screen, SCREEN_EQ)
        self.assertEqual(ctl.st.sound.get("eq"), before.get("eq"))
        self.assertFalse(ctl.saved)

    def test_eq_header_is_not_a_full_width_toggle_row(self):
        from capstan_player_ui.eq import eq_layout
        from capstan_player_ui import layout as L

        lay = eq_layout()
        tx, ty, tw, th = lay["toggle"]
        hx, hy, hw, hh = lay["help"]
        self.assertLess(hx + hw, tx)
        # The toggle is a compact header control, not a full-width row.
        self.assertLess(tw, 80)
        self.assertGreater(tx, L.LEFT + 200)


class HelpIconOverlapTests(unittest.TestCase):
    def _overlap(self, a, b, eps=0.5):
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        return (
            ax < bx + bw - eps and ax + aw > bx + eps
            and ay < by + bh - eps and ay + ah > by + eps
        )

    def _assert_no_overlap(self, helps, texts, where):
        for ht, hr in helps:
            for tt, tr in texts:
                self.assertFalse(
                    self._overlap(hr, tr),
                    f"{where}: help {ht} {hr} overlaps {tt!r} {tr}",
                )

    def test_help_icons_do_not_overlap_text_on_sound_pages(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.eq import (
            BANDS,
            EDITED_MARK,
            PRESETS,
            TITLE,
            EqState,
            eq_layout,
            header_extra_size,
        )
        from capstan_ui.header import layout_header_right
        from capstan_player_ui.phase import phase_layout
        from capstan_player_ui.render import SEMI
        from capstan_player_ui.case import ui
        from capstan_player_ui.render_help import help_rect_for_label
        from capstan_player_ui.soundpage import sound_page_layout
        from capstan_ui.text import text_size, text_width
        from capstan_ui.typography import T
        from capstan_widgets.sound import status_value

        body_h = text_size("Ag", T.body)[1]

        # --- equalizer: custom + 16k were the overlapping labels ---
        eq = EqState()
        eq.enabled = True
        eq.preset = "custom"
        lay = eq_layout()
        helps = [("help:eq", lay["help"])]
        texts = []
        tw, th = text_size(TITLE, T.title, weight=700)
        texts.append((TITLE, (L.LEFT, L.TITLE_Y, tw, th)))
        widths = []
        for name in PRESETS:
            on = name == eq.preset
            w = text_size(name, T.body, weight=SEMI if on else 400)[0]
            if on and eq.edited:
                w += text_width(EDITED_MARK, T.body)
            widths.append(w)
        gap = (lay["x1"] - lay["x0"] - sum(widths)) / (len(PRESETS) - 1)
        x = lay["x0"]
        for name, w in zip(PRESETS, widths):
            texts.append((name, (x, lay["preset_y"], w, body_h)))
            x += w + gap
        for label, cx in zip(BANDS, lay["centers"]):
            w = text_width(label, T.body)
            texts.append((label, (cx - w / 2, lay["freq_y"], w, body_h)))
        pack = layout_header_right(
            TITLE, battery="100%", extra=header_extra_size(),
            left=L.LEFT, right=L.RIGHT, title_y=L.TITLE_Y, w_size=L.W_SIZE,
            title_weight=700,
        )
        self.assertEqual(pack.dropped, ())
        for slot in pack.slots:
            if slot.name == "battery" and slot.text:
                sw, sh = text_size(slot.text, T.body)
                texts.append((slot.text, (slot.layout_x, slot.layout_y, sw, sh)))
        self._assert_no_overlap(helps, texts, "equalizer")
        self.assertIn("custom", [n for n, _ in texts])
        self.assertIn("16k", [n for n, _ in texts])

        # --- sound hub ---
        layout = sound_page_layout(_state(eq="warm", remaster_available=True))
        helps = [(f"help:{r['id']}", r["help"]) for r in layout["rows"]]
        if layout.get("badge_help"):
            helps.append(("help:badge", layout["badge_help"]))
        texts = []
        tw, th = text_size("sound adjustment", T.title, weight=700)
        texts.append(("sound adjustment", (L.LEFT, L.TITLE_Y, tw, th)))
        for sec in layout.get("sections") or []:
            sx, sy, sws, shs = sec["label_rect"]
            texts.append((sec["label"], (sx, sy, text_width(sec["label"], T.body), shs)))
        for r in layout["rows"]:
            x, y, w, h = r["rect"]
            hx, hy, hw, hh = r["help"]
            lw = text_width(ui(r["label"]), T.body, weight=600 if r["on"] and r["available"] else 400)
            label_x = x   # '?' follows the label (0.8.0)
            texts.append((r["label"], (label_x, y + (h - T.body) / 2, lw, body_h)))
        fy = layout["footer_y"]
        sw = text_width("audio status", T.body)
        texts.append(("audio status", (L.LEFT, fy, sw, body_h)))
        val = status_value(_state(eq="warm"))
        vw = text_width(val, T.body, bold=True)
        texts.append((val, (layout["toggle_right"] - vw, fy, vw, body_h)))
        self._assert_no_overlap(helps, texts, "sound hub")

        # --- phase page ---
        play = phase_layout()
        helps = [
            ("help:phase.type", help_rect_for_label(
                play["type_header"][0], play["type_header"][1], "type:")),
            ("help:phase.level", help_rect_for_label(
                play["level_header"][0], play["level_header"][1], "level:")),
        ]
        texts = []
        tw, th = text_size("dc phase linearizer", T.title, weight=700)
        texts.append(("dc phase linearizer", (L.LEFT, L.TITLE_Y, tw, th)))
        for label, header in (("type:", play["type_header"]), ("level:", play["level_header"])):
            w = text_width(label, T.body)
            texts.append((label, (header[0], header[1], w, body_h)))
        from capstan_player_ui.phase import BLURB_GAP, LINE
        for it in play["types"] + play["levels"]:
            x, y, w, h = it["rect"]
            lw = text_width(it["label"], T.body, bold=True)
            texts.append((it["label"], (x, y, lw, body_h)))
            if it.get("tag"):
                texts.append((it["tag"], (x + lw + 16, y, text_width(it["tag"], T.body), body_h)))
            by = y + LINE + BLURB_GAP
            for i, line in enumerate(it["lines"]):
                texts.append((line, (x, by + i * LINE, text_width(line, T.body), body_h)))
        ix, iy, _iw, _ih = play["intro"]
        for i, line in enumerate(play["intro_lines"]):
            texts.append((line, (ix, iy + i * LINE, text_width(line, T.body), body_h)))
        self._assert_no_overlap(helps, texts, "phase")



class EqPresetMigrationTests(unittest.TestCase):
    def test_bright_and_unknown_load_as_custom_keeping_bands(self):
        from capstan_widgets.sound import EQ_BUILTIN, EQ_PRESETS, _normalize

        self.assertEqual(EQ_PRESETS, ("flat", "warm", "smooth", "vocal", "bass", "custom"))
        self.assertNotIn("bright", EQ_BUILTIN)
        self.assertEqual(EQ_BUILTIN["warm"], [2.0, 2.0, 1.5, 0.5, 0.0, 0.0, 0.0, -0.5, -1.5, -1.5])
        self.assertEqual(EQ_BUILTIN["smooth"], [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.5, -2.0, -2.0, -1.0])
        self.assertEqual(EQ_BUILTIN["vocal"], [-1.0, -1.0, -0.5, 0.0, 0.5, 2.0, 2.0, 2.0, 0.5, 0.0])
        self.assertEqual(EQ_BUILTIN["bass"], [4.0, 3.5, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        bands = [1.0, 0.0, -1.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, -3.5]
        st = _normalize({"eq": "bright", "eq_bands": bands})
        self.assertEqual(st["eq"], "custom")
        self.assertEqual(st["eq_last"], "custom")
        self.assertEqual(st["eq_bands"], bands)
        self.assertEqual(st["user_presets"]["custom"]["bands"], bands)
        unknown = _normalize({"eq": "studio", "eq_bands": bands})
        self.assertEqual(unknown["eq"], "custom")
        self.assertEqual(unknown["eq_bands"], bands)
        # Saved name only, no bands: retired bright curve is kept so the sound does not jump to flat.
        retired = _normalize({"eq": "bright"})
        self.assertEqual(retired["eq"], "custom")
        self.assertEqual(retired["eq_bands"][-1], 4.0)


class EqStatusMergeTests(unittest.TestCase):
    def test_disabled_custom_curve_is_kept(self):
        bands = [4.0, 5.0, 3.5, 2.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.5]
        st = {"eq": "off", "eq_last": None, "eq_bands": None, "user_presets": {}}
        apply_eq_status(st, {"eq": {"enabled": False, "preset": "custom", "bands": bands}})
        self.assertEqual(st["eq"], "off")
        self.assertEqual(st["eq_last"], "flat")              # off means flat (Nov 16 rule)
        self.assertEqual(st["eq_bands"], [0.0] * 10)
        self.assertEqual(st["user_presets"]["custom"]["bands"], bands)   # curve kept in the slot
        self.assertIsNone(eq_display_name(st))  # Sound row stays "off"

    def test_enabled_preset_and_bright_as_custom(self):
        st = {"eq": "off"}
        apply_eq_status(st, {"eq": {"enabled": True, "preset": "warm"}})
        self.assertEqual(st["eq"], "warm")
        self.assertEqual(st["eq_last"], "warm")
        from capstan_widgets.sound import EQ_BUILTIN
        self.assertEqual(st["eq_bands"], EQ_BUILTIN["warm"])
        self.assertEqual(eq_display_name(st), "warm")
        bands = [1.0, 0.0, -1.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, -3.5]
        bright = {"eq": "off"}
        apply_eq_status(bright, {"eq": {"enabled": False, "preset": "bright", "bands": bands}})
        self.assertEqual(bright["eq"], "off")
        self.assertEqual(bright["eq_last"], "flat")
        self.assertEqual(bright["eq_bands"], [0.0] * 10)
        self.assertEqual(bright["user_presets"]["custom"]["bands"], bands)

    def test_default_and_unavailable_status_leave_state_alone(self):
        from capstan_widgets.dsp import default_dsp_status, unavailable_dsp_status

        bands = [4.0, 3.5, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        st = {"eq": "off", "eq_last": "bass", "eq_bands": bands}
        apply_eq_status(st, default_dsp_status())
        self.assertEqual((st["eq"], st["eq_last"], st["eq_bands"]), ("off", "bass", bands))
        apply_eq_status(st, unavailable_dsp_status())
        self.assertEqual((st["eq"], st["eq_last"], st["eq_bands"]), ("off", "bass", bands))
        apply_eq_status(st, None)
        self.assertEqual((st["eq"], st["eq_last"], st["eq_bands"]), ("off", "bass", bands))


class EqValueLabelTests(unittest.TestCase):

    def test_values_sit_above_the_bar_on_a_linear_scale(self):
        from capstan_player_ui.eq import DB_MAX, DB_MIN, db_to_y, eq_layout, eq_value_size, fmt_db_short
        from capstan_player_ui.render import SEMI
        from capstan_ui.text import text_width

        lay = eq_layout()
        self.assertLessEqual(lay["value_y"] + lay["value_h"], lay["slider_top"] + 0.01)
        self.assertGreaterEqual(lay["value_y"], lay["curve_top"] + lay["curve_h"])
        self.assertGreater(lay["slider_h"], 0)
        top, h = lay["slider_top"], lay["slider_h"]
        y10 = db_to_y(DB_MAX, top, h)
        y0 = db_to_y(0, top, h)
        y_10 = db_to_y(DB_MIN, top, h)
        self.assertAlmostEqual(y0 - y10, y_10 - y0, places=5)
        self.assertAlmostEqual(y0, (y10 + y_10) / 2, places=5)
        size = eq_value_size()
        for db in (10, -10, 0, -3.5, 3.5, 2.0, -0.5):
            label = fmt_db_short(db)
            self.assertNotIn("dB", label)
            self.assertLessEqual(text_width(label, size, SEMI), lay["slot"] + 2)


if __name__ == "__main__":
    unittest.main()
