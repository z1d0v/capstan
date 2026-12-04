#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys Wi-Fi off for suspend (power.conf [suspend] wifi_off_in_suspend): the radio's suspend/resume
switch, the daemon's flag and logind delay inhibitor, and the Idle hooks. Box only, nothing is suspended."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tests"))
import capstan_radio as cr  # noqa: E402
from test_radio import FakeDevice  # noqa: E402

loader = importlib.machinery.SourceFileLoader("capstan_sys_ws", str(HERE / "capstan-sys"))
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(m)


class RadioSuspendResume(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dev = FakeDevice(self.tmp)
        self.r = cr.Radio(root=self.tmp, run=self.dev.run, sleep=lambda s: self.dev.sync_bus())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_off_for_suspend_keeps_the_saved_choice_and_cuts_power(self):
        self.assertTrue(self.r.handle("wifi", "on")["ok"])
        self.assertTrue(self.r.suspend_wifi())
        self.dev.sync_bus()
        self.assertTrue(self.r.enabled("wifi"))            # still "on" for the next boot / resume
        self.assertFalse(self.r.wlan_loaded())
        self.assertIn(["modprobe", "-r", "wlan"], self.dev.calls)
        self.assertIn(["systemctl", "stop", "iwd.service"], self.dev.calls)
        self.assertFalse(self.r.sdio_bound())
        self.assertEqual(self.r.wlan_en(), "disabled")

    def test_off_for_suspend_when_wifi_is_off_does_nothing(self):
        self.assertFalse(self.r.suspend_wifi())
        self.assertNotIn(["modprobe", "-r", "wlan"], self.dev.calls)

    def test_resume_reloads_networkd_every_time(self):
        self.r.handle("wifi", "on")
        self.r.suspend_wifi()
        before = self.dev.calls.count(["networkctl", "reload"])
        st = self.r.resume_wifi()
        self.assertEqual(st["state"], "on")
        self.assertTrue(self.r.wlan_loaded())
        self.assertEqual(self.dev.calls.count(["networkctl", "reload"]), before + 1)
        tail = self.dev.calls[max(i for i, c in enumerate(self.dev.calls) if c[:2] == ["modprobe", "wlan"]):]
        self.assertLess(tail.index(["systemctl", "start", "iwd.service"]), len(tail) - 1)
        self.assertEqual(tail[-3:-1], [["networkctl", "reload"], ["networkctl", "reconfigure", "wlan0"]])
        self.assertEqual(st["network_setup"], "configured")

    def test_failed_resume_leaves_it_off(self):
        self.r.handle("wifi", "on")
        self.r.suspend_wifi()
        self.dev.fail["modprobe"] = (1, "", "boom")
        with self.assertRaises(cr.RadioError):
            self.r.resume_wifi()
        self.assertFalse(self.r.wlan_loaded())
        self.assertTrue(self.r.enabled("wifi"))


class SysHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = {k: getattr(m, k) for k in ("RUN_DIR", "RADIO_JSON", "POWER_CONF", "log")}
        m.RUN_DIR = self.tmp
        m.RADIO_JSON = os.path.join(self.tmp, "radio.json")
        m.POWER_CONF = os.path.join(self.tmp, "power.conf")
        m.log = lambda *_a: None
        self.s = m.Sys.__new__(m.Sys)
        self.s.radio_lock = threading.Lock()
        self.s._radio = mock.Mock()
        self.s._radio.status.return_value = {"wifi": {}}
        self.s._radio.resume_wifi.return_value = {"state": "on", "network_setup": "configured"}

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(m, k, v)
        shutil.rmtree(self.tmp)

    def flag(self):
        return os.path.join(self.tmp, m.WIFI_OFF_FLAG_NAME)

    def test_off_then_back_on(self):
        self.s._radio.suspend_wifi.return_value = True
        self.assertTrue(self.s.wifi_before_sleep())
        self.assertTrue(os.path.exists(self.flag()))
        self.assertTrue(self.s.wifi_before_sleep())         # second call (PrepareForSleep): already done
        self.assertEqual(self.s._radio.suspend_wifi.call_count, 1)
        st = self.s.wifi_after_resume()
        self.assertEqual(st["state"], "on")
        self.assertFalse(os.path.exists(self.flag()))
        self.assertIsNone(self.s.wifi_after_resume())        # clock + logind resume: only once
        self.assertEqual(self.s._radio.resume_wifi.call_count, 1)

    def test_wifi_that_was_off_stays_off(self):
        self.s._radio.suspend_wifi.return_value = False
        self.assertFalse(self.s.wifi_before_sleep())
        self.assertFalse(os.path.exists(self.flag()))
        self.assertIsNone(self.s.wifi_after_resume())
        self.s._radio.resume_wifi.assert_not_called()

    def test_option_off_leaves_wifi_alone(self):
        Path(m.POWER_CONF).write_text("[suspend]\nwifi_off_in_suspend = no\n")
        self.assertFalse(self.s.wifi_before_sleep())
        self.s._radio.suspend_wifi.assert_not_called()

    def test_failure_to_switch_off_does_not_block_sleep(self):
        self.s._radio.suspend_wifi.side_effect = cr.RadioError("modprobe -r wlan: busy")
        self.assertFalse(self.s.wifi_before_sleep())
        self.assertFalse(os.path.exists(self.flag()))

    def test_power_suspend_switches_off_first(self):
        order = []
        self.s.wifi_before_sleep = lambda: order.append("wifi")
        self.s.write_status = lambda *a, **k: {}
        self.s.snapshot = lambda **k: {}
        with mock.patch.object(m.subprocess, "run",
                               side_effect=lambda a, **k: order.append(a) or subprocess.CompletedProcess(a, 0)):
            self.s.power("suspend", confirm=True)
        self.assertEqual(order, ["wifi", ["systemctl", "suspend"]])


class Conf(unittest.TestCase):
    def test_default_and_values(self):
        self.assertTrue(m.load_power_conf("/nonexistent")["wifi_off_in_suspend"])
        self.assertTrue(m.load_power_conf(str(HERE / "power.conf"))["wifi_off_in_suspend"])
        with tempfile.NamedTemporaryFile("w", suffix=".conf") as f:
            f.write("[suspend]\nauto_suspend_min = 10\nwifi_off_in_suspend = no\n")
            f.flush()
            cfg = m.load_power_conf(f.name)
            self.assertFalse(cfg["wifi_off_in_suspend"])
            self.assertEqual(cfg["auto_suspend_min"], 10)
        with tempfile.NamedTemporaryFile("w", suffix=".conf") as f, mock.patch.object(m, "log"):
            f.write("[suspend]\nwifi_off_in_suspend = maybe\n")
            f.flush()
            self.assertTrue(m.load_power_conf(f.name)["wifi_off_in_suspend"])


class FakeProc:
    def __init__(self):
        self.rc = None
        self.terminated = False

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminated = True
        self.rc = -15

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        self.rc = -9


class SleepDelayTests(unittest.TestCase):
    def test_take_is_idempotent_and_release_ends_it(self):
        procs = []
        d = m.SleepDelay(popen=lambda argv, **k: procs.append((argv, FakeProc())) or procs[-1][1])
        self.assertTrue(d.take())
        self.assertTrue(d.take())
        self.assertEqual(len(procs), 1)
        argv = procs[0][0]
        self.assertEqual(argv[:3], ["systemd-inhibit", "--what=sleep", "--mode=delay"])
        self.assertTrue(d.held())
        self.assertTrue(d.release())
        self.assertTrue(procs[0][1].terminated)
        self.assertFalse(d.held())
        self.assertFalse(d.release())

    def test_missing_systemd_inhibit_is_not_fatal(self):
        def boom(*a, **k):
            raise FileNotFoundError("systemd-inhibit")
        with mock.patch.object(m, "log"):
            d = m.SleepDelay(popen=boom)
            self.assertFalse(d.take())
        self.assertFalse(d.held())


class IdleHooks(unittest.TestCase):
    def make(self):
        s = mock.Mock()
        s.screen_on.return_value = False
        s.screen_state.return_value = {"drm": "Off", "bl_power": "4"}
        s.screen_really_on.return_value = False
        with mock.patch.object(m.Idle, "open_devices"):
            idle = m.Idle(s)
        idle.sleep_delay = mock.Mock()
        return idle, s

    def test_preparing_sleep_switches_off_then_releases_the_delay(self):
        idle, s = self.make()
        order = []
        s.wifi_before_sleep.side_effect = lambda: order.append("wifi")
        idle.sleep_delay.release.side_effect = lambda: order.append("release")
        with mock.patch.object(m, "log"):
            idle.on_preparing_sleep()
        self.assertEqual(order, ["wifi", "release"])

    def test_delay_released_even_if_the_hook_fails(self):
        idle, s = self.make()
        s.wifi_before_sleep.side_effect = RuntimeError("x")
        with mock.patch.object(m, "log"), self.assertRaises(RuntimeError):
            idle.on_preparing_sleep()
        idle.sleep_delay.release.assert_called_once()

    def test_resume_switches_wifi_back_on_and_rearms(self):
        idle, s = self.make()
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        Path(tmp, m.WIFI_OFF_FLAG_NAME).write_text("1\n")
        done = threading.Event()
        s.wifi_after_resume.side_effect = lambda: done.set()
        with mock.patch.object(m, "RUN_DIR", tmp), mock.patch.object(m, "log"), \
                mock.patch.object(m, "wake_was_user_input", return_value=False), \
                mock.patch.object(m, "POWER_CONF", "/nonexistent"):
            idle.on_resume("logind")
        self.assertTrue(done.wait(2))
        idle.sleep_delay.take.assert_called_once()

    def test_resume_without_flag_leaves_wifi_alone(self):
        idle, s = self.make()
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(m, "RUN_DIR", tmp), mock.patch.object(m, "log"), \
                mock.patch.object(m, "wake_was_user_input", return_value=False), \
                mock.patch.object(m, "POWER_CONF", "/nonexistent"):
            idle.on_resume("clock")
        s.wifi_after_resume.assert_not_called()

    def test_auto_suspend_switches_wifi_off_before_systemctl(self):
        idle, s = self.make()
        idle.mpd_state = lambda: "pause"
        s.plugged.return_value = False
        idle.off_since = 0.0
        order = []
        s.wifi_before_sleep.side_effect = lambda: order.append("wifi")
        with mock.patch.object(m, "load_power_conf",
                               return_value={"auto_suspend_min": 10, "when_plugged": False,
                                             "wifi_off_in_suspend": True}), \
                mock.patch.object(m, "log"), mock.patch.object(m.os.path, "exists", return_value=False), \
                mock.patch.object(m, "set_mem_sleep") as msl, \
                mock.patch.object(m.subprocess, "run",
                                  side_effect=lambda a, **k: order.append(a) or subprocess.CompletedProcess(a, 0)):
            self.assertTrue(idle.maybe_suspend(10000.0))
        self.assertEqual(order, ["wifi", ["systemctl", "suspend"]])
        msl.assert_called_once_with("deep")           # normal auto-suspend: deep
        s.wifi_after_resume.assert_not_called()

    def test_m7_refill_wake_keeps_wifi_off_and_arms_resleep(self):
        idle, s = self.make()
        s.dsp.lp_active.return_value = True
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        Path(tmp, m.WIFI_OFF_FLAG_NAME).write_text("1\n")
        with mock.patch.object(m, "RUN_DIR", tmp), mock.patch.object(m, "log"), \
                mock.patch.object(m, "wake_was_user_input", return_value=False), \
                mock.patch.object(m, "wake_was_m7", return_value=True), \
                mock.patch.object(m, "POWER_CONF", "/nonexistent"):
            self.assertFalse(idle.on_resume("logind"))
            idle.on_resume("clock")                     # the same resume seen twice: still a refill wake
        s.wifi_after_resume.assert_not_called()
        self.assertTrue(Path(tmp, m.WIFI_OFF_FLAG_NAME).exists())   # the next real wake turns it on
        self.assertIsNotNone(idle.resleep_since)
        with mock.patch.object(m, "RUN_DIR", tmp), mock.patch.object(m, "log"), \
                mock.patch.object(m, "wake_was_user_input", return_value=True), \
                mock.patch.object(m, "wake_was_m7", return_value=False), \
                mock.patch.object(m, "POWER_CONF", "/nonexistent"):
            done = threading.Event()
            s.wifi_after_resume.side_effect = lambda: done.set()
            idle.on_resume("logind")                    # power key: normal resume
            self.assertTrue(done.wait(2))
        self.assertIsNone(idle.resleep_since)

    def test_lp_suspend_selects_s2idle_and_resleeps_after_refill(self):
        idle, s = self.make()
        idle.mpd_state = lambda: "play"
        s.plugged.return_value = False
        s.dsp.lp_playing.return_value = True
        s.dsp.lp_buffer_full.return_value = True
        idle.off_since = 9990.0
        idle.resleep_since = 9994.0
        ms = tempfile.NamedTemporaryFile("w", delete=False)
        ms.write("s2idle [deep]\n")
        ms.close()
        self.addCleanup(Path(ms.name).unlink)
        calls = []
        cfg = {"auto_suspend_min": 0, "when_plugged": False, "wifi_off_in_suspend": True, "while_lowpower_s": 60,
               "sleep_mode": "deep", "lowpower_sleep": "s2idle", "lowpower_resleep_s": 5}
        with mock.patch.object(m, "load_power_conf", return_value=cfg), mock.patch.object(m, "MEM_SLEEP", ms.name), \
                mock.patch.object(m, "log"), mock.patch.object(m.os.path, "exists", return_value=False), \
                mock.patch.object(m.subprocess, "run",
                                  side_effect=lambda a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0)):
            self.assertFalse(idle.maybe_suspend(9996.0))     # 2 s after the refill wake: settling
            self.assertTrue(idle.maybe_suspend(10000.0))     # 6 s, buffer full: no 60 s screen-off wait
        self.assertEqual(calls, [["systemctl", "suspend"]])
        self.assertEqual(Path(ms.name).read_text(), "s2idle\n")
        s.dsp.ddr_release.assert_not_called()             # light sleep: the DDR setpoint stays as it is
        self.assertEqual(idle.mem_sleep_restore, "deep")

    def test_light_sleep_does_not_stick_after_the_resume(self):
        """0.6.0-7 review fix: after an M7 light sleep, mem_sleep goes back to sleep_mode, so a later suspend from
        the power menu or logind is deep again (it does not pass through maybe_suspend)."""
        idle, s = self.make()
        idle.mem_sleep_restore = "deep"
        ms = tempfile.NamedTemporaryFile("w", delete=False)
        ms.write("[s2idle] deep\n")
        ms.close()
        self.addCleanup(Path(ms.name).unlink)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(m, "RUN_DIR", tmp), mock.patch.object(m, "MEM_SLEEP", ms.name), \
                mock.patch.object(m, "log"), mock.patch.object(m, "wake_was_user_input", return_value=True), \
                mock.patch.object(m, "wake_was_m7", return_value=False), \
                mock.patch.object(m, "POWER_CONF", "/nonexistent"):
            idle.on_resume("logind")
        self.assertEqual(Path(ms.name).read_text(), "deep\n")
        self.assertIsNone(idle.mem_sleep_restore)

    def test_deep_sleep_while_lp_plays_raises_the_ddr_first(self):
        """lowpower_sleep = deep: ATF's deep path switches the DDR setpoint itself, so FSP1 is released first."""
        idle, s = self.make()
        idle.mpd_state = lambda: "play"
        s.plugged.return_value = False
        s.dsp.lp_playing.return_value = True
        idle.off_since = 0.0
        cfg = {"auto_suspend_min": 0, "when_plugged": False, "wifi_off_in_suspend": True, "while_lowpower_s": 60,
               "sleep_mode": "deep", "lowpower_sleep": "deep", "lowpower_resleep_s": 5}
        with mock.patch.object(m, "load_power_conf", return_value=cfg), \
                mock.patch.object(m, "set_mem_sleep", return_value=True) as msl, \
                mock.patch.object(m, "log"), mock.patch.object(m.os.path, "exists", return_value=False), \
                mock.patch.object(m.subprocess, "run", side_effect=lambda a, **k: subprocess.CompletedProcess(a, 0)):
            self.assertTrue(idle.maybe_suspend(10000.0))
        s.dsp.ddr_release.assert_called_once_with("deep suspend")
        msl.assert_called_once_with("deep")
        self.assertIsNone(idle.mem_sleep_restore)          # deep is the sleep_mode: nothing to put back

    def test_refused_suspend_brings_wifi_back(self):
        idle, s = self.make()
        idle.mpd_state = lambda: "pause"
        s.plugged.return_value = False
        idle.off_since = 0.0
        done = threading.Event()
        s.wifi_after_resume.side_effect = lambda: done.set()
        with mock.patch.object(m, "load_power_conf",
                               return_value={"auto_suspend_min": 10, "when_plugged": False,
                                             "wifi_off_in_suspend": True}), \
                mock.patch.object(m, "log"), mock.patch.object(m.os.path, "exists", return_value=False), \
                mock.patch.object(m, "set_mem_sleep"), \
                mock.patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            idle.maybe_suspend(10000.0)
        self.assertTrue(done.wait(2))


if __name__ == "__main__":
    unittest.main()
