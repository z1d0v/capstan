#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys dsp: DDR FSP1 while the M7 plays with the panel off (power.conf lowpower_ddr_fsp1), against a fake
sysfs under the test root and the fake MPD of test_dsp. Box only."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lowpower import LowPower  # noqa: E402
from test_dsp import cd  # noqa: E402


class DdrFsp(LowPower):
    flag = "yes"

    def setUp(self):
        super().setUp()
        r = Path(self.root)
        (r / "etc/capstan").mkdir(parents=True, exist_ok=True)
        (r / "etc/capstan/power.conf").write_text(f"[suspend]\nlowpower_ddr_fsp1 = {self.flag}\n")
        self.param = r / cd.DDR_DVFS_PARAM.lstrip("/")
        self.param.parent.mkdir(parents=True)
        self.param.write_text("")
        for n in (1, 2, 3):
            f = r / cd.CPU_ONLINE.format(n=n).lstrip("/")
            f.parent.mkdir(parents=True)
            f.write_text("1")
        self.t = 1000.0
        self.d.ddr.log = self.logs.append
        self.d.lp_playing = lambda: self.playing
        self.d.lp_buffer_full = lambda: True
        self.playing = True
        self.d.screen_off, self.d.screen_told = True, True

    def cpus(self):
        return [(Path(self.root) / cd.CPU_ONLINE.format(n=n).lstrip("/")).read_text() for n in (1, 2, 3)]

    def tick(self, dt):
        self.t += dt
        return self.d.ddr_maybe_lower(self.t)

    def test_lowers_after_settle_and_raises_on_screen_on(self):
        self.assertFalse(self.tick(0))
        self.assertFalse(self.tick(cd.DDR_FSP_CHECK_S))
        self.assertTrue(self.tick(cd.DDR_FSP_SETTLE_S))
        self.assertEqual(self.param.read_text(), "1")
        self.assertEqual(self.cpus(), ["0", "0", "0"])
        self.assertTrue((Path(self.root) / cd.DDR_FSP_STATE.lstrip("/")).exists())
        self.d.ddr_release("screen on")
        self.assertEqual(self.param.read_text(), "0")
        self.assertEqual(self.cpus(), ["1", "1", "1"])
        self.assertFalse(self.d.ddr.low)
        self.assertFalse((Path(self.root) / cd.DDR_FSP_STATE.lstrip("/")).exists())

    def test_state_file_is_written_before_the_cpus_go_offline(self):
        """0.6.0-7 review fix: a crash after cpu1..3 went offline must leave the state file for the next start."""
        if self.flag != "yes":
            self.skipTest("FSP1 off: nothing is lowered")
        state = Path(self.root) / cd.DDR_FSP_STATE.lstrip("/")
        seen = []
        real = self.d.ddr._write

        def spy(path, val):
            if "cpu" in path and val == "0":
                seen.append(state.exists())
            real(path, val)

        self.d.ddr._write = spy
        self.tick(0)
        self.assertTrue(self.tick(cd.DDR_FSP_SETTLE_S))
        self.assertEqual(seen, [True, True, True])

    def test_pause_raises(self):
        self.tick(0)
        self.tick(cd.DDR_FSP_SETTLE_S)
        self.assertTrue(self.d.ddr.low)
        self.playing = False
        self.assertFalse(self.tick(cd.DDR_FSP_CHECK_S))
        self.assertEqual(self.param.read_text(), "0")
        self.assertEqual(self.cpus(), ["1", "1", "1"])

    def test_crash_recovery(self):
        self.tick(0)
        self.tick(cd.DDR_FSP_SETTLE_S)
        d2 = cd.DdrFsp(self.root)          # a new daemon finds the state file
        self.assertTrue(d2.low)
        d2.raise_("start")
        self.assertEqual(self.cpus(), ["1", "1", "1"])
        self.assertEqual(self.param.read_text(), "0")

    def test_raise_with_cpus_back_online(self):
        self.tick(0)
        self.tick(cd.DDR_FSP_SETTLE_S)
        for n in (1, 2, 3):
            (Path(self.root) / cd.CPU_ONLINE.format(n=n).lstrip("/")).write_text("1")
        self.d.ddr_release("screen on")
        self.assertEqual(self.param.read_text(), "0")
        self.assertEqual(self.cpus(), ["1", "1", "1"])

    def test_no_module_does_nothing(self):
        self.param.unlink()
        self.tick(0)
        self.assertFalse(self.tick(cd.DDR_FSP_SETTLE_S))
        self.assertEqual(self.cpus(), ["1", "1", "1"])

    def test_release_invokes_callback_only_when_lowered(self):
        if self.flag != "yes":
            self.skipTest("FSP1 off: nothing is lowered")
        events = []
        self.d._on_ddr_release = events.append
        self.assertFalse(self.d.ddr_release("already-high"))
        self.assertEqual(events, [])
        self.tick(0)
        self.assertTrue(self.tick(cd.DDR_FSP_SETTLE_S))
        self.assertTrue(self.d.ddr_release("screen on"))
        self.assertEqual(events, ["screen on"])


class DdrFspOff(DdrFsp):
    flag = "no"

    def test_lowers_after_settle_and_raises_on_screen_on(self):
        self.tick(0)
        self.assertFalse(self.tick(cd.DDR_FSP_SETTLE_S))
        self.assertEqual(self.param.read_text(), "")
        self.assertEqual(self.cpus(), ["1", "1", "1"])

    test_pause_raises = test_crash_recovery = test_no_module_does_nothing = test_raise_with_cpus_back_online = None


if __name__ == "__main__":
    unittest.main()
