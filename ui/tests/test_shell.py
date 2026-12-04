"""org.capstan.Shell bus, generic GoHome with a mocked hyprctl, and unit files."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class ShellBusTests(unittest.TestCase):
    def test_canonical_name_and_api(self):
        from capstan_shell.chrome import (
            SHELL_BUS_NAME,
            SHELL_IFACE,
            SHELL_INTROSPECTION_XML,
            SHELL_METHODS,
            SHELL_OBJECT_PATH,
        )

        self.assertEqual(SHELL_BUS_NAME, "org.capstan.Shell")
        self.assertEqual(SHELL_IFACE, "org.capstan.Shell")
        self.assertEqual(SHELL_OBJECT_PATH, "/org/capstan/Shell")
        self.assertEqual(
            SHELL_METHODS,
            ("OpenShade", "CloseShade", "ShowPowerMenu", "ShowLock", "HideLock", "GoHome", "IsLocked"),
        )
        self.assertIn('name="org.capstan.Shell"', SHELL_INTROSPECTION_XML)
        self.assertIn('name="LockActive"', SHELL_INTROSPECTION_XML)
        self.assertIn('access="read"', SHELL_INTROSPECTION_XML)
        self.assertNotIn("org.capstan.Osd", SHELL_INTROSPECTION_XML)
        self.assertNotIn("/org/capstan/Osd", SHELL_INTROSPECTION_XML)

    def test_no_osd_compat_name_in_shell_code(self):
        for p in sorted((ROOT / "capstan-shell").rglob("*")):
            if not p.is_file() or p.suffix in {".pyc", ".png"} or "__pycache__" in p.parts:
                continue
            text = p.read_text(encoding="utf-8")
            # Mentions of the old name are only allowed when saying it is gone.
            for i, line in enumerate(text.splitlines(), 1):
                if "org.capstan.Osd" not in line and "/org/capstan/Osd" not in line:
                    continue
                lowered = line.lower()
                allowed = (
                    "no org.capstan.osd" in lowered
                    or "no `org.capstan.osd`" in lowered
                    or "there is no org.capstan.osd" in lowered
                    or "compatibility name" in lowered
                )
                self.assertTrue(allowed, f"compat D-Bus name in {p}:{i}: {line}")


class UnitFileTests(unittest.TestCase):
    def _unit(self, rel: str) -> str:
        return (ROOT / rel).read_text()

    def test_shell_unit(self):
        text = self._unit("capstan-shell/systemd/user/capstan-shell.service")
        self.assertIn("PartOf=graphical-session.target", text)
        self.assertIn("After=graphical-session.target", text)
        self.assertIn("WantedBy=capstan-session.target", text)
        self.assertIn("Restart=on-failure", text)
        self.assertIn("Type=dbus", text)
        self.assertIn("BusName=org.capstan.Shell", text)
        self.assertIn("ExecStart=/usr/bin/capstan-shell", text)
        self.assertNotIn("org.capstan.Osd", text)
        self.assertNotIn("capstan-osd", text)

    def test_player_and_widgets_wanted_by_session(self):
        player = self._unit("capstan-player/systemd/user/capstan-player.service")
        widgets = self._unit("capstan-widgets/systemd/user/capstan-widgets.service")
        ui = self._unit("capstan-widgets/systemd/user/capstan-player-ui.service")
        self.assertIn("WantedBy=default.target capstan-session.target", player)
        self.assertIn("Restart=on-failure", player)
        self.assertIn("WantedBy=graphical-session.target capstan-session.target", widgets)
        self.assertIn("PartOf=graphical-session.target", widgets)
        self.assertIn("WantedBy=capstan-session.target", ui)
        self.assertIn("ExecStart=/usr/bin/capstan-player-ui --hidden", ui)
        self.assertIn("preloaded hidden at login", ui.lower())
        self.assertNotIn("never enabled", ui.lower())

    def test_settings_unit(self):
        text = self._unit("capstan-settings/systemd/user/capstan-settings.service")
        self.assertIn("WantedBy=capstan-session.target", text)
        self.assertIn("Restart=on-failure", text)
        self.assertIn("ExecStart=/usr/bin/capstan-settings --hidden", text)
        self.assertIn("preloaded hidden at login", text.lower())
        self.assertNotIn("never enabled", text.lower())
        self.assertIn("PartOf=graphical-session.target", text)

    def test_osd_unit_is_gone(self):

        self.assertFalse((ROOT / "capstan-widgets/systemd/user/capstan-osd.service").exists())
        self.assertFalse((ROOT / "capstan-widgets/bin/capstan-osd").exists())
        self.assertTrue((ROOT / "capstan-shell/bin/capstan-shell").exists())


class GenericGoHomeTests(unittest.TestCase):
    def tearDown(self) -> None:
        from capstan_shell import home

        home.set_hyprctl_runner(None)

    def test_hides_registered_app_via_dbus_not_hypr_dispatch(self):
        from capstan_shell import home

        calls: list[tuple] = []

        def fake_hypr(*args: str) -> str:
            calls.append(args)
            if args[:2] == ("activewindow", "-j"):
                return json.dumps({"class": "org.capstan.PlayerUI", "address": "0xabc"})
            return ""

        home.set_hyprctl_runner(fake_hypr)
        with mock.patch.object(home, "_session_call", return_value=True) as dbus:
            self.assertTrue(home.hide_focused_app())
        dbus.assert_called_once_with(
            home.PLAYER_UI_BUS, home.PLAYER_UI_PATH, home.PLAYER_UI_IFACE, "Hide"
        )
        # No workspace move when the class is registered.
        self.assertEqual([c for c in calls if c and c[0] == "dispatch"], [])

    def test_device_window_class_hides_player_ui_via_dbus(self):
        from capstan_shell import home

        def fake_hypr(*args: str) -> str:
            if args[:2] == ("activewindow", "-j"):
                return json.dumps({"class": home.PLAYER_UI_WINDOW_CLASS, "address": "0xabc"})
            return ""

        home.set_hyprctl_runner(fake_hypr)
        with mock.patch.object(home, "_session_call", return_value=True) as dbus:
            self.assertTrue(home.hide_focused_app())
        dbus.assert_called_once_with(
            home.PLAYER_UI_BUS, home.PLAYER_UI_PATH, home.PLAYER_UI_IFACE, "Hide"
        )
        self.assertEqual(home.PLAYER_UI_WINDOW_CLASS, "capstan-player-ui")
        self.assertIn(home.PLAYER_UI_WINDOW_CLASS, home.registered_apps())

    def test_device_window_class_hides_settings_via_dbus(self):
        from capstan_shell import home

        def fake_hypr(*args: str) -> str:
            if args[:2] == ("activewindow", "-j"):
                return json.dumps({"class": home.SETTINGS_WINDOW_CLASS, "address": "0xset"})
            return ""

        home.set_hyprctl_runner(fake_hypr)
        with mock.patch.object(home, "_session_call", return_value=True) as dbus:
            self.assertTrue(home.hide_focused_app())
        dbus.assert_called_once_with(
            home.SETTINGS_BUS, home.SETTINGS_PATH, home.SETTINGS_IFACE, "Hide"
        )
        self.assertEqual(home.SETTINGS_WINDOW_CLASS, "capstan-settings")
        self.assertIn(home.SETTINGS_WINDOW_CLASS, home.registered_apps())

    def test_unregistered_window_moves_with_lua_dispatcher(self):
        from capstan_shell import home

        calls: list[tuple] = []

        def fake_hypr(*args: str) -> str:
            calls.append(args)
            if args[:2] == ("activewindow", "-j"):
                return json.dumps({"class": "org.example.Demo", "address": "0xdef"})
            return "ok"

        home.set_hyprctl_runner(fake_hypr)
        with mock.patch.object(home, "_session_call") as dbus:
            self.assertTrue(home.hide_focused_app())
        dbus.assert_not_called()
        expected = home.hidden_move_dispatch("0xdef")
        self.assertIn(("dispatch", expected), calls)
        self.assertIn("follow = false", expected)
        self.assertIn('window = "address:0xdef"', expected)
        self.assertIn(f'workspace = "{home.HIDDEN_WORKSPACE}"', expected)
        self.assertTrue(expected.startswith("hl.dsp.window.move("))
        self.assertNotIn("movetoworkspacesilent", expected)
        # An address that already has the prefix is not doubled.
        self.assertEqual(home.address_selector("address:0xdef"), "address:0xdef")

    def test_unregistered_window_logs_when_lua_dispatch_is_rejected(self):
        from capstan_shell import home

        def fake_hypr(*args: str):
            if args[:2] == ("activewindow", "-j"):
                return json.dumps({"class": "org.example.Demo", "address": "0xdef"})
            return ("", "unknown dispatcher", 1)

        home.set_hyprctl_runner(fake_hypr)
        with mock.patch.object(home, "_session_call") as dbus:
            with self.assertLogs("capstan.shell", level="ERROR") as cm:
                self.assertFalse(home.hide_focused_app())
        dbus.assert_not_called()
        joined = "\n".join(cm.output)
        self.assertIn("rejected", joined.lower())
        self.assertIn("org.example.Demo", joined)
        self.assertIn("address:0xdef", joined)

    def test_capstan_hyprctl_env_runs_the_mock_binary(self):
        from capstan_shell import home

        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "fake-hyprctl"
            script.write_text(textwrap.dedent("""\
                #!/bin/sh
                if [ "$1" = "activewindow" ] && [ "$2" = "-j" ]; then
                    echo '{"class":"demo.app","address":"0x1"}'
                fi
            """))
            script.chmod(script.stat().st_mode | stat.S_IEXEC)
            home.set_hyprctl_runner(None)
            with mock.patch.dict(os.environ, {"CAPSTAN_HYPRCTL": str(script)}):
                win = home.focused_window()
            self.assertEqual(win["class"], "demo.app")
            self.assertEqual(win["address"], "0x1")

    def test_no_focused_window_is_false_not_an_error(self):
        from capstan_shell import home

        home.set_hyprctl_runner(lambda *args: "")
        self.assertIsNone(home.focused_window())
        self.assertFalse(home.hide_focused_app())

    def test_go_home_noop_when_locked_does_not_call_hyprctl(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_shell.lockscreen import LockController
        from capstan_shell import home

        ran = []
        home.set_hyprctl_runner(lambda *args: ran.append(args) or "")
        app = ChromeApp.__new__(ChromeApp)
        app.lock_ctrl = LockController()
        app._glib = None
        app.close_shade = lambda: ran.append("shade")
        app.lock_ctrl.show()
        app.go_home()
        self.assertEqual(ran, [])

    def test_settings_is_registered_for_gohome(self):
        from capstan_shell import home

        calls: list[tuple] = []

        def fake_hypr(*args: str) -> str:
            calls.append(args)
            if args[:2] == ("activewindow", "-j"):
                return json.dumps({"class": "org.capstan.Settings", "address": "0xset"})
            return ""

        home.set_hyprctl_runner(fake_hypr)
        with mock.patch.object(home, "_session_call", return_value=True) as dbus:
            self.assertTrue(home.hide_focused_app())
        dbus.assert_called_once_with(
            home.SETTINGS_BUS, home.SETTINGS_PATH, home.SETTINGS_IFACE, "Hide"
        )
        self.assertEqual([c for c in calls if c and c[0] == "dispatch"], [])

    def test_player_lua_does_not_start_the_shell(self):

        lua = (ROOT / "capstan-player/hyprland/capstan-player.lua").read_text()
        self.assertNotIn("capstan-osd.service", lua)
        self.assertNotIn("capstan-shell.service", lua)
        self.assertIn("capstan-player.service capstan-widgets.service", lua)


if __name__ == "__main__":
    unittest.main()
