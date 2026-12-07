#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route CXD3778GF idle standby tests: mute-safe output device off after idle timeout or on BT."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("capstan_audio_route_standby", str(PKG / "capstan-audio-route"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
m = importlib.util.module_from_spec(_spec)
_loader.exec_module(m)


class IdleStandbyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.mixer = {
            "output device": "off",
            "headphone amp": "smaster-se",
            "headphone smaster se gain mode": "normal",
            "headphone smaster btl gain mode": "normal",
            "analog playback mute": "on",
            "master volume": 0,
            "sound effect": "off",
            "headphone balance": 0,
        }
        self.jack = {"se": "none", "btl": "none"}
        self.conf_path = t / "audio.conf"
        self.conf_path.write_text("", encoding="utf-8")

        self.patches = [
            mock.patch.object(m, "AUDIO_CONF", str(self.conf_path)),
            mock.patch.object(m, "STATE_DIR", str(t / "state")),
            mock.patch.object(m, "VOL_FILE", str(t / "state" / "volume")),
            mock.patch.object(m, "MUTE_FILE", str(t / "state" / "mute")),
            mock.patch.object(m, "RUN_DIR", str(t / "run")),
            mock.patch.object(m, "STATUS_FILE", str(t / "run" / "audio.json")),
            mock.patch.object(m, "cset", side_effect=lambda k, v: self.mixer.__setitem__(k, v)),
            mock.patch.object(m, "cget", side_effect=lambda k: self.mixer.get(k)),
            mock.patch.object(m, "read_jacks", side_effect=lambda: (self.jack["se"], self.jack["btl"])),
            mock.patch.object(m, "notify_dsd_policy"),
            mock.patch.object(m, "mpd_pause_if_playing", return_value="not-playing"),
        ]
        (t / "state").mkdir()
        (t / "run").mkdir()
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def conf(self, text: str) -> None:
        self.conf_path.write_text(text, encoding="utf-8")

    def router(self):
        r = m.Router()
        r.user_volume = 50
        return r

    def test_shipped_audio_conf_enables_15s_standby(self):
        self.assertEqual(m.load_idle_standby_s(str(PKG / "audio.conf")), 15)

    def test_missing_conf_defaults_standby_disabled(self):
        self.conf_path.unlink()
        self.assertEqual(m.load_idle_standby_s(), 0)

    def test_standby_powers_down_dac_after_timeout_and_wakes_on_play(self):
        self.conf("[output]\nidle_standby_s = 15\n")
        self.jack["se"] = "3pin"
        r = self.router()
        r.apply("boot")
        self.assertEqual(self.mixer["output device"], "headphone")
        self.assertFalse(r.standby)

        # Idle for 10 s: stays awake
        self.assertFalse(r.check_standby(now=100.0, playing=False))
        self.assertFalse(r.check_standby(now=110.0, playing=False))
        self.assertEqual(self.mixer["output device"], "headphone")

        # Idle reaches 15 s: powers down DAC mute-safely while preserving active route state
        self.assertTrue(r.check_standby(now=115.0, playing=False))
        self.assertTrue(r.standby)
        self.assertEqual(self.mixer["output device"], "off")
        self.assertEqual(self.mixer["analog playback mute"], "on")
        self.assertEqual(self.mixer["master volume"], 0)
        self.assertTrue(r.snapshot()["dac_standby"])

        # Playback resumes: wakes DAC back up cleanly
        self.assertFalse(r.check_standby(now=120.0, playing=True))
        self.assertFalse(r.standby)
        self.assertEqual(self.mixer["output device"], "headphone")
        self.assertEqual(self.mixer["analog playback mute"], "off")

    def test_bluetooth_enters_wired_dac_standby_immediately(self):
        self.conf("[output]\nidle_standby_s = 15\n")
        self.jack["btl"] = "btl"
        r = self.router()
        r.apply("boot")
        r.bt = {"pcm": "/org/bluealsa/hci0/dev_AA/a2dpsrc/sink", "device": "AA:BB", "name": "BT",
                "raw": 64, "muted": False}
        self.assertTrue(r.check_standby(now=200.0, playing=True))
        self.assertTrue(r.standby)
        self.assertEqual(self.mixer["output device"], "off")

    def test_volume_adjustment_wakes_active_route_from_standby(self):
        self.conf("[output]\nidle_standby_s = 10\n")
        self.jack["se"] = "3pin"
        r = self.router()
        r.apply("boot")
        r.enter_standby("idle")
        self.assertEqual(self.mixer["output device"], "off")
        r.set_volume(45)
        self.assertFalse(r.standby)
        self.assertEqual(self.mixer["output device"], "headphone")
        self.assertEqual(self.mixer["master volume"], 45)

    def test_alsa_playback_active_reads_proc_asound_status(self):
        with tempfile.TemporaryDirectory() as td:
            sub = Path(td) / "imxaudiocxd3778" / "pcm0p" / "sub0"
            sub.mkdir(parents=True)
            st = sub / "status"
            st.write_text("closed\n", encoding="utf-8")
            self.assertFalse(m.alsa_playback_active(td))
            st.write_text("state: RUNNING\nowner_pid : 123\n", encoding="utf-8")
            self.assertTrue(m.alsa_playback_active(td))


