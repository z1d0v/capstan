"""Tests for Settings > Battery Direct DC row, state labels, help sheet, and toggle dispatch."""
from __future__ import annotations

import unittest
from unittest import mock

from capstan_settings import help as H
from capstan_settings import layout as L
from capstan_settings import model as M
from capstan_settings import pages as P
from capstan_settings.state import SettingsState


class SettingsDirectDcTests(unittest.TestCase):
    def test_direct_dc_row_hidden_when_unavailable_and_shown_when_bool(self):
        with mock.patch("capstan_ui.device.show_battery_care", return_value=True):
            rows_absent = M.battery_rows({"battery_pct": 80, "battery_care": True, "direct_dc": None, "plugged": True})
            self.assertNotIn("direct-dc", [r.id for r in rows_absent])

            rows_off = M.battery_rows({"battery_pct": 80, "battery_care": True, "direct_dc": False, "plugged": True})
            dc_row = next(r for r in rows_off if r.id == "direct-dc")
            self.assertEqual(dc_row.label, "Direct DC")
            self.assertEqual(dc_row.kind, "toggle")
            self.assertFalse(dc_row.on)
            self.assertEqual(dc_row.help, "direct-dc")

    def test_battery_state_labels_for_direct_dc_and_topup(self):
        with mock.patch("capstan_ui.device.show_battery_care", return_value=True):
            rows_active = M.battery_rows({
                "battery_pct": 72,
                "battery_status": "Not charging",
                "plugged": True,
                "battery_care": True,
                "direct_dc": True,
                "direct_dc_active": True,
                "direct_dc_topup": False,
            })
            state_row = next(r for r in rows_active if r.id == "state")
            self.assertEqual(state_row.value, M.DIRECT_DC_STATE)

            rows_topup = M.battery_rows({
                "battery_pct": 45,
                "battery_status": "Charging",
                "plugged": True,
                "battery_care": True,
                "direct_dc": True,
                "direct_dc_active": False,
                "direct_dc_topup": True,
            })
            state_topup = next(r for r in rows_topup if r.id == "state")
            self.assertEqual(state_topup.value, M.DIRECT_DC_TOPUP_STATE)

    def test_direct_dc_help_and_pad_toggle_and_flash_link(self):
        self.assertEqual(H.help_title("direct-dc"), "Direct DC")
        self.assertIn("40%", H.help_body("direct-dc"))
        self.assertIn("60%", H.help_body("direct-dc"))
        self.assertIn("direct-dc", L.PAD_TOGGLE_IDS)
        self.assertEqual(P.FLASH_LINKS["battery/direct-dc"], ("battery", "direct-dc"))

    def test_toggle_direct_dc_submits_write(self):
        st = SettingsState()
        st.system = {"battery_pct": 75, "battery_care": True, "direct_dc": False, "plugged": True}
        submitted = []

        class FakeWrites:
            merged: list = []

            def overrides(self):
                return {}

            def submit(self, key, overlay, fn, label):
                submitted.append((key, overlay, label))

        st.writes = FakeWrites()
        st.toggle_direct_dc()
        self.assertEqual(submitted, [("direct-dc", {"direct_dc": True}, "Direct DC")])


if __name__ == "__main__":
    unittest.main()
