#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys display verbs against a fake sysfs (backlight, DSI-1 DPMS) and a fake capstan-input. Box only."""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

CAPSTAN_SYS = Path(__file__).resolve().parents[1] / "capstan-sys"
loader = importlib.machinery.SourceFileLoader("capstan_sys", str(CAPSTAN_SYS))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

FAKE_INPUT = """#!/bin/sh
# Fake capstan-input: records calls; "on" skips the dispatch when the panel is already on, like the real one.
echo "$1" >> "{log}"
case $1 in
  on)  [ "$(cat "{dpms}")" = On ] || echo On > "{dpms}" ;;
  off) echo Off > "{dpms}" ;;
esac
"""
FAKE_SYSTEMCTL = "#!/bin/sh\necho 0\n"  # MainPID 0: no capstan-input service, so the CLI fallback is used


class FakeSysfs(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = self.t = Path(self._t.name)
        self.bl = t / "sys/class/backlight/pwm_backlight"
        self.bl.mkdir(parents=True)
        (self.bl / "max_brightness").write_text("255\n")
        (self.bl / "brightness").write_text("200\n")
        (self.bl / "bl_power").write_text("0\n")
        self.dpms = t / "sys/class/drm/card1-DSI-1/dpms"
        self.dpms.parent.mkdir(parents=True)
        self.dpms.write_text("On\n")
        state, run, bindir = t / "var/lib/capstan", t / "run/capstan", t / "bin"
        for d in (state, run, bindir):
            d.mkdir(parents=True)
        self.calls = t / "input.calls"
        fake_input = bindir / "capstan-input"
        fake_input.write_text(FAKE_INPUT.format(log=self.calls, dpms=self.dpms))
        (bindir / "systemctl").write_text(FAKE_SYSTEMCTL)
        for f in (fake_input, bindir / "systemctl"):
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.patches = {
            "BACKLIGHT_DIR": str(self.bl), "BACKLIGHT_CLASS": str(self.bl.parent),
            "DRM_DPMS_GLOB": str(t / "sys/class/drm/card*-DSI-1/dpms"),
            "STATE_DIR": str(state), "RUN_DIR": str(run), "STATUS_FILE": str(run / "system.json"),
            "BRIGHT_FILE": str(state / "brightness"), "TIMEOUT_FILE": str(state / "screen_timeout"),
            "TIMEOUT_ENABLED_FILE": str(state / "screen_timeout_enabled"),
            "IDLE_INHIBIT_FILE": str(run / "idle-inhibit"), "DIM_LEVEL_FILE": str(state / "idle_dim"),
            "DIM_BEFORE_FILE": str(state / "idle_dim_before"),
            "CAPSTAN_INPUT": str(fake_input), "PSY_CLASS": str(t / "sys/class/power_supply"),
            "BATTERY_DIR": str(t / "sys/class/power_supply/battery"),
        }
        self.patches["log"] = lambda *_a: None  # keep the test output clean
        self.saved = {k: getattr(m, k) for k in self.patches}
        for k, v in self.patches.items():
            setattr(m, k, v)
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{bindir}:{self.old_path}"
        self.state = state
        self.s = m.Sys()
        self.s.save_brightness(200)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(m, k, v)
        os.environ["PATH"] = self.old_path
        self._t.cleanup()

    def brightness(self) -> int:
        return int((self.bl / "brightness").read_text())

    def input_calls(self) -> list[str]:
        return self.calls.read_text().split() if self.calls.exists() else []

    def cmd(self, *argv: str) -> dict:
        kind, req, _ = m.parse_argv(list(argv))
        self.assertEqual(kind, "display")
        return m.handle_cmd(self.s, req)


class IdleDim(FakeSysfs):
    def test_default_and_saved_level(self):
        self.assertEqual(self.s.load_dim_level(), m.DIM_LEVEL_DEFAULT)
        self.assertEqual(self.cmd("display", "idle-dim", "40")["dim_level"], 40)
        self.assertEqual((self.state / "idle_dim").read_text(), "40\n")
        self.assertEqual(m.Sys().load_dim_level(), 40)

    def test_clamped_to_brightness_floor(self):
        # floor = ceil(5% of 255) = 13: a 1% dim level still leaves the panel lit
        self.assertEqual(self.cmd("display", "idle-dim", "1")["dim_level"], 1)
        self.cmd("display", "mode", "dim")
        self.assertEqual(self.brightness(), self.s.brightness_floor())

    def test_zero_means_no_dimming(self):
        # The UI contract: idle-dim 0 = no dim stage; `mode dim` is then the normal DPMS off.
        self.cmd("display", "idle-dim", "0")
        st = self.cmd("display", "mode", "dim")
        self.assertEqual(st["mode"], "off")
        self.assertEqual(self.dpms.read_text().strip(), "Off")
        self.assertEqual(self.brightness(), 200)     # backlight value untouched
        idle = m.Idle(self.s)
        self.s.idle = idle
        self.dpms.write_text("On\n")
        idle.dim()
        self.assertFalse(idle.dimmed)
        self.assertEqual(self.brightness(), 200)

    def test_ui_playback_sequence(self):
        # idle-dim 10 while playing, dim on idle, active on touch, off at track end
        self.s.idle = m.Idle(self.s)
        self.cmd("display", "idle-dim", "10")
        self.assertEqual(self.cmd("display", "mode", "dim")["mode"], "dim")
        self.assertEqual(self.brightness(), 20)      # 10% of 200
        self.assertEqual(self.cmd("display", "mode", "active")["mode"], "active")
        self.assertEqual(self.brightness(), 200)
        self.assertEqual(self.cmd("display", "mode", "off")["mode"], "off")
        self.assertNotIn("on", self.input_calls())

    def test_matches_previous_default(self):
        self.s.write_brightness(77)  # 30% of the user's level, as the idle dim always did: 77 -> 23
        self.cmd("display", "mode", "dim")
        self.assertEqual(self.brightness(), 23)

    def test_rejects_out_of_range(self):
        for bad in ("-1", "101"):
            with self.assertRaises(ValueError):
                m.parse_argv(["display", "idle-dim", bad])
        with self.assertRaises(ValueError):
            m.handle_cmd(self.s, {"cmd": "display", "op": "idle-dim", "value": 150})


class Modes(FakeSysfs):
    def test_dim_then_active_restores(self):
        self.cmd("display", "idle-dim", "50")
        st = self.cmd("display", "mode", "dim")
        self.assertEqual(self.brightness(), 100)      # 50% of the user's 200
        self.assertEqual((st["mode"], st["level"], st["dim_level"]), ("dim", 39, 50))
        self.assertEqual(int((self.state / "brightness").read_text()), 200)  # the user's level is kept
        st = self.cmd("display", "mode", "active")
        self.assertEqual(self.brightness(), 200)
        self.assertEqual(st["mode"], "active")

    def test_dim_never_brightens(self):
        self.s.write_brightness(13)
        self.cmd("display", "idle-dim", "100")
        self.cmd("display", "mode", "dim")
        self.assertEqual(self.brightness(), 13)
        self.cmd("display", "idle-dim", "50")
        self.cmd("display", "mode", "dim")
        self.assertEqual(self.brightness(), 13)

    def test_idempotent(self):
        for mode in ("dim", "dim", "active", "active", "off", "off"):
            before = self.input_calls()
            st = self.cmd("display", "mode", mode)
            self.assertEqual(st["mode"], mode)
            if mode == "off" and before.count("off"):
                self.assertEqual(self.input_calls(), before, "second off must not ask again")
        self.assertEqual(self.input_calls().count("off"), 1)

    def test_active_while_on_never_sends_dpms_on(self):
        self.cmd("display", "mode", "active")
        self.cmd("display", "mode", "dim")
        self.cmd("display", "mode", "active")
        self.assertNotIn("on", self.input_calls())
        self.assertEqual(self.dpms.read_text().strip(), "On")

    def test_off_then_active_turns_on_with_saved_brightness(self):
        self.cmd("display", "mode", "off")
        self.assertEqual(self.dpms.read_text().strip(), "Off")
        self.assertEqual(self.cmd("display", "status")["mode"], "off")
        st = self.cmd("display", "mode", "active")
        self.assertEqual(self.input_calls(), ["off", "on"])
        self.assertEqual((st["mode"], self.brightness()), ("active", 200))

    def test_with_idle_daemon_state(self):
        idle = m.Idle(self.s)
        self.s.idle = idle
        self.cmd("display", "mode", "dim")
        self.assertTrue(idle.dimmed and idle.manual)
        self.assertEqual(idle.saved, 200)
        # the idle timer being off must not undo an explicit dim; input does
        m.atomic_write(m.TIMEOUT_ENABLED_FILE, "0\n")
        idle.tick()
        self.assertEqual(self.brightness(), self.s.dim_target(200))
        idle.activity("touch")
        self.assertEqual(self.brightness(), 200)
        self.assertFalse(idle.dimmed)


class StatusOutput(FakeSysfs):
    def test_status_json_keys(self):
        _, req, _ = m.parse_argv(["display", "status"])
        out = io.StringIO()
        m.send_socket, real = (lambda *_a, **_k: (_ for _ in ()).throw(OSError("no daemon"))), m.send_socket
        geteuid, os.geteuid = os.geteuid, lambda: 0
        try:
            with contextlib.redirect_stdout(out):
                rc = m.client_or_direct(req, print_keys=m.DISPLAY_KEYS)
        finally:
            m.send_socket, os.geteuid = real, geteuid
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue()), {"mode": "active", "level": 78, "dim_level": 30,
                                                     "dim_before_s": 15})

    def test_parse_errors(self):
        for argv in (["display"], ["display", "mode"], ["display", "mode", "bright"], ["display", "idle-dim"]):
            with self.assertRaises(ValueError):
                m.parse_argv(argv)