class FakeMPD:
    """Records commands with the DAC output device at the time each one ran."""

    def __init__(self, mixer, status, fail=()):
        self.mixer, self.status, self.fail, self.log = mixer, status, set(fail), []

    def run(self, *cmds):
        out = []
        for c in cmds:
            self.log.append((c, self.mixer["output device"]))
            if c in self.fail:
                raise OSError(f"fake failure: {c}")
            out.append([f"{k}: {v}" for k, v in self.status.items()] if c == "status" else [])
        return out


class InstantWakeTests(IdleStandbyTests):
    """0.7.0-5: event-driven DAC wake (MPD idle player, playback.d), stream held until the DAC is up."""

    def standby_router(self, se="3pin"):
        self.conf("[output]\nidle_standby_s = 15\n")
        self.jack["se"] = se
        r = self.router()
        r.apply("boot")
        r.enter_standby("idle")
        self.assertEqual(self.mixer["output device"], "off")
        return r

    def test_pause_event_caches_resume_position_and_starts_idle_countdown(self):
        r = self.router()
        c = FakeMPD(self.mixer, {"state": "pause", "songid": "7", "elapsed": "4.967"})
        r.on_player_event(client=c, now=50.0)
        self.assertEqual(r.resume_at, ("7", 4.967))
        self.assertEqual(r.idle_since, 50.0)
        self.assertEqual([x[0] for x in c.log], ["status"])

    def test_play_event_in_standby_holds_stream_wakes_dac_then_resumes_from_start_position(self):
        r = self.standby_router()
        r.on_player_event(client=FakeMPD(self.mixer, {"state": "pause", "songid": "7", "elapsed": "4.967"}), now=1.0)
        c = FakeMPD(self.mixer, {"state": "play", "songid": "7", "elapsed": "5.010"})
        with mock.patch.object(m.time, "sleep") as sl:
            r.on_player_event(client=c, now=2.0)
        sl.assert_called_once_with(m.WAKE_SETTLE_S)
        self.assertEqual(c.log, [("status", "off"), ("pause 1", "off"),
                                 ("seekid 7 4.967", "headphone"), ("pause 0", "headphone")])
        self.assertFalse(r.standby)
        self.assertEqual(self.mixer["analog playback mute"], "off")
        self.assertTrue(r.last_wake["held"])
        self.assertEqual(r.last_wake["reason"], "mpd play")
        self.assertIn("apply_ms", r.last_wake)
        self.assertEqual(r.snapshot()["dac_last_wake"], r.last_wake)

    def test_play_event_for_another_song_resumes_at_its_start(self):
        r = self.standby_router()
        r.resume_at = ("7", 4.967)
        c = FakeMPD(self.mixer, {"state": "play", "songid": "9", "elapsed": "0.040"})
        with mock.patch.object(m.time, "sleep"):
            r.on_player_event(client=c, now=2.0)
        self.assertIn(("seekid 9 0.000", "headphone"), c.log)

    def test_play_event_when_awake_sends_nothing_to_mpd(self):
        r = self.router()
        self.jack["se"] = "3pin"
        r.apply("boot")
        r.idle_since = 10.0
        c = FakeMPD(self.mixer, {"state": "play", "songid": "7", "elapsed": "1.0"})
        r.on_player_event(client=c, now=2.0)
        self.assertEqual([x[0] for x in c.log], ["status"])
        self.assertIsNone(r.idle_since)

    def test_play_event_on_bluetooth_keeps_wired_dac_in_standby(self):
        r = self.standby_router()
        r.bt = {"pcm": "/org/bluealsa/hci0/dev_AA/a2dpsrc/sink", "device": "AA:BB", "name": "BT",
                "raw": 64, "muted": False}
        c = FakeMPD(self.mixer, {"state": "play", "songid": "7", "elapsed": "1.0"})
        r.on_player_event(client=c, now=2.0)
        self.assertTrue(r.standby)
        self.assertEqual(self.mixer["output device"], "off")
        self.assertEqual([x[0] for x in c.log], ["status"])

    def test_hold_failure_still_wakes_without_seek(self):
        r = self.standby_router()
        c = FakeMPD(self.mixer, {"state": "play", "songid": "7", "elapsed": "1.0"}, fail={"pause 1"})
        with mock.patch.object(m.time, "sleep"):
            r.on_player_event(client=c, now=2.0)
        self.assertFalse(r.standby)
        self.assertEqual(self.mixer["output device"], "headphone")
        self.assertEqual([x[0] for x in c.log], ["status", "pause 1"])
        self.assertFalse(r.last_wake["held"])

    def test_mpd_down_never_raises(self):
        r = self.standby_router()
        c = FakeMPD(self.mixer, {}, fail={"status"})
        self.assertIsNone(r.on_player_event(client=c, now=2.0))
        self.assertTrue(r.standby)

    def test_idle_sink_route_wakes_too(self):
        r = self.standby_router(se="none")
        c = FakeMPD(self.mixer, {"state": "play", "songid": "7", "elapsed": "1.0"})
        with mock.patch.object(m.time, "sleep"):
            r.on_player_event(client=c, now=2.0)
        self.assertEqual(self.mixer["output device"], "headphone")
        self.assertEqual(self.mixer["analog playback mute"], "on")   # nothing plugged: stays muted

    def test_wake_skips_dsd_policy_when_route_unchanged(self):
        r = self.standby_router()
        m.notify_dsd_policy.reset_mock()
        r.on_playback_hook()
        m.notify_dsd_policy.assert_not_called()

    def test_wake_runs_dsd_policy_when_route_changed_during_standby(self):
        r = self.standby_router(se="none")
        m.notify_dsd_policy.reset_mock()
        self.jack["btl"] = "btl"
        r.on_playback_hook()
        self.assertEqual(r.route, "btl")
        m.notify_dsd_policy.assert_called_once()

    def test_playback_hook_wakes_at_once(self):
        r = self.standby_router()
        r.on_playback_hook()
        self.assertFalse(r.standby)
        self.assertEqual(self.mixer["output device"], "headphone")

    def test_playback_inotify_sees_new_entry(self):
        with tempfile.TemporaryDirectory() as td:
            fd = m.open_playback_inotify(td)
            self.assertIsNotNone(fd)
            try:
                self.assertFalse(m.drain_fd(fd))
                (Path(td) / "external-player").write_text("123\n", encoding="utf-8")
                self.assertTrue(m.drain_fd(fd))
            finally:
                import os
                os.close(fd)
        self.assertIsNone(m.open_playback_inotify("/nonexistent/playback.d"))


