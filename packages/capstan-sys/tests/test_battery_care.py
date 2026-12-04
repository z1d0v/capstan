#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys settings-hub backend (settings-pages.md section 9): G1 `battery care on|off|get` on the charger's
care_mode (persisted, default on, re-applied at start), G2 charge_full_uah / charge_uah in system.json, G3 system.json
rewritten right after each successful write verb. Fake sysfs; box only."""
from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CAPSTAN_SYS = Path(__file__).resolve().parents[1] / "capstan-sys"
loader = importlib.machinery.SourceFileLoader("capstan_sys_care", str(CAPSTAN_SYS))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

FAKE_INPUT = "#!/bin/sh\necho \"$1\" >> \"{log}\"\n[ \"$1\" = off ] && echo Off > \"{dpms}\"\nexit 0\n"
FAKE_SYSTEMCTL = "#!/bin/sh\necho 0\n"


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = self.t = Path(self._t.name)
        self.bl = t / "sys/class/backlight/pwm_backlight"
        self.bl.mkdir(parents=True)
        for k, v in (("max_brightness", "255"), ("brightness", "200"), ("bl_power", "0")):
            (self.bl / k).write_text(v + "\n")
        self.dpms = t / "sys/class/drm/card1-DSI-1/dpms"
        self.dpms.parent.mkdir(parents=True)
        self.dpms.write_text("On\n")
        self.bat = t / "sys/class/power_supply/battery"
        self.bat.mkdir(parents=True)
        for k, v in (("type", "Battery"), ("capacity", "81"), ("status", "Discharging"), ("voltage_now", "4012000"),
                     ("temp", "254"), ("charge_full", "1785000"), ("charge_counter", "1446000")):
            (self.bat / k).write_text(v + "\n")
        self.care = t / "sys/bus/i2c/devices/3-006b/care_mode"
        self.care.parent.mkdir(parents=True)
        self.care.write_text("0\n")                       # what the AM2 read on 16 Nov
        state, run, bindir = t / "var/lib/capstan", t / "run/capstan", t / "bin"
        for d in (state, run, bindir):
            d.mkdir(parents=True)
        fake_input = bindir / "capstan-input"
        fake_input.write_text(FAKE_INPUT.format(log=t / "input.calls", dpms=self.dpms))
        (bindir / "systemctl").write_text(FAKE_SYSTEMCTL)
        for f in (fake_input, bindir / "systemctl"):
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.status = run / "system.json"
        self.state = state
        patches = {
            "BACKLIGHT_DIR": str(self.bl), "BACKLIGHT_CLASS": str(self.bl.parent),
            "DRM_DPMS_GLOB": str(t / "sys/class/drm/card*-DSI-1/dpms"),
            "STATE_DIR": str(state), "RUN_DIR": str(run), "STATUS_FILE": str(self.status),
            "BRIGHT_FILE": str(state / "brightness"), "TIMEOUT_FILE": str(state / "screen_timeout"),
            "TIMEOUT_ENABLED_FILE": str(state / "screen_timeout_enabled"),
            "IDLE_INHIBIT_FILE": str(run / "idle-inhibit"), "DIM_LEVEL_FILE": str(state / "idle_dim"),
            "CARE_FILE": str(state / "battery_care"), "CARE_MODE_PATH": str(self.care),
            "CAPSTAN_INPUT": str(fake_input), "PSY_CLASS": str(t / "sys/class/power_supply"),
            "BATTERY_DIR": str(self.bat), "POWER_CONF": str(t / "power.conf"),
            "log": lambda *_a: None,
        }
        self.saved = {k: getattr(m, k) for k in patches}
        for k, v in patches.items():
            setattr(m, k, v)
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = f"{bindir}:{self.old_path}"
        self.s = m.Sys()
        self.s.save_brightness(200)

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(m, k, v)
        os.environ["PATH"] = self.old_path
        self._t.cleanup()

    def published(self):
        return json.loads(self.status.read_text())

    def cmd(self, **req):
        return m.handle_cmd(self.s, req)


class BatteryCare(Base):
    def test_default_is_on_and_applied_at_start(self):
        self.assertTrue(self.s.battery_care_wanted())
        self.assertTrue(self.s.apply_battery_care("start"))
        self.assertEqual(self.care.read_text().strip(), "1")
        self.assertFalse((self.state / "battery_care").exists(), "the default is not written as a user choice")
        self.assertFalse(self.s.apply_battery_care("start"), "no write when the charger already agrees")

    def test_stored_off_is_reapplied_at_start(self):
        self.cmd(cmd="battery", op="care", value="off")
        self.care.write_text("1\n")                      # e.g. a charger re-probe went back to its own default
        self.assertTrue(m.Sys().apply_battery_care("start"))
        self.assertEqual(self.care.read_text().strip(), "0")

    def test_on_off_persist_and_publish(self):
        st = self.cmd(cmd="battery", op="care", value="on")
        self.assertTrue(st["ok"])
        self.assertIs(st["battery_care"], True)
        self.assertEqual(self.care.read_text().strip(), "1")
        self.assertEqual((self.state / "battery_care").read_text(), "1\n")
        self.assertIs(self.published()["battery_care"], True)
        st = self.cmd(cmd="battery", op="care", value="off")
        self.assertIs(st["battery_care"], False)
        self.assertEqual(self.care.read_text().strip(), "0")
        self.assertEqual((self.state / "battery_care").read_text(), "0\n")
        self.assertIs(self.published()["battery_care"], False)
        self.assertFalse(m.Sys().battery_care_wanted())

    def test_get_reports_the_charger_not_the_wish(self):
        self.assertIs(self.cmd(cmd="battery", op="care", value="get")["battery_care"], False)

    def test_missing_node(self):
        self.care.unlink()
        self.assertIsNone(self.s.read_care_mode())
        self.assertFalse(self.s.apply_battery_care("start"))
        st = self.cmd(cmd="battery", op="care", value="on")
        self.assertFalse(st["ok"])
        self.assertIn("care_mode", st["error"])
        self.assertIsNone(st["battery_care"])
        self.assertFalse((self.state / "battery_care").exists(), "a failed write is not persisted")

    def test_failed_write_is_not_persisted(self):
        with mock.patch.object(m, "sysfs_write", side_effect=PermissionError(13, "denied")):
            st = self.cmd(cmd="battery", op="care", value="off")
        self.assertFalse(st["ok"])
        self.assertFalse((self.state / "battery_care").exists())
        self.assertTrue(self.s.battery_care_wanted())

    def test_bad_value(self):
        with self.assertRaises(ValueError):
            self.cmd(cmd="battery", op="care", value="maybe")
        with self.assertRaises(ValueError):
            self.cmd(cmd="battery", op="level")


class Argv(unittest.TestCase):
    def test_parse(self):
        for v in ("on", "off", "get"):
            self.assertEqual(m.parse_argv(["battery", "care", v])[:2],
                             ("battery", {"cmd": "battery", "op": "care", "value": v}))
        for bad in (["battery"], ["battery", "care"], ["battery", "care", "1"], ["battery", "x", "on"]):
            with self.assertRaises(ValueError):
                m.parse_argv(bad)

    def test_get_prints_on_off_unknown(self):
        for val, out in ((True, "on"), (False, "off"), (None, "unknown")):
            with mock.patch.object(m, "send_socket", return_value={"ok": True, "battery_care": val}), \
                    mock.patch.object(sys, "argv", ["capstan-sys", "battery", "care", "get"]), \
                    contextlib.redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(m.main(), 0)
            self.assertEqual(buf.getvalue().strip(), out)

    def test_error_prints_json_and_fails(self):
        with mock.patch.object(m, "send_socket", return_value={"ok": False, "error": "no care_mode"}), \
                mock.patch.object(sys, "argv", ["capstan-sys", "battery", "care", "on"]), \
                contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(m.main(), 1)
        self.assertIn("no care_mode", buf.getvalue())

    def test_help_lists_it(self):
        self.assertIn("battery care on|off|get", m.HELP)


class Capacity(Base):
    def test_published_at_top_level(self):
        st = self.cmd(cmd="status")
        self.assertEqual(st["charge_full_uah"], 1785000)
        self.assertEqual(st["charge_uah"], 1446000)
        d = self.published()
        self.assertEqual((d["charge_full_uah"], d["charge_uah"]), (1785000, 1446000))

    def test_counter_missing_falls_back_to_capacity(self):
        (self.bat / "charge_counter").unlink()
        st = self.cmd(cmd="status")
        self.assertEqual(st["charge_uah"], int(1785000 * 81 / 100))

    def test_no_gauge(self):
        for f in ("charge_full", "charge_counter"):
            (self.bat / f).unlink()
        st = self.cmd(cmd="status")
        self.assertIsNone(st["charge_full_uah"])
        self.assertIsNone(st["charge_uah"])


class StatusAfterWrites(Base):
    """Every successful write verb leaves system.json reflecting it before the reply goes out."""

    def setUp(self):
        super().setUp()
        self.status.write_text("{}\n")                     # stale: whatever the writes produce must replace it

    def fresh(self):
        d = self.published()
        self.assertIn("battery_pct", d, "system.json was not rewritten")
        self.status.write_text("{}\n")
        return d

    def test_brightness(self):
        self.cmd(cmd="brightness", op="set", value=120)
        self.assertEqual(self.fresh()["brightness"], 120)
        self.cmd(cmd="brightness", op="up")
        self.assertGreater(self.fresh()["brightness"], 120)

    def test_timeout(self):
        self.cmd(cmd="timeout", op="set", value=45)
        self.assertEqual(self.fresh()["screen_timeout_s"], 45)
        self.cmd(cmd="timeout", op="disable")
        self.assertIs(self.fresh()["screen_timeout_enabled"], False)

    def test_display(self):
        self.cmd(cmd="display", op="idle-dim", value=40)
        self.fresh()
        self.cmd(cmd="display", op="mode", value="dim")
        self.fresh()
        self.cmd(cmd="display", op="mode", value="off")
        self.fresh()

    def test_battery_care(self):
        self.cmd(cmd="battery", op="care", value="on")
        self.assertIs(self.fresh()["battery_care"], True)


if __name__ == "__main__":
    unittest.main()
