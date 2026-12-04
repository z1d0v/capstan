#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Screen-off power hook (0.1.0-7): screen off sets schedutil rate_limit_us to 500 ms and saves the old value,
screen on restores it, repeated calls with the same state do nothing, /run/capstan/screen follows. Fake sysfs."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_input_screen_power", str(PKG / "capstan-input"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class ScreenPower(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = Path(self._t.name)
        self.rl, self.save, self.state = t / "rate_limit_us", t / "rl.orig", t / "screen"
        self.rl.write_text("297\n")
        for p in (mock.patch.object(m, "SCHED_RL", str(self.rl)), mock.patch.object(m, "SCHED_RL_SAVE", str(self.save)),
                  mock.patch.object(m, "SCREEN_STATE_FILE", str(self.state)),
                  mock.patch.object(m, "_screen_power_state", None),
                  mock.patch.object(m.os, "makedirs"), mock.patch.object(m, "log")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._t.cleanup)

    def test_off_on_round_trip(self):
        m.screen_power_hook(False)
        self.assertEqual(self.rl.read_text().strip(), "500000")
        self.assertEqual(self.save.read_text().strip(), "297")
        self.assertEqual(self.state.read_text().strip(), "off")
        m.screen_power_hook(True)
        self.assertEqual(self.rl.read_text().strip(), "297")
        self.assertEqual(self.state.read_text().strip(), "on")

    def test_same_state_is_a_no_op(self):
        m.screen_power_hook(False)
        self.rl.write_text("1234\n")
        m.screen_power_hook(False)
        self.assertEqual(self.rl.read_text().strip(), "1234")

    def test_restart_while_off_keeps_the_saved_value(self):
        self.rl.write_text("500000\n")
        self.save.write_text("297\n")
        m.screen_power_hook(False)
        self.assertEqual(self.save.read_text().strip(), "297")
        m.screen_power_hook(True)
        self.assertEqual(self.rl.read_text().strip(), "297")

    def test_missing_sysfs_is_logged_not_raised(self):
        self.rl.unlink()
        m.screen_power_hook(False)
        self.assertEqual(self.state.read_text().strip(), "off")


if __name__ == "__main__":
    unittest.main()
