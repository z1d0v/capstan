#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys 0.5.0-1: bounded wait for the backlight class device at daemon start (boot race). Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path

CAPSTAN_SYS = Path(__file__).resolve().parents[1] / "capstan-sys"
loader = importlib.machinery.SourceFileLoader("capstan_sys_blwait", str(CAPSTAN_SYS))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = 0
        self.on_sleep = None

    def clock(self):
        return self.t

    def sleep(self, s):
        self.sleeps += 1
        self.t += s
        if self.on_sleep:
            self.on_sleep(self)


class WaitBacklight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cls = Path(self.tmp.name) / "class" / "backlight"
        self.saved = (m.BACKLIGHT_CLASS, m.BACKLIGHT_DIR)
        m.BACKLIGHT_CLASS = str(self.cls)
        m.BACKLIGHT_DIR = str(self.cls / "pwm_backlight")

    def tearDown(self):
        m.BACKLIGHT_CLASS, m.BACKLIGHT_DIR = self.saved
        self.tmp.cleanup()

    def make(self, name="backlight", brightness=True):
        d = self.cls / name
        d.mkdir(parents=True, exist_ok=True)
        if brightness:
            (d / "brightness").write_text("178\n")
        return str(d)

    def test_present_returns_at_once(self):
        want = self.make()
        c = FakeClock()
        self.assertEqual(m.wait_backlight(3.0, 0.1, sleep=c.sleep, clock=c.clock), want)
        self.assertEqual(c.sleeps, 0)

    def test_appears_late(self):
        c = FakeClock()
        box = {}

        def appear(cl):
            if cl.t >= 0.75 and "d" not in box:
                box["d"] = self.make()
        c.on_sleep = appear
        got = m.wait_backlight(3.0, 0.1, sleep=c.sleep, clock=c.clock)
        self.assertEqual(got, box["d"])
        self.assertLess(c.t, 1.0)

    def test_class_dir_before_brightness_file(self):
        c = FakeClock()
        d = self.make(brightness=False)

        def fill(cl):
            if cl.t >= 0.3:
                Path(d, "brightness").write_text("1\n")
        c.on_sleep = fill
        self.assertEqual(m.wait_backlight(3.0, 0.1, sleep=c.sleep, clock=c.clock), d)
        self.assertLess(c.t, 0.5)

    def test_bounded_when_never_appears(self):
        c = FakeClock()
        self.assertIsNone(m.wait_backlight(3.0, 0.1, sleep=c.sleep, clock=c.clock))
        self.assertGreaterEqual(c.t, 3.0)
        self.assertLess(c.t, 3.2)

    def test_prefers_pwm_backlight(self):
        self.make("aaa")
        want = self.make("pwm_backlight")
        c = FakeClock()
        self.assertEqual(m.wait_backlight(3.0, 0.1, sleep=c.sleep, clock=c.clock), want)

    def test_default_bound_is_about_three_seconds(self):
        self.assertLessEqual(m.BACKLIGHT_WAIT_S, 3.0)
        self.assertGreater(m.BACKLIGHT_WAIT_S, 0.5)

    def test_unit_has_no_backlight_dependency(self):
        unit = (CAPSTAN_SYS.parent / "capstan-sys.service").read_text()
        self.assertNotIn("backlight", unit.lower())


if __name__ == "__main__":
    unittest.main()
