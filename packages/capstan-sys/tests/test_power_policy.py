#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys auto-suspend policy (/etc/capstan/power.conf): config parsing, the pure decision, and the Idle
state machine calling systemctl suspend only when every condition holds. Box only, nothing is suspended."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_sys_pp", str(PKG / "capstan-sys"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

ON = {"auto_suspend_min": 10, "when_plugged": False}
DEFAULTS = {"auto_suspend_min": 0, "when_plugged": False, "while_lowpower_s": 0, "wifi_off_in_suspend": True,
            "sleep_mode": "deep", "lowpower_sleep": "s2idle", "lowpower_resleep_s": 5,
            "pause_sleep_s": 0, "pause_sleep_wifi_kbps": 8}


class Conf(unittest.TestCase):
    def write(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
        f.write(text)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def test_shipped_file_defaults(self):
        self.assertEqual(
            m.load_power_conf(str(PKG / "power.conf")),
            {**DEFAULTS, "pause_sleep_s": 30, "auto_suspend_min": 10, "while_lowpower_s": 20},
        )

    def test_missing_file_is_off(self):
        self.assertEqual(m.load_power_conf("/nonexistent/power.conf")["auto_suspend_min"], 0)

    def test_values_and_clamp(self):
        self.assertEqual(m.load_power_conf(self.write("[suspend]\nauto_suspend_min = 15\nwhen_plugged = yes\n")),
                         {**DEFAULTS, "auto_suspend_min": 15, "when_plugged": True})
        self.assertEqual(m.load_power_conf(self.write("[suspend]\nauto_suspend_min = -3\n"))["auto_suspend_min"], 0)
        self.assertEqual(m.load_power_conf(self.write("[suspend]\nauto_suspend_min = 99999\n"))["auto_suspend_min"],
                         24 * 60)

    def test_broken_values_turn_it_off(self):
        with mock.patch.object(m, "log"):
            self.assertEqual(m.load_power_conf(self.write("[suspend]\nauto_suspend_min = soon\n"))["auto_suspend_min"],
                             0)
            self.assertEqual(m.load_power_conf(self.write("not ini at all\n"))["auto_suspend_min"], 0)


class Decision(unittest.TestCase):
    def due(self, cfg=ON, now=1000.0, off_since=0.0, mpd="pause", plugged=False, inhibited=False):
        return m.auto_suspend_due(cfg, now, off_since, mpd, plugged, inhibited)[0]

    def test_all_conditions_met(self):
        self.assertTrue(self.due())
        self.assertTrue(self.due(mpd="stop"))

    def test_each_condition_blocks(self):
        self.assertFalse(self.due(cfg={"auto_suspend_min": 0}))
        self.assertFalse(self.due(off_since=None))            # screen on
        self.assertFalse(self.due(now=599.0))                 # 9 min 59 s
        self.assertFalse(self.due(mpd="play"))                # never while playing
        self.assertFalse(self.due(mpd=None))                  # MPD unknown: don't
        self.assertFalse(self.due(plugged=True))              # USB power (and usb0 SSH)
        self.assertFalse(self.due(inhibited=True))

    def test_when_plugged(self):
        self.assertTrue(self.due(cfg={"auto_suspend_min": 10, "when_plugged": True}, plugged=True))


class LowPowerDecision(unittest.TestCase):
    """Playing on the Cortex-M7 low-power output: [suspend] while_lowpower_s instead of auto_suspend_min."""
    LP = {"auto_suspend_min": 0, "when_plugged": False, "while_lowpower_s": 20}

    def due(self, cfg=LP, now=1000.0, off_since=970.0, mpd="play", plugged=False, inhibited=False, lp=True):
        return m.auto_suspend_due(cfg, now, off_since, mpd, plugged, inhibited, lp_playing=lp)[0]

    def test_suspends_while_playing_on_lp(self):
        self.assertTrue(self.due())

    def test_each_condition_blocks(self):
        self.assertFalse(self.due(cfg={**self.LP, "while_lowpower_s": 0, "wifi_off_in_suspend": True}))   # default: off
        self.assertFalse(self.due(lp=False))           # playing on bitperfect: never
        self.assertFalse(self.due(off_since=None))
        self.assertFalse(self.due(now=989.0))          # 19 s
        self.assertFalse(self.due(plugged=True))
        self.assertFalse(self.due(inhibited=True))
        # External player (e.g. capstan-stream) blocks LP suspend too.
        self.assertFalse(m.auto_suspend_due(self.LP, 1000.0, 970.0, "play", False, False,
                                            lp_playing=True, ext_playing=("capstan-stream",))[0])

    def test_initial_lp_suspend_waits_for_buffer_fill_up_to_cap(self):
        # Just past while_lowpower_s (20 s) with lp_full=False: wait for MPD to top up the M7 ring.
        due, why = m.auto_suspend_due(self.LP, 995.0, 970.0, "play", False, False, lp_playing=True, lp_full=False)
        self.assertFalse(due)
        self.assertIn("buffer", why)
        # Once lp_full=True: suspend immediately.
        due, _ = m.auto_suspend_due(self.LP, 995.0, 970.0, "play", False, False, lp_playing=True, lp_full=True)
        self.assertTrue(due)
        # After secs + LP_RESLEEP_MAX_S cap (e.g. short last track): suspend anyway.
        due, _ = m.auto_suspend_due(self.LP, 970.0 + 20.0 + m.LP_RESLEEP_MAX_S, 970.0, "play", False, False,
                                    lp_playing=True, lp_full=False)
        self.assertTrue(due)

    def test_paused_on_lp_uses_the_normal_policy(self):
        self.assertFalse(self.due(mpd="pause"))                                       # auto_suspend_min 0
        self.assertTrue(self.due(cfg={**self.LP, "auto_suspend_min": 10}, mpd="pause", off_since=0.0))

    def test_conf_and_check_interval(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
        f.write("[suspend]\nwhile_lowpower_s = 99999\n")
        f.close()
        self.addCleanup(Path(f.name).unlink)
        self.assertEqual(m.load_power_conf(f.name)["while_lowpower_s"], 3600)
        self.assertEqual(m.suspend_check_interval({"while_lowpower_s": 0, "wifi_off_in_suspend": True}),
                         m.AUTO_SUSPEND_CHECK_S)
        self.assertEqual(m.suspend_check_interval({"while_lowpower_s": 10}), 5.0)
        self.assertEqual(m.suspend_check_interval({"while_lowpower_s": 1}), 1.0)


class SleepModes(unittest.TestCase):
    """mem_sleep per mode, the M7 refill wake and the quick sleep after it."""
    LP = {"auto_suspend_min": 0, "when_plugged": False, "while_lowpower_s": 20, "lowpower_resleep_s": 5}

    def tmp(self, text):
        f = tempfile.NamedTemporaryFile("w", delete=False)
        f.write(text)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def test_conf_modes(self):
        cfg = m.load_power_conf(self.tmp("[suspend]\nlowpower_sleep = deep\nsleep_mode = S2IDLE\n"
                                         "lowpower_resleep_s = 9999\n"))
        self.assertEqual((cfg["lowpower_sleep"], cfg["sleep_mode"], cfg["lowpower_resleep_s"]), ("deep", "s2idle", 600))
        with mock.patch.object(m, "log"):
            cfg = m.load_power_conf(self.tmp("[suspend]\nlowpower_sleep = hibernate\nlowpower_resleep_s = x\n"))
        self.assertEqual((cfg["lowpower_sleep"], cfg["lowpower_resleep_s"]), ("s2idle", 5))

    def test_set_mem_sleep(self):
        f = self.tmp("s2idle [deep]\n")
        with mock.patch.object(m, "log"):
            self.assertTrue(m.set_mem_sleep("s2idle", f))
            self.assertEqual(Path(f).read_text(), "s2idle\n")     # sysfs then reads "[s2idle] deep"
            Path(f).write_text("[s2idle] deep\n")
            self.assertTrue(m.set_mem_sleep("s2idle", f))          # already selected: no write
            self.assertEqual(Path(f).read_text(), "[s2idle] deep\n")
            self.assertFalse(m.set_mem_sleep("deep", self.tmp("[s2idle]\n")))   # not offered

    def test_wake_was_m7(self):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        (Path(d) / "24").mkdir()
        (Path(d) / "24" / "actions").write_text("30aa0000.mailbox\n")
        irq = self.tmp("24\n")
        self.assertTrue(m.wake_was_m7(irq, d, "/nonexistent"))
        self.assertFalse(m.wake_was_user_input(irq, d, "/nonexistent"))
        (Path(d) / "24" / "actions").write_text("snvs-powerkey\n")
        self.assertFalse(m.wake_was_m7(irq, d, "/nonexistent"))

    def due(self, now, lp_full, resleep=100.0, off_since=0.0, mpd="play", lp=True):
        return m.auto_suspend_due(self.LP, now, off_since, mpd, False, False, lp_playing=lp, resleep_since=resleep,
                                  lp_full=lp_full)[0]

    def test_resleep_after_refill(self):
        self.assertFalse(self.due(103.0, True))           # settling (5 s)
        self.assertTrue(self.due(105.0, True))            # refilled: sleep again, no 20 s screen-off wait
        self.assertFalse(self.due(120.0, False))          # not refilled yet
        self.assertFalse(self.due(120.0, None))
        self.assertTrue(self.due(100.0 + m.LP_RESLEEP_MAX_S, False))    # cap
        self.assertFalse(self.due(110.0, True, off_since=None))         # screen on
        self.assertFalse(self.due(110.0, True, mpd="pause"))            # paused: normal policy (off here)

    def test_check_interval_while_resleep(self):
        self.assertEqual(m.suspend_check_interval({"while_lowpower_s": 600}, resleep=True), 1.0)


class IdleMachine(unittest.TestCase):
    """Idle.tick with the panel off: tracks when it went off and checks the policy at most every 30 s."""

    def make(self, mpd="pause", plugged=False, cfg=ON):
        s = mock.Mock()
        s.screen_on.return_value = True
        s.plugged.return_value = plugged
        s.timeout_enabled.return_value = True
        s.timeout_s = 30
        with mock.patch.object(m.Idle, "open_devices"):
            idle = m.Idle(s)
        idle.mpd_state = lambda: mpd
        self.patches = [mock.patch.object(m, "load_power_conf", return_value=cfg), mock.patch.object(m, "log"),
                        mock.patch.object(m.os.path, "exists", return_value=False)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        return idle, s

    def run_off(self, idle, s, minutes):
        s.screen_on.return_value = False
        calls = []
        with mock.patch.object(m.subprocess, "run", side_effect=lambda a, **k: calls.append(a)), \
                mock.patch.object(m.time, "monotonic") as mono:
            for t in range(0, int(minutes * 60) + 1, 5):
                mono.return_value = 5000.0 + t
                idle.tick()
        return calls

    def test_suspends_once_after_the_idle_period(self):
        idle, s = self.make()
        calls = self.run_off(idle, s, 10.6)
        self.assertEqual(calls, [["systemctl", "suspend"]])

    def test_not_while_playing_or_plugged_or_disabled(self):
        for kw in ({"mpd": "play"}, {"plugged": True}, {"cfg": {"auto_suspend_min": 0, "when_plugged": False}}):
            with self.subTest(**{k: str(v) for k, v in kw.items()}):
                idle, s = self.make(**kw)
                self.assertEqual(self.run_off(idle, s, 30), [])

    def test_lowpower_suspend_while_playing(self):
        idle, s = self.make(mpd="play", cfg={"auto_suspend_min": 0, "when_plugged": False, "while_lowpower_s": 20})
        s.dsp.lp_playing.return_value = True
        calls = self.run_off(idle, s, 0.5)
        self.assertEqual(calls, [["systemctl", "suspend"]])

    def test_lowpower_suspend_not_on_bitperfect(self):
        idle, s = self.make(mpd="play", cfg={"auto_suspend_min": 0, "when_plugged": False, "while_lowpower_s": 20})
        s.dsp.lp_playing.return_value = False
        self.assertEqual(self.run_off(idle, s, 2), [])

    def test_screen_transitions_tell_the_dsp(self):
        idle, s = self.make()
        with mock.patch.object(m.Idle, "tell_dsp") as tell:
            self.run_off(idle, s, 0.1)
            s.screen_on.return_value = True
            with mock.patch.object(m.time, "monotonic", return_value=9000.0):
                idle.tick()
        self.assertEqual([c.args for c in tell.call_args_list], [(True,), (False,)])

    def test_screen_on_resets_the_clock(self):
        idle, s = self.make()
        self.assertEqual(self.run_off(idle, s, 6), [])
        s.screen_on.return_value = True
        with mock.patch.object(m.time, "monotonic", return_value=9000.0):
            idle.tick()
        self.assertIsNone(idle.off_since)
        self.assertEqual(self.run_off(idle, s, 6), [])  # 6 + 6 min, but not in one stretch


if __name__ == "__main__":
    unittest.main()
