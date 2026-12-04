"""Settings opened from outside always lands on the hub.

Leaving Settings on a subpage (e.g. going back to the player), then swiping
down the quick-settings shade and tapping Settings previously reopened the
last subpage. The shade sends OpenView("hub") (capstan_shell.shade.apply_tap);
the process stays alive and used to resume its kept stack for RESET_AFTER_S.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "capstan-settings"))
sys.path.insert(0, str(ROOT / "capstan-ui"))
sys.path.insert(0, str(ROOT / "capstan-shell"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_settings.launch import page_name  # noqa: E402
from capstan_settings.pages import HUB  # noqa: E402
from capstan_settings.state import SettingsState  # noqa: E402
from capstan_shell.shade import ShadeModel, apply_tap  # noqa: E402

from testsupport.settings import FakeCLI  # noqa: E402


def _deep(st: SettingsState) -> None:
    """Open Settings and walk hub -> display -> display/timeout with a scroll."""
    assert st.open_view("hub")
    st.push("display")
    st.push("display/timeout")
    st.page_scroll = 120.0
    assert st.nav == [HUB, "display", "display/timeout"]


class SettingsOpenRootTests(unittest.TestCase):
    def setUp(self) -> None:
        self.st = SettingsState(runner=FakeCLI())

    def test_shade_settings_button_asks_for_the_hub(self):
        _model, action = apply_tap(ShadeModel(), "settings")
        self.assertEqual(action, ("settings", "hub"))
        self.assertEqual(page_name(action[1]), HUB)

    def test_reopen_after_hide_lands_on_hub(self):
        _deep(self.st)
        self.st.hide(now=0.0)
        self.assertTrue(self.st.open_view("hub", now=1.0))   # seconds later, not stale
        self.assertEqual(self.st.nav, [HUB])
        self.assertEqual(self.st.page_scroll, 0.0)
        self.assertFalse(self.st.can_go_back)

    def test_blank_open_and_alias_land_on_hub(self):
        for page in ("", "settings"):
            _deep(self.st)
            self.st.hide(now=0.0)
            self.assertTrue(self.st.open_view(page, now=1.0))
            self.assertEqual(self.st.nav, [HUB], page)

    def test_raise_while_still_mapped_lands_on_hub(self):
        # Another app went full screen over Settings without a Hide.
        _deep(self.st)
        self.assertTrue(self.st.visible)
        self.assertTrue(self.st.open_view("hub"))
        self.assertEqual(self.st.nav, [HUB])
        self.assertEqual(self.st.page_scroll, 0.0)

    def test_hide_unwinds_so_the_warm_frame_is_the_hub(self):
        _deep(self.st)
        self.st.hide(now=0.0)
        self.assertEqual(self.st.nav, [HUB])

    def test_navigation_and_back_still_work_after_reopen(self):
        _deep(self.st)
        self.st.hide(now=0.0)
        self.st.open_view("hub", now=1.0)
        self.st.push("display")
        self.st.push("display/timeout")
        self.assertEqual(self.st.page, "display/timeout")
        self.assertTrue(self.st.go_back())
        self.assertEqual(self.st.page, "display")
        self.assertTrue(self.st.go_back())
        self.assertEqual(self.st.page, HUB)
        self.assertFalse(self.st.go_back())

    def test_deep_links_still_open_their_page(self):
        _deep(self.st)
        self.st.hide(now=0.0)
        self.assertTrue(self.st.open_view("display/timeout", now=1.0))
        self.assertEqual(self.st.nav, [HUB, "display", "display/timeout"])
        self.assertEqual(self.st.page_scroll, 0.0)

    def test_no_stale_pairing_state_after_reopen(self):
        self.st.open_view("hub")
        self.st.push("wireless")
        self.st.push("wireless/bluetooth")
        self.st.push("wireless/bluetooth/pair")
        self.st.bt_phase = "pin"
        self.st.bt_error = "wrong PIN"
        self.st.hide(now=0.0)
        self.st.open_view("hub", now=1.0)
        self.assertEqual(self.st.nav, [HUB])
        self.assertEqual((self.st.bt_phase, self.st.bt_error), ("", ""))


if __name__ == "__main__":
    unittest.main()
