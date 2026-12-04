"""Regression: on modern ([layout] home = false) a player-ui
restart inside the session left the player hidden, so the old widgets home
page (library stats, audio player, open player) was on screen. The player
showed only on the session's FIRST start (tmpfs marker), so a reboot was fine
but every later restart (package install, crash restart, theme switch to
modern) was not. A theme without home must show the player on every start
and must ignore --hide."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from capstan_ui import homeprefs as HP


class NoHomeRestartTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run = Path(self.tmp.name) / "run"
        self.prefs = Path(self.tmp.name) / "home.json"
        p = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.run), "CAPSTAN_HOME_PREFS": str(self.prefs)})
        p.start()
        self.addCleanup(p.stop)

    def test_no_home_theme_shows_player_on_every_start(self):
        self.prefs.write_text(json.dumps({"boot_to_player": False}))
        with mock.patch.object(HP, "theme_has_home", return_value=False):
            self.assertTrue(HP.boot_to_player_now())      # session's first start (boot)
            self.assertTrue(HP.boot_to_player_now())      # systemctl --user restart capstan-player-ui
            self.assertTrue(HP.boot_to_player_now())      # crash restart
        self.assertTrue((self.run / HP.ONCE_NAME).exists())

    def test_switch_to_no_home_theme_mid_session_shows_player(self):
        self.prefs.write_text(json.dumps({"boot_to_player": False}))
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertFalse(HP.boot_to_player_now())     # gold theme, home is the default page
        with mock.patch.object(HP, "theme_has_home", return_value=False):
            self.assertTrue(HP.boot_to_player_now())      # restart after switching to modern

    def test_home_themes_unchanged(self):
        self.prefs.write_text(json.dumps({"boot_to_player": True}))
        with mock.patch.object(HP, "theme_has_home", return_value=True):
            self.assertTrue(HP.boot_to_player_now())      # first start: boot to player
            self.assertFalse(HP.boot_to_player_now())     # a restart stays hidden (no pop over home/settings)

    def test_hidden_start_presents_on_no_home_theme(self):
        from capstan_player_ui.app import boot_to_player_start

        self.prefs.write_text(json.dumps({"boot_to_player": False}))
        with mock.patch.object(HP, "theme_has_home", return_value=False):
            HP.claim_first_start()                         # not the session's first start
            self.assertTrue(boot_to_player_start(hidden=True, view=None))

    def test_hide_is_ignored_without_home(self):
        from capstan_player_ui.app import PlayerWindow

        win = PlayerWindow.__new__(PlayerWindow)
        calls = []
        win.hide = lambda: calls.append("hide")
        with mock.patch("capstan_ui.theme.has_home", return_value=False):
            win.close_or_stay()
        self.assertEqual(calls, [])
        with mock.patch("capstan_ui.theme.has_home", return_value=True):
            win.close_or_stay()
        self.assertEqual(calls, ["hide"])

    def test_command_line_hide_uses_close_or_stay(self):
        import inspect
        from capstan_player_ui import app

        src = inspect.getsource(app.main)
        self.assertIn('state["win"].close_or_stay()', src)
        self.assertNotIn('if hide:\n            state["win"].hide()', src)


if __name__ == "__main__":
    unittest.main()
