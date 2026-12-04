#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-input 0.1.0-10: with the panel off the housekeeping tick is 10 s and asks sway nothing; a panel lit by
someone else is still noticed through sysfs on that tick. Source checks (the loop needs evdev and netlink)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

CAPSTAN_INPUT = Path(__file__).resolve().parents[1] / "capstan-input"
SRC = CAPSTAN_INPUT.read_text()
loader = importlib.machinery.SourceFileLoader("capstan_input_tick", str(CAPSTAN_INPUT))
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)


class ScreenOffTick(unittest.TestCase):
    def test_values(self):
        self.assertEqual(mod.TICK_S, 2.0)
        self.assertEqual(mod.TICK_SCREEN_OFF_S, 10.0)

    def test_off_tick_does_no_compositor_work_but_watches_sysfs(self):
        tick = SRC.split("if now - last_tick >= tick_s:", 1)[1].split("if any(d.fd is None", 1)[0]
        on_branch, off_branch = tick.split("elif screen_is_on():", 1)
        self.assertIn("if self.screen_on:", on_branch)
        self.assertIn("self.refresh_touch_geometry()", on_branch)
        self.assertIn("self.sync_screen()", off_branch)
        self.assertLess(off_branch.index("self.sync_screen()"), off_branch.index("self.refresh_touch_geometry()"))

    def test_slow_tick_only_with_events_covered(self):
        self.assertIn("TICK_SCREEN_OFF_S if (not self.screen_on and self.nl and all_devs_open) else TICK_S", SRC)


if __name__ == "__main__":
    unittest.main()
