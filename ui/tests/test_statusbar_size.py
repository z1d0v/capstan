"""Status bar icon sizes: owner decision 2026-11-16, the medium set."""
import unittest

from capstan_shell import statusbar as SB


class StatusBarSizeTests(unittest.TestCase):
    def test_medium_sizes(self):
        self.assertEqual(SB.BAR_H, 60)
        self.assertIsNone(SB.BAR_FONT)  # None = the theme's body size (T.body)
        # Volume matches the battery mark (22, fit=row). The jack size is
        # kept for the shade / OSD only; the bar no longer draws it.
        self.assertEqual(SB.BATT_SIZE, 22)
        self.assertEqual(SB.SPEAKER_SIZE, 22)
        self.assertEqual(SB.RADIO_SIZE, 22)
        self.assertEqual(SB.HOLD_SIZE, 22)
        self.assertEqual(SB.HOLD_SIZE, SB.BATT_SIZE)
        self.assertEqual(SB.SPEAKER_SIZE, SB.BATT_SIZE)
        self.assertEqual(SB.RADIO_SIZE, SB.BATT_SIZE)
        from capstan_ui.typography import T
        # the bar text follows the theme's text size like the rest of the UI.
        self.assertEqual(SB.bar_font(), int(T.body))


if __name__ == "__main__":
    unittest.main()
