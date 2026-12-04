#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-compositor against a fake sway IPC server and a fake hyprctl (no compositor needed)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "capstan-compositor"


def load():
    loader = importlib.machinery.SourceFileLoader("capstan_compositor", str(TOOL))
    spec = importlib.util.spec_from_loader("capstan_compositor", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


cc = load()

# A `swaymsg -t get_outputs` reply in sway 1.12's shape for the panel at scale 2 (rect is logical px).
OUTPUTS = json.loads((Path(__file__).resolve().parent / "sway-get-outputs.json").read_text())
TREE = {"type": "root", "nodes": [{"type": "output", "name": "DSI-1", "nodes": [
    {"type": "workspace", "name": "1", "nodes": [
        {"type": "con", "id": 7, "app_id": "capstan-player-ui", "name": "Player", "pid": 42, "focused": True,
         "fullscreen_mode": 1, "nodes": [], "floating_nodes": []}], "floating_nodes": []},
    {"type": "workspace", "name": "capstan-hidden", "nodes": [
        {"type": "con", "id": 9, "app_id": "capstan-settings", "name": "Settings", "pid": 43, "focused": False,
         "fullscreen_mode": 1, "nodes": [], "floating_nodes": []}], "floating_nodes": []}]}]}
WORKSPACES = [{"name": "1", "focused": True}, {"name": "capstan-hidden", "focused": False}]


class FakeSway(threading.Thread):
    def __init__(self, path: str):
        super().__init__(daemon=True)
        self.path, self.commands = path, []
        self.outputs_data = json.loads(json.dumps(OUTPUTS))  # per-server copy, tests may flip power/scale
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(8)

    def run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                head = b""
                while len(head) < 14:
                    d = c.recv(14 - len(head))
                    if not d:
                        break
                    head += d
                if len(head) < 14:
                    continue  # a liveness probe
                n, t = struct.unpack("=II", head[6:])
                payload = b""
                while len(payload) < n:
                    payload += c.recv(n - len(payload))
                if t == 0:
                    self.commands.append(payload.decode())
                    body = [{"success": True}]
                else:
                    body = {1: WORKSPACES, 3: self.outputs_data, 4: TREE, 7: {"human_readable": "1.12"}}[t]
                data = json.dumps(body).encode()
                c.sendall(b"i3-ipc" + struct.pack("=II", len(data), t) + data)

    def close(self):
        self.sock.close()


class Env:
    def __init__(self, **kv):
        self.kv, self.old = kv, {}

    def __enter__(self):
        for k, v in self.kv.items():
            self.old[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def __exit__(self, *a):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class SwayBackend(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.run_dir = self.t.name
        self.path = os.path.join(self.run_dir, "sway-ipc.1000.55.sock")
        self.fake = FakeSway(self.path)
        self.fake.start()
        Path(self.run_dir, "wayland-1").touch()
        self.env = Env(XDG_RUNTIME_DIR=self.run_dir, SWAYSOCK=None, HYPRLAND_INSTANCE_SIGNATURE=None,
                       WAYLAND_DISPLAY=None, CAPSTAN_COMPOSITOR=None)
        self.env.__enter__()

    def tearDown(self):
        self.env.__exit__()
        self.fake.close()
        self.t.cleanup()

    def test_discovers_the_socket_without_swaysock(self):
        b = cc.connect()
        self.assertEqual((b.name, b.sock), ("sway", self.path))
        self.assertEqual(b.env(), {"SWAYSOCK": self.path, "XDG_RUNTIME_DIR": self.run_dir,
                                   "WAYLAND_DISPLAY": "wayland-1"})

    def test_outputs_are_normalised(self):
        o = cc.connect().outputs()[0]
        self.assertEqual((o["name"], o["width"], o["height"], o["scale"], o["transform"]), ("DSI-1", 720, 1280, 2.0, 0))
        self.assertEqual((o["logical_width"], o["logical_height"], o["refresh_hz"], o["dpms"]), (360, 640, 60.15, True))

    def test_dpms_reload_hide_show(self):
        b = cc.connect()
        self.assertTrue(b.dpms(False))
        self.assertTrue(b.dpms(True, "DSI-1"))
        self.assertTrue(b.reload())
        w = cc.find_window(b, focused=True)
        self.assertEqual((w["id"], w["app_id"], w["fullscreen"], w["hidden"]), ("7", "capstan-player-ui", True, False))
        self.assertTrue(b.hide(w["id"]))
        hidden = cc.find_window(b, app_id="capstan-settings")
        self.assertTrue(hidden["hidden"])
        self.assertTrue(b.show(hidden["id"]))
        self.assertEqual(self.fake.commands, [
            "output * power off", 'output "DSI-1" power on', "reload",
            "[con_id=7] move container to workspace capstan-hidden",
            '[con_id=9] move container to workspace "1"; [con_id=9] focus'])

    def test_cli(self):
        env = dict(os.environ)
        r = subprocess.run([sys.executable, str(TOOL), "backend"], capture_output=True, text=True, env=env)
        self.assertEqual(r.stdout.strip(), "sway")
        r = subprocess.run([sys.executable, str(TOOL), "outputs"], capture_output=True, text=True, env=env)
        self.assertEqual(json.loads(r.stdout)[0]["logical_width"], 360)
        r = subprocess.run([sys.executable, str(TOOL), "hide", "--focused"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([sys.executable, str(TOOL), "env"], capture_output=True, text=True, env=env)
        self.assertIn(f"export SWAYSOCK='{self.path}'", r.stdout)
        r = subprocess.run([sys.executable, str(TOOL), "bogus"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2)

    def test_stale_swaysock_is_ignored(self):
        with Env(SWAYSOCK=os.path.join(self.run_dir, "gone.sock")):
            self.assertEqual(cc.connect().sock, self.path)

    def test_output_rescale_reapplies_scale_on_a_powered_output(self):
        b = cc.connect()
        self.assertTrue(b.output_rescale())
        self.assertEqual(self.fake.commands, ['output "DSI-1" scale 2'])
        # Idempotent: a second call sends the same command again (that is the point: GDK needs the event).
        self.assertTrue(b.output_rescale())
        self.assertEqual(self.fake.commands, ['output "DSI-1" scale 2', 'output "DSI-1" scale 2'])

    def test_output_rescale_skips_a_powered_off_output(self):
        self.fake.outputs_data[0]["power"] = False
        self.fake.outputs_data[0]["scale"] = 1.0
        b = cc.connect()
        self.assertTrue(b.output_rescale())
        self.assertEqual(self.fake.commands, [])

    def test_cli_output_rescale(self):
        env = dict(os.environ)
        r = subprocess.run([sys.executable, str(TOOL), "output-rescale"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.fake.commands, ['output "DSI-1" scale 2'])


class HyprBackend(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        d = Path(self.t.name)
        (d / "hypr" / "abc").mkdir(parents=True)
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(d / "hypr" / "abc" / ".socket.sock"))
        self.srv.listen(4)
        self.log = d / "hyprctl.log"
        fake = d / "hyprctl"
        mons = json.dumps([{"name": "DSI-1", "width": 720, "height": 1280, "scale": 1.6, "transform": 0,
                            "refreshRate": 60.15, "focused": True, "dpmsStatus": True,
                            "physicalWidth": 65, "physicalHeight": 117}])
        clients = json.dumps([{"address": "0x55", "class": "foot", "title": "t", "pid": 9,
                               "workspace": {"name": "1"}, "fullscreen": 0}])
        fake.write_text(f"""#!/bin/sh
echo "$*" >> {self.log}
case "$1" in
  monitors) echo '{mons}' ;;
  clients) echo '{clients}' ;;
  activewindow) echo '{{"address": "0x55"}}' ;;
  activeworkspace) echo '{{"name": "1"}}' ;;
  dispatch|reload|notify) echo ok ;;
  version) echo Hyprland ;;
esac
""")
        fake.chmod(0o755)
        self.env = Env(XDG_RUNTIME_DIR=str(d), SWAYSOCK=None, HYPRLAND_INSTANCE_SIGNATURE=None,
                       CAPSTAN_HYPRCTL=str(fake), CAPSTAN_COMPOSITOR=None)
        self.env.__enter__()

    def tearDown(self):
        self.env.__exit__()
        self.srv.close()
        self.t.cleanup()

    def test_hyprland_backend(self):
        b = cc.connect()
        self.assertEqual((b.name, b.sig), ("hyprland", "abc"))
        o = b.outputs()[0]
        self.assertEqual((o["scale"], o["logical_width"], o["logical_height"]), (1.6, 450, 800))
        self.assertTrue(b.dpms(False))
        w = cc.find_window(b, focused=True)
        self.assertTrue(b.hide(w["id"]))
        self.assertTrue(b.show(w["id"]))
        log = self.log.read_text().splitlines()
        self.assertIn('dispatch hl.dsp.dpms("off")', log)
        self.assertIn('dispatch hl.dsp.window.move({ workspace = "special:capstan-hidden", follow = false, '
                      'window = "address:0x55" })', log)
        self.assertIn('dispatch hl.dsp.window.move({ workspace = "1", follow = false, window = "address:0x55" })', log)

    def test_output_rescale_is_a_safe_noop(self):
        b = cc.connect()
        before = self.log.read_text() if self.log.exists() else ""
        self.assertTrue(b.output_rescale())
        after = self.log.read_text() if self.log.exists() else ""
        self.assertEqual(after, before)

    def test_forced_sway_finds_nothing(self):
        self.assertIsNone(cc.connect("sway"))


class Session(unittest.TestCase):
    def test_info_reads_the_choice(self):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "capstan-sway.service").touch()
            conf = Path(t, "compositor")
            conf.write_text("sway\n")
            with Env(XDG_RUNTIME_DIR=t, SWAYSOCK=None, HYPRLAND_INSTANCE_SIGNATURE=None):
                old = cc.UNIT_DIR, cc.SELECTED_CONF
                cc.UNIT_DIR, cc.SELECTED_CONF = t, str(conf)
                try:
                    self.assertEqual(cc.session_info(), {"selected": "sway", "running": None, "installed": ["sway"]})
                    if os.geteuid() != 0:
                        self.assertEqual(cc.session_set("hyprland"), 1)  # not installed here
                        self.assertEqual(cc.session_set("weston"), 2)
                finally:
                    cc.UNIT_DIR, cc.SELECTED_CONF = old


if __name__ == "__main__":
    unittest.main()
