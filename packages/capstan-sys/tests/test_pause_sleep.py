#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys pause-sleep ([suspend] pause_sleep_s): config, the pure decision, the Bluetooth / Wi-Fi stay-awake
probes, the transient timer (AccuracySec=100ms) and the Idle wiring. Box only: nothing is suspended."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_sys_ps", str(PKG / "capstan-sys"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

ON = {"pause_sleep_s": 30, "pause_sleep_wifi_kbps": 8, "when_plugged": False, "auto_suspend_min": 0,
      "while_lowpower_s": 0, "sleep_mode": "deep", "lowpower_sleep": "s2idle"}


def tmpdir(tc):
    d = tempfile.mkdtemp()
    tc.addCleanup(lambda: __import__("shutil").rmtree(d))
    return Path(d)


class Conf(unittest.TestCase):
    def conf(self, text):
        d = tmpdir(self)
        (d / "p.conf").write_text(text)
        with mock.patch.object(m, "log"):
            return m.load_power_conf(str(d / "p.conf"))

    def test_shipped_default_30s(self):
        self.assertEqual(m.load_power_conf(str(PKG / "power.conf"))["pause_sleep_s"], 30)
        self.assertEqual(m.load_power_conf("/nonexistent")["pause_sleep_s"], 0)

    def test_values_clamp_and_broken(self):
        self.assertEqual(self.conf("[suspend]\npause_sleep_s = 30\n")["pause_sleep_s"], 30)
        self.assertEqual(self.conf("[suspend]\npause_sleep_s = 2\n")["pause_sleep_s"], 5)
        self.assertEqual(self.conf("[suspend]\npause_sleep_s = -1\n")["pause_sleep_s"], 0)
        self.assertEqual(self.conf("[suspend]\npause_sleep_s = 999999\n")["pause_sleep_s"], 24 * 3600)
        self.assertEqual(self.conf("[suspend]\npause_sleep_s = soon\n")["pause_sleep_s"], 0)
        self.assertEqual(self.conf("[suspend]\npause_sleep_wifi_kbps = x\n")["pause_sleep_wifi_kbps"], 8)


class Decision(unittest.TestCase):
    def due(self, cfg=ON, now=1000.0, off=900.0, mpd="pause", since=950.0, plugged=False, inhibited=False,
            bt=False, wifi="", lp=False):
        return m.pause_sleep_due(cfg, now, off, mpd, since, plugged, inhibited, bt_link=bt, wifi_busy=wifi,
                                 lp_playing=lp)

    def test_due_after_pause_and_screen_off(self):
        self.assertTrue(self.due()[0])
        self.assertTrue(self.due(mpd="stop")[0])

    def test_counts_from_the_later_of_pause_and_screen_off(self):
        due, why, at = self.due(now=1000.0, off=990.0, since=900.0)
        self.assertFalse(due)
        self.assertEqual(at, 1020.0)
        due, why, at = self.due(now=1000.0, off=900.0, since=985.0)
        self.assertEqual((due, at), (False, 1015.0))

    def test_stays_awake(self):
        for kw, word in (({"cfg": {**ON, "pause_sleep_s": 0}}, "off"), ({"off": None}, "screen on"),
                         ({"mpd": "play"}, "mpd play"), ({"mpd": None}, "unknown"), ({"since": None}, "mpd"),
                         ({"plugged": True}, "USB"), ({"inhibited": True}, "inhibit"),
                         ({"bt": True}, "Bluetooth"), ({"wifi": "capstan-library-notes"}, "Wi-Fi busy"),
                         ({"lp": True}, "low-power")):
            with self.subTest(word):
                due, why, at = self.due(**kw)
                self.assertFalse(due)
                self.assertIn(word, why)
                self.assertIsNone(at)

    def test_when_plugged(self):
        self.assertTrue(self.due(cfg={**ON, "when_plugged": True}, plugged=True)[0])

    def test_bt_and_wifi_only_matter_once_time_is_up(self):
        self.assertIsNotNone(self.due(now=960.0, bt=True)[2])     # the timer is armed anyway; checked at fire time


class Probes(unittest.TestCase):
    def test_bt_link(self):
        d = tmpdir(self)
        (d / "hci0").mkdir()
        self.assertFalse(m.bt_link_up(str(d)))
        (d / "hci0:12").mkdir()
        self.assertTrue(m.bt_link_up(str(d)))
        self.assertFalse(m.bt_link_up(str(d / "missing")))

    def test_radio_holds_live_pids_only(self):
        d = tmpdir(self)
        (d / "wifi.capstan-library-notes").write_text("4242\n")
        (d / "wifi.dead").write_text("1\n")
        (d / "wifi.x.tmp99").write_text("4242\n")
        (d / "bt.other").write_text("4242\n")
        alive = lambda pid: pid == 4242  # noqa: E731
        self.assertEqual(m.radio_holds(str(d), alive=alive), ["capstan-library-notes"])
        self.assertEqual(m.radio_holds(str(d / "none"), alive=alive), [])

    def test_wifi_traffic(self):
        d = tmpdir(self)
        (d / "rx_bytes").write_text("1000\n")
        (d / "tx_bytes").write_text("0\n")
        w = m.WifiTraffic(str(d))
        self.assertIsNone(w.kbps(100.0))
        (d / "rx_bytes").write_text(str(1000 + 10 * 1000) + "\n")     # 10 kB in 10 s = 8 kbit/s
        self.assertAlmostEqual(w.kbps(110.0), 8.0)
        self.assertIsNone(m.WifiTraffic(str(d / "nowlan")).kbps(1.0))


class IdleWiring(unittest.TestCase):
    def make(self, state=("pause", 5000.0), plugged=False, cfg=ON):
        s = mock.Mock()
        s.screen_on.return_value = True
        s.plugged.return_value = plugged
        s.timeout_enabled.return_value = True
        s.timeout_s = 30
        s.dsp.mpd_state_since.return_value = state
        with mock.patch.object(m.Idle, "open_devices"):
            idle = m.Idle(s)
        idle.mpd_state = lambda: state[0]
        for p in (mock.patch.object(m, "load_power_conf", return_value=cfg), mock.patch.object(m, "log"),
                  mock.patch.object(m.os.path, "exists", return_value=False),
                  mock.patch.object(m, "bt_link_up", return_value=False),
                  mock.patch.object(m, "radio_holds", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        idle.wifi_traffic = mock.Mock(kbps=mock.Mock(return_value=None))
        return idle, s

    def run_off(self, idle, s, seconds, step=1, start=5000.0, fire_at=None):
        s.screen_on.return_value = False
        calls = []
        with mock.patch.object(m.subprocess, "run", side_effect=lambda a, **k: calls.append(a) or mock.Mock(
                returncode=0)), mock.patch.object(m.time, "monotonic") as mono:
            for t in range(0, seconds + 1, step):
                mono.return_value = start + t
                if fire_at is not None and t == fire_at:
                    m.handle_cmd(s, {"cmd": "power", "action": "pause-sleep"})
                idle.tick()
        return calls

    def test_arms_the_timer_then_suspends_once(self):
        idle, s = self.make()
        s.idle = idle
        calls = self.run_off(idle, s, 40)
        timers = [c for c in calls if c[0] == "systemd-run"]
        self.assertEqual(len(timers), 2)          # the second: after the resume, a full wait again
        self.assertIn("--on-active=29000ms", timers[1])   # armed on the next 1 s tick
        self.assertIn("--timer-property=AccuracySec=100ms", timers[0])
        self.assertIn("--on-active=30000ms", timers[0])
        self.assertEqual(timers[0][-3:], ["/usr/bin/capstan-sys", "power", "pause-sleep"])
        self.assertEqual(calls.count(["systemctl", "suspend"]), 1)
        stop = calls.index(["systemctl", "stop", "capstan-pause-sleep.timer"])
        self.assertLess(stop, calls.index(["systemctl", "suspend"]))      # no second fire after the resume

    def test_not_while_playing_plugged_or_off(self):
        for kw in ({"state": ("play", 5000.0)}, {"plugged": True}, {"cfg": {**ON, "pause_sleep_s": 0}},
                   {"state": (None, None)}):
            with self.subTest(**{k: str(v) for k, v in kw.items()}):
                idle, s = self.make(**kw)
                calls = self.run_off(idle, s, 60, step=5)
                self.assertNotIn(["systemctl", "suspend"], calls)
                self.assertFalse([c for c in calls if c[0] == "systemd-run"])

    def test_bluetooth_keeps_it_awake_and_rechecks(self):
        idle, s = self.make()
        with mock.patch.object(m, "bt_link_up", return_value=True):
            calls = self.run_off(idle, s, 50)
        self.assertNotIn(["systemctl", "suspend"], calls)
        self.assertEqual(idle.pause_recheck, 5030.0 + m.PAUSE_SLEEP_RECHECK_S)

    def test_screen_on_disarms(self):
        idle, s = self.make()
        calls = self.run_off(idle, s, 10)
        s.screen_on.return_value = True
        with mock.patch.object(m.subprocess, "run", side_effect=lambda a, **k: calls.append(a)), \
                mock.patch.object(m.time, "monotonic", return_value=5011.0):
            idle.tick()
        self.assertIn(["systemctl", "stop", "capstan-pause-sleep.timer"], calls)
        self.assertIsNone(idle.pause_at)

    def test_timer_fire_goes_through_the_daemon(self):
        idle, s = self.make()
        s.idle = idle
        s.write_status.side_effect = lambda st=None: st
        st = m.handle_cmd(s, {"cmd": "power", "action": "pause-sleep"})
        self.assertTrue(idle.pause_fire)
        self.assertIsNotNone(st)

    def test_cli_parses_pause_sleep(self):
        kind, req, _ = m.parse_argv(["power", "pause-sleep"])
        self.assertEqual((kind, req), ("client", {"cmd": "power", "action": "pause-sleep"}))


class DspStateSince(unittest.TestCase):
    def test_note_state_records_the_change_time(self):
        import sys
        sys.path.insert(0, str(PKG))
        import capstan_dsp
        d = capstan_dsp.Dsp.__new__(capstan_dsp.Dsp)
        d._last_state, d._state_since, d._log = None, None, lambda *a: None
        d.describe = lambda snap: snap.get("state")
        self.assertEqual(d.mpd_state_since(), (None, None))
        with mock.patch.object(capstan_dsp.time, "monotonic", return_value=12.5):
            d.note_state({"state": "pause"})
        with mock.patch.object(capstan_dsp.time, "monotonic", return_value=99.0):
            d.note_state({"state": "pause"})                 # no change: the time stays
        self.assertEqual(d.mpd_state_since(), ("pause", 12.5))


if __name__ == "__main__":
    unittest.main()


class UnplugSettle(unittest.TestCase):
    """SH-65: no suspend within UNPLUG_SETTLE_S of USB power going away (the USB-C port's 500 ms SNK_UNATTACHED hold
    and DRP toggling restart must finish first, or a later plug-in neither gets VBUS nor wakes the player)."""

    def make(self, **kw):
        w = IdleWiring()
        w.addCleanup = self.addCleanup      # the patches IdleWiring.make starts are stopped with this test
        return w.make(**kw)

    def test_settle_is_at_least_a_second(self):
        self.assertGreaterEqual(m.UNPLUG_SETTLE_S, 1.0)
        self.assertEqual(m.unplug_settle_left(100.0, None), 0.0)
        self.assertAlmostEqual(m.unplug_settle_left(100.3, 100.0), m.UNPLUG_SETTLE_S - 0.3)
        self.assertEqual(m.unplug_settle_left(100.0 + m.UNPLUG_SETTLE_S, 100.0), 0.0)
        self.assertEqual(m.unplug_settle_left(99.0, 100.0), 0.0)          # clock went back: no hold

    def test_pause_sleep_waits_for_the_settle(self):
        # idle long enough, unplugged 120 ms ago (T1 / 1 Dec: the suspend came 120-336 ms after the unplug)
        due, why, at = m.pause_sleep_due(ON, 1000.0, 900.0, "pause", 950.0, False, False, unplug_at=999.88)
        self.assertFalse(due)
        self.assertEqual(why, "USB unplug settling")
        self.assertAlmostEqual(at, 999.88 + m.UNPLUG_SETTLE_S)
        self.assertTrue(m.pause_sleep_due(ON, 999.88 + m.UNPLUG_SETTLE_S, 900.0, "pause", 950.0, False, False,
                                          unplug_at=999.88)[0])

    def test_not_idle_yet_keeps_the_later_time(self):
        _, why, at = m.pause_sleep_due(ON, 1000.0, 999.0, "pause", 950.0, False, False, unplug_at=999.9)
        self.assertEqual((why, at), ("not idle long enough", 1029.0))

    def test_auto_suspend_waits_for_the_settle(self):
        cfg = {"auto_suspend_min": 10, "when_plugged": False}
        self.assertEqual(m.auto_suspend_due(cfg, 1000.0, 0.0, "pause", False, False, unplug_at=999.5),
                         (False, "USB unplug settling"))
        self.assertTrue(m.auto_suspend_due(cfg, 1000.0, 0.0, "pause", False, False, unplug_at=998.9)[0])
        self.assertTrue(m.auto_suspend_due(cfg, 1000.0, 0.0, "pause", False, False)[0])

    def test_idle_suspends_only_after_the_settle(self):
        idle, s = self.make(plugged=True)
        s.screen_on.return_value = False
        calls, t = [], [0.0]
        run = lambda a, **k: calls.append((t[0], a)) or mock.Mock(returncode=0)
        with mock.patch.object(m.subprocess, "run", side_effect=run), \
                mock.patch.object(m.time, "monotonic", side_effect=lambda: t[0]):
            for t[0] in (5000.0, 5040.0, 5041.0):          # paused and off for 40 s, still on USB
                idle.tick()
            self.assertFalse([a for _, a in calls if a == ["systemctl", "suspend"]])
            s.plugged.return_value = False                 # unplug, seen on the power_supply uevent
            t[0] = 5041.30
            idle.note_power(t[0], False)
            for t[0] in (5041.35, 5041.9, 5042.0):
                if t[0] >= 5041.30 + m.UNPLUG_SETTLE_S:
                    idle.pause_fire = True                 # the re-armed timer fires at the end of the settle
                idle.tick()
            t[0] = 5042.30
            idle.pause_fire = True
            idle.tick()
        suspends = [ts for ts, a in calls if a == ["systemctl", "suspend"]]
        self.assertEqual(len(suspends), 1)
        self.assertGreaterEqual(suspends[0], 5041.30 + m.UNPLUG_SETTLE_S)

    def test_others_suspend_is_held_on_prepare_for_sleep(self):
        idle, s = self.make()
        s.plugged.return_value = False
        idle.was_plugged, idle.unplug_at = False, 100.0
        idle.sleep_delay = mock.Mock(held=mock.Mock(return_value=True))
        with mock.patch.object(m.time, "monotonic", return_value=100.25), \
                mock.patch.object(m.time, "sleep") as sl, mock.patch.object(m, "log"):
            idle.on_preparing_sleep()
        sl.assert_called_once()
        self.assertAlmostEqual(sl.call_args[0][0], m.UNPLUG_SETTLE_S - 0.25)
        idle.sleep_delay.release.assert_called_once()

    def test_prepare_for_sleep_notices_an_unread_unplug(self):
        idle, s = self.make()
        idle.was_plugged, idle.unplug_at = True, None   # the uevent has not been read yet
        s.plugged.return_value = False
        idle.sleep_delay = mock.Mock(held=mock.Mock(return_value=True))
        with mock.patch.object(m.time, "monotonic", return_value=200.0), \
                mock.patch.object(m.time, "sleep") as sl, mock.patch.object(m, "log"):
            idle.on_preparing_sleep()
        self.assertEqual(idle.unplug_at, 200.0)
        self.assertAlmostEqual(sl.call_args[0][0], m.UNPLUG_SETTLE_S)

    def test_no_hold_without_a_recent_unplug(self):
        idle, s = self.make()
        idle.sleep_delay = mock.Mock(held=mock.Mock(return_value=True))
        with mock.patch.object(m.time, "monotonic", return_value=300.0), \
                mock.patch.object(m.time, "sleep") as sl, mock.patch.object(m, "log"):
            idle.on_preparing_sleep()
        sl.assert_not_called()
        idle.sleep_delay.release.assert_called_once()
