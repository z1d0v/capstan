#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route Bluetooth volume (0.1.0-7): with a BT headphone connected AND MPD's bluetooth output enabled
the vol commands drive `bluealsactl volume` (UI 0..120 -> 0..127) and never touch the DAC; in every other case
(no status file, disconnected, bluetooth output disabled, MPD unreachable, target=wired) the DAC path is exactly
the old one. Fake mixer, fake bluealsactl, fake MPD on a loopback port. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_unplug_pause import FakeMPD  # noqa: E402

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route_bt", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

PCM = "/org/bluealsa/hci0/dev_00_11_22_33_44_55/a2dpsrc/sink"
MAC = "00:11:22:33:44:55"


def bt_json(connected=True, raw=16, muted=False):
    devs = [{"device": MAC, "name": "Test-Device", "pcm": PCM, "volume": raw, "muted": muted}] if connected else []
    return {"version": 1, "connected": connected, "device": MAC if connected else None, "devices": devs}


class BtVolume(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        t = Path(self._t.name)
        self.btfile = t / "bluetooth.json"
        self.mixer = {"jack status se": "3pin", "jack status btl": "none", "master volume": 0}
        self.mixer_writes = []
        self.bt_raw = 16
        self.bt_calls = []

        def cset(n, v):
            self.mixer_writes.append((n, v))
            self.mixer[n] = v

        def fake_ctl(*args, timeout=2.0):
            self.bt_calls.append(args)
            if args[0] == "volume" and len(args) == 2:
                return f"Volume: {self.bt_raw} {self.bt_raw}\n"
            if args[0] == "volume":
                self.bt_raw = int(args[2])
                return ""
            if args[0] == "mute":
                return ""
            raise AssertionError(args)

        (t / "volume").write_text("50\n")
        patches = [
            mock.patch.object(m, "VOL_FILE", str(t / "volume")), mock.patch.object(m, "MUTE_FILE", str(t / "muted")),
            mock.patch.object(m, "GAIN_FILE", str(t / "gain")), mock.patch.object(m, "AUDIO_CONF", str(t / "a.conf")),
            mock.patch.object(m, "STATUS_FILE", str(t / "audio.json")), mock.patch.object(m, "RUN_DIR", str(t)),
            mock.patch.object(m, "BT_STATUS_FILE", str(self.btfile)),
            mock.patch.object(m, "cset", side_effect=cset),
            mock.patch.object(m, "cget", side_effect=lambda n: self.mixer.get(n)),
            mock.patch.object(m, "read_jacks", side_effect=lambda: (self.mixer["jack status se"],
                                                                   self.mixer["jack status btl"])),
            mock.patch.object(m, "notify_dsd_policy"),
            mock.patch.object(m, "bluealsactl", side_effect=fake_ctl),
            mock.patch.object(m, "log"),
            mock.patch.dict(m._STATUS_WRITTEN, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def mpd(self, bt_enabled=True):
        f = FakeMPD(state="pause", outputs=(("bitperfect", "0" if bt_enabled else "1"), ("dsp", "0"),
                                            ("bluetooth", "1" if bt_enabled else "0")))
        self.addCleanup(f.close)
        p = mock.patch.object(m, "MPD_PORT", f.port)
        p.start()
        self.addCleanup(p.stop)
        return f

    def router(self):
        r = m.Router()
        r.apply("test")              # wired SE route live at user volume 50
        self.mixer_writes.clear()
        return r

    def write_bt(self, **kw):
        self.btfile.write_text(json.dumps(bt_json(**kw)))

    # --- mapping
    def test_mapping_round_trips_and_ends(self):
        self.assertEqual(m.bt_ui_to_raw(0), 0)
        self.assertEqual(m.bt_ui_to_raw(120), 127)
        self.assertEqual(m.bt_ui_to_raw(500), 127)
        self.assertEqual(m.bt_ui_to_raw(-3), 0)
        for n in range(121):
            self.assertEqual(m.bt_raw_to_ui(m.bt_ui_to_raw(n)), n)
        raws = [m.bt_ui_to_raw(n) for n in range(121)]
        self.assertEqual(raws, sorted(set(raws)))  # strictly increasing: every key press moves the headphone

    # --- bluetooth target
    def test_keys_drive_bluetooth_not_dac(self):
        self.mpd()
        self.write_bt(raw=16)
        r = self.router()
        st = m.handle_cmd(r, {"cmd": "vol", "op": "up", "n": 1})
        self.assertEqual(self.bt_raw, m.bt_ui_to_raw(m.bt_raw_to_ui(16) + 1))
        self.assertEqual(self.mixer_writes, [])
        self.assertEqual(r.user_volume, 50)
        self.assertEqual(st["volume_target"], "bluetooth")
        self.assertEqual(st["bt_volume"], m.bt_raw_to_ui(self.bt_raw))
        self.assertEqual(st["bt_device"], MAC)
        self.assertEqual(st["user_volume"], 50)
        st = m.handle_cmd(r, {"cmd": "vol", "op": "down", "n": 2})
        self.assertEqual(st["bt_volume"], m.bt_raw_to_ui(16) - 1)
        st = m.handle_cmd(r, {"cmd": "vol", "op": "set", "value": 120})
        self.assertEqual(self.bt_raw, 127)
        st = m.handle_cmd(r, {"cmd": "vol", "op": "set", "value": 0})
        self.assertEqual(self.bt_raw, 0)
        self.assertEqual(self.mixer_writes, [])
        self.assertEqual(Path(m.VOL_FILE).read_text().strip(), "50")

    def test_bluetooth_volume_ignores_idle_cap_and_clamps(self):
        self.mpd()
        self.write_bt(raw=120)
        self.bt_raw = 120
        r = self.router()
        m.handle_cmd(r, {"cmd": "vol", "op": "up", "n": 50})
        self.assertEqual(self.bt_raw, 127)
        m.handle_cmd(r, {"cmd": "vol", "op": "down", "n": 500})
        self.assertEqual(self.bt_raw, 0)

    def test_relative_uses_remote_level_unless_own_set_is_recent(self):
        self.mpd()
        self.write_bt(raw=16)
        r = self.router()
        m.handle_cmd(r, {"cmd": "vol", "op": "up", "n": 1})            # base: published 16
        self.assertEqual(self.bt_raw, m.bt_ui_to_raw(m.bt_raw_to_ui(16) + 1))
        m.handle_cmd(r, {"cmd": "vol", "op": "up", "n": 1})            # json still says 16: builds on own set
        self.assertEqual(self.bt_raw, m.bt_ui_to_raw(m.bt_raw_to_ui(16) + 2))
        r.bt_last = (PCM, r.bt_last[1], r.bt_last[2] - 10)             # later, the headphone moved to 64
        self.write_bt(raw=64)
        m.handle_cmd(r, {"cmd": "vol", "op": "down", "n": 1})
        self.assertEqual(self.bt_raw, m.bt_ui_to_raw(m.bt_raw_to_ui(64) - 1))
        self.assertFalse([c for c in self.bt_calls if len(c) == 2])    # no live read needed

    def test_mute_goes_to_bluetooth(self):
        self.mpd()
        self.write_bt()
        r = self.router()
        st = m.handle_cmd(r, {"cmd": "vol", "op": "mute"})
        self.assertIn(("mute", PCM, "on"), self.bt_calls)
        self.assertTrue(st["bt_muted"])
        self.assertFalse(r.user_mute)
        m.handle_cmd(r, {"cmd": "unmute"})
        self.assertIn(("mute", PCM, "off"), self.bt_calls)
        self.assertEqual(self.mixer_writes, [])

    def test_status_reflects_remote_change(self):
        self.mpd()
        self.write_bt(raw=16)
        r = self.router()
        self.write_bt(raw=64)                       # headphone's own buttons, published by capstan-bt-codec
        st = m.handle_cmd(r, {"cmd": "status"})
        self.assertEqual(st["bt_volume_raw"], 64)
        self.assertEqual(st["bt_volume"], m.bt_raw_to_ui(64))
        on_disk = json.loads(Path(m.STATUS_FILE).read_text())
        self.assertEqual(on_disk["bt_volume"], m.bt_raw_to_ui(64))
        self.assertEqual(self.mixer_writes, [])

    def test_status_top_level_is_the_bluetooth_output(self):
        self.mpd()
        self.write_bt(raw=64)
        r = self.router()                       # jack in, SE live, user volume 50
        st = m.handle_cmd(r, {"cmd": "status"})
        self.assertEqual((st["route"], st["active"], st["muted"], st["user_mute"]), ("bluetooth", True, False, False))
        self.assertEqual((st["volume"], st["volume_cap"]), (m.bt_raw_to_ui(64), 120))
        self.assertEqual(st["wired"]["route"], "se")
        self.assertEqual(st["user_volume"], 50)
        self.assertEqual(r.route, "se")         # internal routing state untouched
        self.write_bt(raw=64, muted=True)
        st = m.handle_cmd(r, {"cmd": "status"})
        self.assertTrue(st["muted"] and st["user_mute"])
        self.assertEqual(self.mixer_writes, [])

    def test_no_jack_bluetooth_is_not_no_output(self):
        self.mixer["jack status se"] = "none"
        self.mpd()
        self.write_bt()
        r = self.router()
        self.assertEqual(r.route, "off")
        st = m.handle_cmd(r, {"cmd": "status"})
        self.assertEqual((st["route"], st["active"]), ("bluetooth", True))
        self.assertEqual((st["wired"]["route"], st["wired"]["active"], st["wired"]["muted"]), ("off", False, True))

    def test_wired_top_level_unchanged(self):
        r = self.router()
        st = m.handle_cmd(r, {"cmd": "status"})
        self.assertEqual((st["route"], st["active"], st["volume"]), ("se", True, 50))
        self.assertNotIn("wired", st)

    # --- wired stays the old path
    def assert_wired_up(self, r):
        st = m.handle_cmd(r, {"cmd": "vol", "op": "up", "n": 1})
        self.assertEqual(self.mixer_writes, [("master volume", 51)])
        self.assertEqual(st["user_volume"], 51)
        self.assertEqual(st["volume_target"], "wired")
        self.assertEqual(st["bt_volume"], None)
        self.assertFalse([c for c in self.bt_calls if len(c) > 2])

    def test_no_bluetooth_file_is_wired(self):
        self.assert_wired_up(self.router())

    def test_disconnected_is_wired(self):
        self.write_bt(connected=False)
        self.assert_wired_up(self.router())

    def test_bt_output_disabled_is_wired(self):
        self.mpd(bt_enabled=False)
        self.write_bt()
        self.assert_wired_up(self.router())

    def test_mpd_unreachable_is_wired(self):
        self.write_bt()
        with mock.patch.object(m, "MPD_PORT", 1):
            self.assert_wired_up(self.router())

    def test_target_wired_forces_dac(self):
        self.mpd()
        self.write_bt()
        r = self.router()
        m.handle_cmd(r, {"cmd": "vol", "op": "up", "n": 1, "target": "wired"})
        self.assertEqual(self.mixer_writes, [("master volume", 51)])
        self.assertEqual(self.bt_raw, 16)

    def test_target_bluetooth_without_headphone_errors(self):
        r = self.router()
        with self.assertRaises(ValueError):
            m.handle_cmd(r, {"cmd": "vol", "op": "up", "target": "bluetooth"})
        self.assertEqual(self.mixer_writes, [])

    def test_wired_snapshot_only_adds_fields(self):
        r = self.router()
        st = r.snapshot()
        for k in ("volume", "user_volume", "volume_cap", "muted", "route", "active"):
            self.assertIn(k, st)
        self.assertEqual(st["volume_target"], "wired")


if __name__ == "__main__":
    unittest.main()
