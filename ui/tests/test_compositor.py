"""Compositor IPC (capstan_ui.compositor): sway is the real path, Hyprland the
fallback until the owner confirms; then the Hyprland cases here go too."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from capstan_ui import compositor as C

ENV_KEYS = ("CAPSTAN_COMPOSITOR", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK", "CAPSTAN_HYPRCTL", "CAPSTAN_SWAYMSG")


def env(**kw):
    clean = {k: "" for k in ENV_KEYS}
    clean.update(kw)
    return mock.patch.dict(os.environ, clean)


SWAY_TREE = {
    "type": "root", "nodes": [{"type": "output", "nodes": [{"type": "workspace", "nodes": [
        {"type": "con", "id": 11, "app_id": "foot", "focused": False, "nodes": []},
        {"type": "con", "id": 12, "focused": False, "nodes": [
            {"type": "con", "id": 13, "app_id": None, "window_properties": {"class": "Spotify"},
             "focused": True, "nodes": []}]},
    ], "floating_nodes": []}]}],
}


class DetectTests(unittest.TestCase):
    def test_kind_from_environment(self):
        with env():
            self.assertEqual(C.kind(), "")
        with env(HYPRLAND_INSTANCE_SIGNATURE="abc"):
            self.assertEqual(C.kind(), "hyprland")
        with env(SWAYSOCK="/run/user/1000/sway-ipc.sock"):
            self.assertEqual(C.kind(), "sway")
        with env(SWAYSOCK="/s", HYPRLAND_INSTANCE_SIGNATURE="abc"):
            self.assertEqual(C.kind(), "hyprland")  # Hyprland exports both under XWayland helpers
        with env(SWAYSOCK="/s", CAPSTAN_COMPOSITOR="none"):
            self.assertEqual(C.kind(), "")
        with env(CAPSTAN_COMPOSITOR="Sway"):
            self.assertEqual(C.kind(), "sway")

    def test_docstring_records_the_sway_decision(self):
        self.assertIn("sway", C.__doc__)
        self.assertIn("Hyprland stays installable until the owner confirms", C.__doc__)
        self.assertIn("delete the\nHyprland branches", C.__doc__)


class CommandTests(unittest.TestCase):
    def test_hide_window_args(self):
        self.assertEqual(C.hide_window_args({"id": 42}, k="sway"), ["[con_id=42]", "move", "scratchpad"])
        args = C.hide_window_args({"address": "0x55aa"}, k="hyprland")
        self.assertEqual(args[0], "dispatch")
        self.assertIn('window = "address:0x55aa"', args[1])
        self.assertIn(f'workspace = "{C.HIDDEN_WORKSPACE}"', args[1])
        self.assertIn("follow = false", args[1])
        self.assertIn("address:0x1", C.hide_window_args({"address": "address:0x1"}, k="hyprland")[1])

    def test_focused_window_sway_tree(self):
        calls = []

        def runner(*a):
            calls.append(a)
            return json.dumps(SWAY_TREE), "", 0

        with env(SWAYSOCK="/s"):
            w = C.focused_window(runner)
        self.assertEqual(calls, [("-t", "get_tree")])
        self.assertEqual(w, {"class": "Spotify", "id": 13, "address": ""})
        with env(SWAYSOCK="/s"):
            self.assertIsNone(C.focused_window(lambda *a: ("", "no ipc", 1)))
            self.assertIsNone(C.focused_window(lambda *a: ("not json", "", 0)))

    def test_focused_window_hyprland(self):
        with env(HYPRLAND_INSTANCE_SIGNATURE="x"):
            w = C.focused_window(lambda *a: (json.dumps({"class": "foot", "address": "0x1"}), "", 0))
            self.assertEqual(w["address"], "0x1")
            self.assertIsNone(C.focused_window(lambda *a: ('{"class": ""}', "", 0)))

    def test_outputs_parsing(self):
        sway = [{"name": "DSI-1", "active": True, "scale": 2.0, "current_mode": {"width": 720, "height": 1280},
                 "rect": {"x": 0, "y": 0, "width": 360, "height": 640}},
                {"name": "HDMI-A-1", "active": False}]
        hypr = [{"name": "DSI-1", "width": 720, "height": 1280, "scale": 2.0}]
        want = [{"name": "DSI-1", "width": 720, "height": 1280, "scale": 2.0,
                 "logical_width": 360, "logical_height": 640}]
        with env(SWAYSOCK="/s"):
            self.assertEqual(C.outputs(lambda *a: (json.dumps(sway), "", 0)), want)
        with env(HYPRLAND_INSTANCE_SIGNATURE="x"):
            self.assertEqual(C.outputs(lambda *a: (json.dumps(hypr), "", 0)), want)
        with env():
            self.assertEqual(C.outputs(lambda *a: self.fail("no compositor: no call")), [])


class FullscreenTests(unittest.TestCase):
    def test_fullscreen_args(self):
        self.assertEqual(C.fullscreen_args("org.capstan.PlayerUI", k="sway"),
                         ['[app_id="^org[.]capstan[.]PlayerUI$"]', "fullscreen", "enable"])
        self.assertIsNone(C.fullscreen_args("org.capstan.PlayerUI", k="hyprland"))  # GTK's request works there
        self.assertIsNone(C.fullscreen_args("", k="sway"))
        # criteria injection is impossible: only [A-Za-z0-9._-] survive
        self.assertEqual(C.fullscreen_args('a"]; exec rm', k="sway")[0], '[app_id="^aexecrm$"]')

    def test_fullscreen_noop_outside_sway(self):
        with env(HYPRLAND_INSTANCE_SIGNATURE="x"):
            self.assertIsNone(C.fullscreen("org.capstan.Settings"))
        with env():
            self.assertIsNone(C.fullscreen("org.capstan.Settings"))


class AsyncTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.log = d / "calls.log"
        self.bin = d / "fakemsg"
        self.bin.write_text(f"#!/bin/sh\necho \"$*\" >> '{self.log}'\n", encoding="utf-8")
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.td.cleanup()

    def test_reload_is_a_noop_without_a_compositor(self):
        with env():
            self.assertIsNone(C.reload())

    def test_reload_runs_in_the_background(self):
        for var, key in (("SWAYSOCK", "CAPSTAN_SWAYMSG"), ("HYPRLAND_INSTANCE_SIGNATURE", "CAPSTAN_HYPRCTL")):
            self.log.unlink(missing_ok=True)
            with env(**{var: "x", key: str(self.bin)}):
                t = C.reload()
                self.assertIsNotNone(t)
                self.assertTrue(t.daemon)
                t.join(5)
            self.assertEqual(self.log.read_text().split(), ["reload"])

    def test_fullscreen_runs_swaymsg_in_the_background(self):
        with env(SWAYSOCK="/s", CAPSTAN_SWAYMSG=str(self.bin)):
            t = C.fullscreen("org.capstan.PlayerUI")
            t.join(5)
        self.assertEqual(self.log.read_text().strip(), '[app_id="^org[.]capstan[.]PlayerUI$"] fullscreen enable')

    def test_run_reports_missing_binary(self):
        with env(CAPSTAN_SWAYMSG="/nonexistent/swaymsg"):
            _out, err, code = C.run("-t", "get_outputs", k="sway")
        self.assertEqual(code, 127)
        self.assertIn("not found", err)

    def test_no_synchronous_compositor_calls_on_ui_paths(self):
        """go_home hops to a thread; osd reload goes through the async shim."""
        root = Path(__file__).resolve().parents[1]
        chrome = (root / "capstan-shell/capstan_shell/chrome.py").read_text(encoding="utf-8")
        osd = (root / "capstan-shell/capstan_shell/osd.py").read_text(encoding="utf-8")
        self.assertIn("compositor.in_background(go_home_or_player)", chrome)
        self.assertIn("compositor.reload()", osd)
        for src in (chrome, osd):
            self.assertNotIn("subprocess.run([\"hyprctl\"", src)


if __name__ == "__main__":
    unittest.main()