class MPDIdleTests(unittest.TestCase):
    def pair(self, greeting=b"OK MPD 0.24.0\n"):
        import socket
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.sendall(greeting)
        return a, b

    def test_changed_player_reported_and_idle_resent(self):
        a, b = self.pair()
        w = m.MPDIdle(connect=lambda: a)
        self.assertTrue(w.connect(now=0.0))
        self.assertEqual(b.recv(64), b"idle player\n")
        self.assertFalse(w.read_events())
        b.sendall(b"changed: player\nOK\n")
        import time as _t
        _t.sleep(0.02)
        self.assertTrue(w.read_events())
        self.assertEqual(b.recv(64), b"idle player\n")

    def test_partial_lines_are_buffered(self):
        a, b = self.pair()
        w = m.MPDIdle(connect=lambda: a)
        w.connect(now=0.0)
        b.recv(64)
        b.sendall(b"changed: pl")
        import time as _t
        _t.sleep(0.02)
        self.assertFalse(w.read_events())
        b.sendall(b"ayer\nOK\n")
        _t.sleep(0.02)
        self.assertTrue(w.read_events())

    def test_eof_drops_connection_and_backs_off(self):
        a, b = self.pair()
        w = m.MPDIdle(connect=lambda: a)
        w.connect(now=0.0)
        b.close()
        import time as _t
        _t.sleep(0.02)
        self.assertIsNone(w.read_events())
        self.assertFalse(w.connected)

    def test_not_mpd_or_refused_backs_off(self):
        a, _b = self.pair(greeting=b"HTTP/1.0 400\n")
        w = m.MPDIdle(connect=lambda: a)
        self.assertFalse(w.connect(now=100.0))
        self.assertEqual(w.next_try, 100.0 + m.MPD_IDLE_RETRY_S)
        calls = []
        w._connect = lambda: calls.append(1)
        self.assertFalse(w.connect(now=101.0))   # still backing off: no attempt
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
