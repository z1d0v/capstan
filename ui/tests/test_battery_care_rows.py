"""Settings "Battery Care is on" row follows the Battery Care setting; quick settings has none.

Same rule as the status bar glyph (batterycare.on): system.json battery_care alone,
with the read-only care_mode fallback when the field is missing. Charging, discharging
or full makes no difference. Nothing here writes sysfs or calls capstan-sys."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from capstan_shell import shade, sysctl
from capstan_ui import batterycare

DISCHARGING = {"battery_pct": 71, "plugged": False, "charging": False, "battery_status": "Discharging"}
CHARGING = {"battery_pct": 71, "plugged": True, "charging": True, "battery_status": "Charging"}
FULL = {"battery_pct": 93, "plugged": True, "charging": False, "battery_status": "Full"}


def _labels(rows):
    return [r.label for r in rows]


class _NoWrites(unittest.TestCase):
    def setUp(self):
        def boom(name):
            def f(*a, **k):
                raise AssertionError(f"{name} must not be called")
            return f
        self._ps = [mock.patch.object(sysctl, n, boom(n)) for n in
                    ("sys_request", "set_battery_care", "set_brightness", "set_timeout", "power", "_run")]
        self._ps.append(mock.patch("subprocess.run", boom("subprocess.run")))
        for p in self._ps:
            p.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.care = Path(self.tmp.name, "care_mode")
        self.env = mock.patch.dict(os.environ, {"CAPSTAN_BATTERY_CARE_MODE": str(self.care),
                                                "CAPSTAN_BATTERY_CHARGER_STATUS": str(Path(self.tmp.name, "st"))})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        for p in self._ps:
            p.stop()
        self.tmp.cleanup()


class QuickSettingsNoCareRow(_NoWrites):
    """Quick settings no longer flags Battery Care: no row, no extra height, any theme."""

    def test_no_row_in_any_charge_state(self):
        for st in (DISCHARGING, CHARGING, FULL):
            on = shade.shade_from(system=sysctl.parse_system({**st, "battery_care": True}))
            off = shade.shade_from(system=sysctl.parse_system({**st, "battery_care": False}))
            self.assertFalse(hasattr(on, "care"), st)
            self.assertEqual(shade.shade_panel_height(on), shade.shade_panel_height(off), st)
            self.assertEqual(shade._shade_geometry(on), shade._shade_geometry(off), st)

    def test_geometry_has_no_care_slot(self):
        for model in (shade.shade_from(system={**DISCHARGING, "battery_care": True}),
                      shade.shade_from(system={**DISCHARGING, "care_on": True})):
            g = shade._shade_geometry(model)
            self.assertNotIn("care", g)
            self.assertNotIn("care_div", g)
            from capstan_ui.style import SPACE_M
            self.assertEqual(g["output_band"], float(SPACE_M))   # output is the first block

    def test_care_mode_fallback_does_not_add_a_row(self):
        self.care.write_text("1\n")
        on = shade.shade_from(system=sysctl.parse_system(DISCHARGING, sysfs=True))
        self.care.write_text("0\n")
        off = shade.shade_from(system=sysctl.parse_system(DISCHARGING, sysfs=True))
        self.assertEqual(shade.shade_panel_height(on), shade.shade_panel_height(off))
        self.assertEqual(self.care.read_text(), "0\n")

    def test_draws_without_care_text_or_glyph(self):
        import cairo
        from capstan_shell import statusbar
        m = shade.shade_from(system=sysctl.parse_system({**DISCHARGING, "battery_care": True}))
        bar = statusbar.BarState(battery=71, care=True)
        with mock.patch.object(batterycare, "paint_glyph", wraps=batterycare.paint_glyph) as glyph, \
                mock.patch.object(shade, "_show", wraps=shade._show) as show:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            shade.draw_shade(cairo.Context(surf), bar, m)
        self.assertNotIn(batterycare.TEXT, [c.args[3] for c in show.call_args_list if len(c.args) > 3])
        # the only care glyph left is the status bar's, at the bar's own size and height
        bar_only = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        with mock.patch.object(batterycare, "paint_glyph", wraps=batterycare.paint_glyph) as g2:
            statusbar.draw_status_bar(cairo.Context(bar_only), bar, y=0.0)
        self.assertEqual(glyph.call_count, g2.call_count)

    def test_status_bar_glyph_unchanged(self):
        from capstan_shell import statusbar
        on = statusbar.BarState(battery=71, care=True)
        self.assertTrue(on.care)


class SettingsRow(_NoWrites):
    def test_follows_setting_in_every_charge_state(self):
        from capstan_settings import model
        for st in (DISCHARGING, CHARGING):
            self.assertIn(batterycare.TEXT, _labels(model.battery_rows({**st, "battery_care": True})), st)
        for st in (DISCHARGING, CHARGING, FULL):
            self.assertNotIn(batterycare.TEXT, _labels(model.battery_rows({**st, "battery_care": False})), st)


class HeldAtCareLimit(_NoWrites):
    """Care on + Full + plugged: the state reads "charged (Battery Care)", not "full", with no note."""

    def _rows(self, **kw):
        from capstan_settings import model
        return {r.id: r for r in model.battery_rows({**FULL, "battery_care": True, **kw})}

    def test_state_without_note(self):
        from capstan_settings import model
        rows = self._rows()
        self.assertEqual(rows["state"].value, model.CARE_HELD_STATE)
        self.assertEqual(model.CARE_HELD_STATE, "charged (Battery Care)")
        self.assertNotIn("care-note", rows)            # the note was removed in 0.8.0
        self.assertFalse(any(r.kind == "note" for r in rows.values()))
        self.assertFalse(hasattr(model, "CARE_HELD_NOTE"))
        self.assertNotIn("care-held", rows)            # the state row already says it
        self.assertEqual(rows["level"].value, "93%")  # the level row is unchanged

    def test_drawn_sentence_case(self):
        from capstan_settings import render
        self.assertEqual(render._value_text(self._rows()["state"]), "Charged (Battery Care)")

    def test_care_off_or_not_full_keeps_plain_state(self):
        from capstan_settings import model
        off = {r.id: r for r in model.battery_rows({**FULL, "battery_care": False})}
        self.assertEqual(off["state"].value, "full")
        self.assertFalse(any(r.kind == "note" for r in off.values()))
        for st in (DISCHARGING, CHARGING):
            rows = {r.id: r for r in model.battery_rows({**st, "battery_care": True})}
            self.assertNotEqual(rows["state"].value, model.CARE_HELD_STATE, st)
            self.assertFalse(any(r.kind == "note" for r in rows.values()), st)

    def test_unplugged_full_is_not_held(self):
        rows = self._rows(plugged=False)
        self.assertEqual(rows["state"].value, "full")
        self.assertIn("care-held", rows)

    def test_care_mode_fallback_counts(self):
        from capstan_settings import model
        rows = {r.id: r for r in model.battery_rows({**FULL, "care_on": True})}
        self.assertEqual(rows["state"].value, model.CARE_HELD_STATE)

    def test_field_wins_over_derived_key(self):
        from capstan_settings import model
        # a pending toggle to off (effective_system) beats a stale care_on
        rows = model.battery_rows({**DISCHARGING, "battery_care": False, "care_on": True})
        self.assertNotIn(batterycare.TEXT, _labels(rows))

    def test_care_mode_fallback_via_read_system(self):
        from capstan_settings import model, sources
        p = Path(self.tmp.name, "system.json")
        p.write_text(json.dumps(DISCHARGING))
        self.care.write_text("1\n")
        raw = sources.read_system(p)
        self.assertIs(raw.get("care_on"), True)
        self.assertIn(batterycare.TEXT, _labels(model.battery_rows(raw)))
        self.care.write_text("0\n")
        raw = sources.read_system(p)
        self.assertNotIn("care_on", raw)
        self.assertNotIn(batterycare.TEXT, _labels(model.battery_rows(raw)))
        # with the field present, sysfs is not consulted
        p.write_text(json.dumps({**DISCHARGING, "battery_care": False}))
        self.care.write_text("1\n")
        self.assertNotIn("care_on", sources.read_system(p))
        self.assertEqual(self.care.read_text(), "1\n")

    def test_missing_file_stays_empty(self):
        from capstan_settings import sources
        self.assertEqual(sources.read_system(Path(self.tmp.name, "absent.json")), {})

    def test_pending_toggle_shows_row_immediately(self):
        """A pending toggle (effective_system overrides) moves the row before capstan-sys confirms."""
        from capstan_settings import model
        from capstan_settings.state import SettingsState
        st = SettingsState(display_available=True, spawn=lambda fn: None)
        st.apply_system({**DISCHARGING, "battery_care": False})
        self.assertNotIn(batterycare.TEXT, _labels(model.battery_rows(st.effective_system())))
        with mock.patch.object(st.writes, "overrides", lambda: {"battery_care": True}):
            self.assertIn(batterycare.TEXT, _labels(model.battery_rows(st.effective_system())))


if __name__ == "__main__":
    unittest.main()
