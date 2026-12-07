#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for capstan-sys battery current/power estimation and drain telemetry ring."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("capstan_sys_drain", str(PKG / "capstan-sys"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
cs = importlib.util.module_from_spec(_spec)
_loader.exec_module(cs)


class DrainTelemetryTests(unittest.TestCase):
    def test_rate_estimator_current_ma_math(self):
        r = cs.RateEstimator()
        self.assertIsNone(r.current_ma())
        r.update(0.0, 2_000_000, 3_000_000, "Discharging", False)
        self.assertIsNone(r.current_ma())
        # 60 s later, 2500 uAh used -> 2500/60 = 41.667 uAh/s = 150.0 mA discharge (-150.0 mA)
        r.update(60.0, 1_997_500, 3_000_000, "Discharging", False)
        self.assertEqual(r.current_ma(), -150.0)
        self.assertEqual(r.last_step, (60.0, -2500, -150.0))

    def test_drain_logger_time_weighted_summary_and_reset(self):
        dl = cs.DrainLogger(maxlen=10)
        # 60 s screen on at 300 mA (-5000 uAh), 180 s screen off at 100 mA (-5000 uAh)
        # Total: 10000 uAh over 240 s -> time-weighted avg = (10000 / 240) * 3.6 = 150.0 mA
        dl.record(1000.0, 60.0, -5000, 4000, 80, False, True)
        dl.record(1180.0, 180.0, -5000, 4000, 79, False, False)
        # Charging sample: 60 s at +600 mA (+10000 uAh)
        dl.record(1240.0, 60.0, +10000, 4100, 80, True, False)

        s = dl.summary(full_uah=3_000_000, kernel="6.18.0-capstan")
        self.assertTrue(s["ok"])
        self.assertEqual(s["kernel"], "6.18.0-capstan")
        self.assertEqual(s["samples"], 3)
        dis = s["discharging"]
        self.assertEqual(dis["samples"], 2)
        self.assertEqual(dis["duration_min"], 4.0)
        self.assertEqual(dis["mah"], 10.0)
        self.assertEqual(dis["avg_ma"], 150.0)
        self.assertEqual(dis["avg_mw"], 600.0)
        self.assertEqual(dis["pct_per_hour"], 5.0)
        self.assertEqual(dis["screen_on_avg_ma"], 300.0)
        self.assertEqual(dis["screen_off_avg_ma"], 100.0)

        chg = s["charging"]
        self.assertEqual(chg["samples"], 1)
        self.assertEqual(chg["avg_ma"], 600.0)

        dl.reset()
        self.assertEqual(dl.summary()["samples"], 0)

    def test_drain_logger_splits_m7_lowpower_vs_a53_screen_off(self):
        dl = cs.DrainLogger(maxlen=10)
        # 180 s screen off on A53 at 120 mA (-6000 uAh)
        dl.record(1000.0, 180.0, -6000, 4000, 80, False, False, lowpower=False)
        # 180 s screen off on Cortex-M7 LPA at 60 mA (-3000 uAh)
        dl.record(1180.0, 180.0, -3000, 4000, 79, False, False, lowpower=True)
        s = dl.summary(full_uah=3_000_000, kernel="6.18.0-capstan")
        dis = s["discharging"]
        self.assertEqual(dis["screen_off_avg_ma"], 90.0)
        self.assertEqual(dis["a53_screen_off_avg_ma"], 120.0)
        self.assertEqual(dis["lowpower_avg_ma"], 60.0)

    def test_snapshot_and_battery_drain_command(self):
        with tempfile.TemporaryDirectory() as t:
            bat = Path(t) / "bat"
            bat.mkdir()
            (bat / "capacity").write_text("80\n")
            (bat / "status").write_text("Discharging\n")
            (bat / "voltage_now").write_text("4000000\n")
            (bat / "charge_full").write_text("3000000\n")
            (bat / "charge_counter").write_text("2400000\n")

            saved = {}
            tnow = [100.0]
            for attr, val in (
                ("BATTERY_DIR", str(bat)),
                ("PSY_CLASS", str(Path(t) / "psy")),
                ("BACKLIGHT_DIR", str(Path(t) / "no_bl")),
                ("BACKLIGHT_CLASS", str(Path(t) / "no_bl_cls")),
                ("RUN_DIR", t),
                ("STATE_DIR", t),
                ("STATUS_FILE", os.path.join(t, "system.json")),
                ("TIMEOUT_FILE", os.path.join(t, "timeout")),
                ("TIMEOUT_ENABLED_FILE", os.path.join(t, "timeout_enabled")),
                ("IDLE_INHIBIT_FILE", os.path.join(t, "idle_inhibit")),
            ):
                saved[attr] = getattr(cs, attr)
                setattr(cs, attr, val)

            orig_mono = cs.time.monotonic
            cs.time.monotonic = lambda: tnow[0]
            try:
                s = cs.Sys()
                s.screen_on = lambda: False
                st1 = s.snapshot()
                self.assertNotIn("current_ma", st1)   # never in system.json: churn
                self.assertNotIn("power_mw", st1)

                tnow[0] = 160.0
                (bat / "charge_counter").write_text("2397500\n")
                st2 = s.snapshot()
                self.assertNotIn("current_ma", st2)

                drain = cs.handle_cmd(s, {"cmd": "battery", "op": "drain", "reset": False})
                self.assertTrue(drain["ok"])
                self.assertEqual(drain["discharging"]["avg_ma"], 150.0)
                self.assertEqual(drain["discharging"]["screen_off_avg_ma"], 150.0)
                self.assertEqual(drain["current_ma"], -150.0)
                self.assertEqual(drain["power_mw"], -600.0)

                cleared = cs.handle_cmd(s, {"cmd": "battery", "op": "drain", "reset": True})
                self.assertEqual(cleared["samples"], 0)
            finally:
                cs.time.monotonic = orig_mono
                for attr, val in saved.items():
                    setattr(cs, attr, val)

    def test_parse_argv_battery_drain(self):
        self.assertEqual(cs.parse_argv(["battery", "drain"])[:2],
                         ("client", {"cmd": "battery", "op": "drain", "reset": False}))
        self.assertEqual(cs.parse_argv(["battery", "drain", "reset"])[:2],
                         ("client", {"cmd": "battery", "op": "drain", "reset": True}))
        self.assertEqual(cs.parse_argv(["battery", "drain", "--reset"])[:2],
                         ("client", {"cmd": "battery", "op": "drain", "reset": True}))
        with self.assertRaises(ValueError):
            cs.parse_argv(["battery", "drain", "bogus"])


if __name__ == "__main__":
    unittest.main()
