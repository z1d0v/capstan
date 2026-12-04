"""Battery Care indicator: condition, status-bar slot, no shade row, Settings row, no sysfs writes."""
import os
import tempfile
import unittest
from pathlib import Path

import cairo

from capstan_ui import batterycare, theme
from capstan_shell import statusbar, shade, sysctl


class Held(unittest.TestCase):
    def test_condition(self):
        base = {"plugged": True, "battery_care": True, "battery_status": "Full"}
        self.assertTrue(batterycare.held(base))
        self.assertFalse(batterycare.held({**base, "battery_care": False}))
        self.assertFalse(batterycare.held({**base, "battery_status": "Charging"}))
        self.assertFalse(batterycare.held({**base, "plugged": False}))
        self.assertFalse(batterycare.held({}))
        self.assertFalse(batterycare.held(None))

    def test_sysfs_fallback_is_read_only_and_only_when_plugged(self):
        with tempfile.TemporaryDirectory() as d:
            care, st = Path(d, "care_mode"), Path(d, "status")
            care.write_text("1\n"); st.write_text("Full\n")
            os.environ["CAPSTAN_BATTERY_CARE_MODE"] = str(care)
            os.environ["CAPSTAN_BATTERY_CHARGER_STATUS"] = str(st)
            try:
                self.assertTrue(batterycare.held({"plugged": True}, sysfs=True))
                self.assertFalse(batterycare.held({"plugged": True}))          # no sysfs unless asked
                self.assertFalse(batterycare.held({"plugged": False}, sysfs=True))
                st.write_text("Charging\n")
                self.assertFalse(batterycare.held({"plugged": True}, sysfs=True))
                st.write_text("Full\n"); care.write_text("0\n")
                self.assertFalse(batterycare.held({"plugged": True}, sysfs=True))
                self.assertEqual(care.read_text(), "0\n")
            finally:
                os.environ.pop("CAPSTAN_BATTERY_CARE_MODE"); os.environ.pop("CAPSTAN_BATTERY_CHARGER_STATUS")

    def test_module_never_opens_for_write(self):
        src = Path(batterycare.__file__).read_text()
        for bad in ("write_text", "open(", "'w'", '"w"', "os.write"):
            self.assertNotIn(bad, src)

    def test_parse_system_flag(self):
        s = sysctl.parse_system({"plugged": True, "battery_care": True, "battery_status": "Full", "battery_pct": 93})
        self.assertTrue(s["care_held"])
        self.assertFalse(sysctl.parse_system({"plugged": True, "battery_pct": 50})["care_held"])


class Bar(unittest.TestCase):
    def slots(self, care, width=720):
        bar = statusbar.BarState(battery=93, care=care, wifi="connected", wifi_signal=3,
                                 bluetooth="connected", hold=True, route="se", volume=40)
        fmt, lab, vol = statusbar.pack_status_bar(bar, width)
        return bar, statusbar.status_bar_slots(bar, width, lab, vol)

    def test_slot_left_of_battery_no_overlap(self):
        _bar, off = self.slots(False)
        _bar, on = self.slots(True)
        names = [s.name for s in on]
        self.assertIn("battery_care", names)
        self.assertNotIn("battery_care", [s.name for s in off])
        for a, b in zip(sorted(on, key=lambda s: s.x), sorted(on, key=lambda s: s.x)[1:]):
            self.assertLessEqual(a.x + a.w, b.x + 0.01, (a.name, b.name))
        care = next(s for s in on if s.name == "battery_care")
        batt = next(s for s in on if s.name == "battery")
        self.assertLess(care.x + care.w, batt.x)

    def test_draws(self):
        for care in (False, True):
            bar, _ = self.slots(care)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 60)
            statusbar.draw_status_bar(cairo.Context(surf), bar)


class Shade(unittest.TestCase):
    def test_no_row_and_no_extra_height(self):
        a = shade.shade_from(system={"care_on": False})
        b = shade.shade_from(system={"care_on": True})
        self.assertFalse(hasattr(b, "care"))
        self.assertEqual(shade.shade_panel_height(b), shade.shade_panel_height(a))
        x, y0, w, h = shade.shade_panel_rect(shade.shade_panel_height(b))
        self.assertLessEqual(y0 + h, 1280)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        shade.draw_shade(cairo.Context(surf), statusbar.BarState(battery=93, care=True), b)


class Settings(unittest.TestCase):
    def test_row(self):
        from capstan_settings import model
        rows = model.battery_rows({"battery_pct": 93, "plugged": True, "battery_care": True, "battery_status": "Full"})
        # held at the limit: the state row says "charged (Battery Care)", no note under it
        self.assertNotIn("Battery Care is on", [r.label for r in rows])
        self.assertFalse(any(r.kind == "note" for r in rows))
        # follows the setting, not the care limit: charging still shows it, care off never does
        rows = model.battery_rows({"battery_pct": 93, "plugged": True, "battery_care": True, "battery_status": "Charging"})
        self.assertIn("Battery Care is on", [r.label for r in rows])
        rows = model.battery_rows({"battery_pct": 93, "plugged": True, "battery_care": False, "battery_status": "Full"})
        self.assertNotIn("Battery Care is on", [r.label for r in rows])


class Glyph(unittest.TestCase):
    def test_overlay_png_used_and_tinted(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "i.png")
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 40, 20)
            c = cairo.Context(s); c.set_source_rgb(1, 1, 1); c.paint(); s.write_to_png(str(p))
            os.environ["CAPSTAN_BATTERY_CARE_ICON"] = str(p)
            batterycare.clear_cache()
            try:
                self.assertAlmostEqual(batterycare.glyph_size(22)[0], 44.0)
                out = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 40)
                self.assertTrue(batterycare.paint_glyph(cairo.Context(out), 50, 20, 22, theme.current().color("text")))
            finally:
                os.environ.pop("CAPSTAN_BATTERY_CARE_ICON"); batterycare.clear_cache()

    def test_public_fallback_is_original_shield(self):
        os.environ["CAPSTAN_BATTERY_CARE_ICON"] = "/nonexistent"
        batterycare.clear_cache()
        try:
            self.assertAlmostEqual(batterycare.glyph_size(22)[0], 22 * batterycare.SHIELD_ASPECT)
        finally:
            os.environ.pop("CAPSTAN_BATTERY_CARE_ICON")


if __name__ == "__main__":
    unittest.main()
