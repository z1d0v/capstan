"""Layout literals that were named in the cleanup keep their old values."""
from __future__ import annotations

import unittest

from capstan_player_ui import eq
from capstan_settings import layout as SL


class NamedConstantTests(unittest.TestCase):
    def test_settings_row_constants(self):
        self.assertEqual((SL.ROW_MIN_H, SL.ROW_PAD_Y, SL.ABOUT_LINE_GAP, SL.METER_LABEL_GAP),
                         (100.0, 24.0, 4.0, 16.0))
        self.assertGreaterEqual(SL.about_row_h(), 100.0)
        self.assertGreaterEqual(SL.meter_row_h(), 100.0)

    def test_eq_list_constants(self):
        self.assertEqual((eq.LIST_ACTIONS_H, eq.LIST_SLIDER_LABEL_W), (78, 48))


if __name__ == "__main__":
    unittest.main()