class DimBefore(FakeSysfs):
    """SH-23 item 7: the dim stage before the screen timeout is a setting (default 15 s, was a fixed 10 s), and
    the fresh-install timeout is 60 s (one of Settings' choices)."""

    def test_defaults(self):
        self.assertEqual(m.TIMEOUT_DEFAULT, 60)
        self.assertEqual(self.s.load_timeout(), 60)
        self.assertEqual(self.s.load_dim_before(), 15)

    def test_set_persist_and_clamp(self):
        self.assertEqual(self.cmd("display", "idle-dim-before", "20")["dim_before_s"], 20)
        self.assertEqual((self.state / "idle_dim_before").read_text(), "20\n")
        self.assertEqual(m.Sys().load_dim_before(), 20)
        (self.state / "idle_dim_before").write_text("9999\n")
        self.assertEqual(self.s.load_dim_before(), m.DIM_BEFORE_MAX)
        for argv in (["display", "idle-dim-before"], ["display", "idle-dim-before", "-1"],
                     ["display", "idle-dim-before", "301"]):
            with self.assertRaises(ValueError):
                m.parse_argv(argv)

    def dim_time(self, timeout, before):
        """Seconds of idle at which Idle.tick dims, for a timeout and a dim-before setting."""
        from unittest import mock
        self.s.save_dim_before(before)
        self.s.timeout_s = timeout
        with mock.patch.object(m.Idle, "open_devices"):
            idle = m.Idle(self.s)
        dims = []
        idle.dim = lambda: dims.append(True)
        idle.request_off = lambda: None
        with mock.patch.object(m.Idle, "active", return_value=True), mock.patch.object(m.time, "monotonic") as mono:
            for tenth in range(0, timeout * 10):
                mono.return_value = 1000.0 + tenth / 10.0
                if tenth == 0:
                    idle.last = 1000.0
                    idle._dim_before = None
                idle.tick()
                if dims:
                    return tenth / 10.0
        return None

    def test_dim_stage_timing(self):
        self.assertEqual(self.dim_time(60, 15), 45.0)
        self.assertEqual(self.dim_time(20, 15), 10.0)     # at most half the timeout
        self.assertIsNone(self.dim_time(30, 0))           # 0: no dim stage, straight to off


if __name__ == "__main__":
    unittest.main()
