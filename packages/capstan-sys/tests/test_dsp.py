#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys dsp verbs against a fake MPD (TCP, protocol subset) and a fake capstan-dsp plugin list."""
from __future__ import annotations

import contextlib
import importlib.machinery
import os
import importlib.util
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import capstan_dsp as cd  # noqa: E402

loader = importlib.machinery.SourceFileLoader("capstan_sys", str(HERE / "capstan-sys"))
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(m)

ALL_CAPS = ["dsee", "eq", "eq.am2", "limiter", "normalizer", "normalizer.gentle", "phase"]


class FakeTimer:
    """threading.Timer stand-in: records (delay, fn); the test fires it by hand."""

    def __init__(self, log, delay, fn):
        self.log, self.delay, self.fn, self.cancelled, self.daemon = log, delay, fn, False, False

    def start(self):
        self.log.append(self)

    def cancel(self):
        self.cancelled = True


class FakeMPD:
    """Enough of MPD for capstan-sys: status, outputs, enable/disableoutput, replay_gain_mode, command lists."""

    def __init__(self, with_outputs=True):
        self.state = "stop"
        self.audio = ""
        self.song_format = ""
        self.song_file = ""
        self.rg_mode = "off"
        self.outputs = [["bitperfect", True], ["dsp", False]] if with_outputs else [["My ALSA", True]]
        # MPD attributes on output 0 (bitperfect). None = not reported; "" = cleared (native).
        self.allowed_formats = None
        self.error = ""
        self.elapsed = "12.000"
        self.song_pos = 6
        self.duration = None          # status duration (s); None = not reported
        # MPD 0.24 race: an output switch while playing leaves the new output unopened at the track's
        # reopen, and MPD pauses itself with this error (Player::OpenOutput).
        self.race_on_live_switch = False
        self.resume_failures = 0      # the next N "pause 0" fail to open the output
        self.log = []
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self.client, args=(conn,), daemon=True).start()

    def answer(self, line):
        cmd, _, arg = line.partition(" ")
        if cmd == "status":
            out = f"volume: -1\nstate: {self.state}\nreplay_gain_mode: {self.rg_mode}\n"
            if self.state != "stop":
                out += f"song: {self.song_pos}\nsongid: {self.song_pos + 1000}\nelapsed: {self.elapsed}\n"
                if self.duration is not None:
                    out += f"duration: {self.duration:.3f}\n"
            if self.error:
                out += f"error: {self.error}\n"
            return out + (f"audio: {self.audio}\n" if self.audio and self.state != "stop" else "")
        if cmd == "outputs":
            chunks = []
            for i, (n, e) in enumerate(self.outputs):
                chunk = f"outputid: {i}\noutputname: {n}\nplugin: x\noutputenabled: {int(e)}\n"
                if n == "bitperfect" and self.allowed_formats is not None:
                    chunk += f"attribute: allowed_formats={self.allowed_formats}\n"
                chunks.append(chunk)
            return "".join(chunks)
        if cmd == "currentsong":
            if self.state == "stop" or not (self.song_file or self.song_format):
                return ""
            out = ""
            if self.song_file:
                out += f"file: {self.song_file}\n"
            if self.song_format:
                out += f"Format: {self.song_format}\n"
            return out
        if cmd == "outputset":
            # outputset <id> <name> <value>
            parts = arg.split(" ", 2)
            if len(parts) < 2:
                raise ValueError(arg)
            oid, name, value = parts[0], parts[1], parts[2] if len(parts) > 2 else ""
            if value.startswith('"') and value.endswith('"'):
                value = value[1:-1].replace('\\"', '"').replace('\\\\', '\\')
            if self.outputs[int(oid)][0] == "bitperfect" and name == "allowed_formats":
                self.allowed_formats = value
            return ""
        if cmd in ("enableoutput", "disableoutput"):
            self.outputs[int(arg)][1] = cmd == "enableoutput"
            if self.race_on_live_switch and self.state == "play" and cmd == "enableoutput":
                self.state, self.error = "pause", "Failed to open audio output"
            return ""
        if cmd == "pause":
            if self.state == "stop":
                return ""
            if arg == "1" or (arg == "" and self.state == "play"):
                self.state = "pause"
            else:
                if self.resume_failures:
                    self.resume_failures -= 1
                    self.state, self.error = "pause", "Failed to open audio output"
                else:
                    self.state = "play"
            return ""
        if cmd == "clearerror":
            self.error = ""
            return ""
        if cmd == "seekcur":
            if self.state == "stop":
                raise ValueError("not playing")
            self.elapsed = f"{float(arg):.3f}"
            return ""
        if cmd == "seekid":
            sid, t = arg.split()
            if self.state == "stop":
                raise ValueError("not playing")
            self.song_pos, self.elapsed = int(sid) - 1000, f"{float(t):.3f}"
            return ""
        if cmd == "replay_gain_mode":
            if arg not in cd.RG_MODES:
                raise ValueError(arg)
            self.rg_mode = arg
            return ""
        raise ValueError(cmd)

    def client(self, conn):
        f = conn.makefile("rwb")
        f.write(b"OK MPD 0.24.0\n")
        f.flush()
        batch = None
        for raw in f:
            line = raw.decode().rstrip("\n")
            self.log.append(line)
            if line == "command_list_begin":
                batch = []
                continue
            if batch is not None and line != "command_list_end":
                batch.append(line)
                continue
            lines, batch = (batch, None) if line == "command_list_end" else ([line], None)
            try:
                f.write("".join(self.answer(x) for x in lines).encode() + b"OK\n")
            except (ValueError, IndexError) as e:
                f.write(f"ACK [5@0] {{}} {e}\n".encode())
            f.flush()
        conn.close()

    def enabled(self):
        return [n for n, e in self.outputs if e]

    def close(self):
        self.srv.close()


class FakeRun:
    def __init__(self, caps):
        self.caps = caps
        self.calls = []
        self.fail_restart = False

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[0].endswith("capstan-dsp"):
            return subprocess.CompletedProcess(argv, 0, json.dumps({"abi": 1, "capabilities": self.caps}), "")
        if argv[0] == "systemctl":
            return subprocess.CompletedProcess(argv, 1 if self.fail_restart else 0, "", "boom")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def named(self, prog):
        return [c for c in self.calls if c[0] == prog]


class DspTest(unittest.TestCase):
    caps = ALL_CAPS
    outputs = True

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        (Path(self.root) / "etc/capstan").mkdir(parents=True)
        (Path(self.root) / "etc/capstan/user.conf").write_text("CAPSTAN_USER=walkman\n")
        self.mpd = FakeMPD(self.outputs)
        self.run_ = FakeRun(list(self.caps))
        self.d = cd.Dsp(root=self.root, mpd_targets=[("tcp", ("127.0.0.1", self.mpd.port))], run=self.run_,
                        retry_s=0.5)
        self.timers = []
        self.d.timer = lambda delay, fn: FakeTimer(self.timers, delay, fn)
        self.s = m.Sys.__new__(m.Sys)
        self.s._dsp = self.d

    def tearDown(self):
        self.mpd.close()
        self._t.cleanup()

    def cmd(self, op, value=None, **kw):
        return m.handle_cmd(self.s, {"cmd": "dsp", "op": op, "value": value, **kw})

    def chain(self):
        return dict(line.split("=", 1) for line in (Path(self.root + cd.CHAIN_FILE).read_text().splitlines())
                    if not line.startswith("#"))

    def disable_dsd_gain(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text(
            "[dsd]\nnative_btl = off\npcm_gain_db = 0\n"
        )


class Status(DspTest):
    def test_default_is_bitperfect(self):
        st = self.cmd("status")
        self.assertTrue(st["ok"])
        self.assertTrue(st["bitperfect"])
        self.assertEqual(st["replaygain"], {"mode": "off", "preamp": 0.0, "fallback": 0.0, "limit": True})
        self.assertEqual(st["phase"], {"preset": "off"})
        self.assertEqual(st["normalizer"], {"preset": "off"})
        self.assertEqual(st["eq"]["enabled"], False)
        self.assertEqual(st["eq"]["engine"], "eq.am2")
        self.assertEqual(st["capabilities"], ALL_CAPS)
        self.assertEqual((st["mpd"], st["output"], st["dsd"]), (True, "bitperfect", False))
        self.assertFalse(st["dsd_native_btl"])
        self.assertEqual(st["dsd_mode"], "pcm")
        self.assertEqual(st["dsd_gain_db"], 3.0)

    def test_mpd_down(self):
        self.mpd.close()
        self.d._targets = [("tcp", ("127.0.0.1", 1))]
        st = self.cmd("status")
        self.assertTrue(st["ok"])
        self.assertFalse(st["mpd"])
        self.assertIsNone(st["output"])


class ReplayGain(DspTest):
    def test_mode_live_and_saved(self):
        st = self.cmd("replaygain", "album")
        self.assertEqual(self.mpd.rg_mode, "album")
        self.assertTrue(st["applied_live"])
        self.assertFalse(st["bitperfect"])
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])  # RG is MPD's own gain: no output switch
        snippet = Path(self.root + cd.RG_SNIPPET).read_text()
        self.assertIn('replaygain "album"', snippet)
        self.assertEqual(cd.Dsp(root=self.root).load()["replaygain"]["mode"], "album")
        self.assertTrue(self.cmd("replaygain", "off")["bitperfect"])
        with self.assertRaises(ValueError):
            self.cmd("replaygain", "loud")

    def test_preamp_snippet_and_restart(self):
        st = self.cmd("replaygain-preamp", 3.0)
        self.assertTrue(st["ok"] and st["mpd_restarted"])
        st = self.cmd("replaygain-fallback", -6.5)
        snippet = Path(self.root + cd.RG_SNIPPET).read_text()
        self.assertIn('replaygain_preamp "3.0"', snippet)
        self.assertIn('replaygain_missing_preamp "-6.5"', snippet)
        self.assertIn('replaygain_limit "yes"', snippet)
        self.assertEqual(self.run_.named("systemctl")[-1],
                         ["systemctl", "--user", "-M", "walkman@", "restart", "mpd.service"])
        self.assertEqual(st["replaygain"]["fallback"], -6.5)

    def test_preamp_busy_while_playing(self):
        self.mpd.state = "play"
        st = self.cmd("replaygain-preamp", 3.0)
        self.assertEqual((st["ok"], st["busy"], st["exit"]), (False, True, 3))
        self.assertFalse(Path(self.root + cd.RG_SNIPPET).exists())
        self.assertEqual(self.run_.named("systemctl"), [])
        self.mpd.state = "pause"
        self.assertTrue(self.cmd("replaygain-preamp", 3.0)["ok"])

    def test_preamp_range(self):
        for bad in (15.5, -16, float("nan")):
            with self.assertRaises(ValueError):
                self.cmd("replaygain-preamp", bad)

    def test_mpd_down_no_restart(self):
        self.mpd.close()
        self.d._targets = [("tcp", ("127.0.0.1", 1))]
        st = self.cmd("replaygain-preamp", 2.0)
        self.assertTrue(st["ok"])
        self.assertFalse(st["mpd_restarted"])
        self.assertEqual(self.run_.named("systemctl"), [])


class Effects(DspTest):
    def test_phase_switches_to_dsp_when_stopped(self):
        st = self.cmd("phase", "b-normal")
        self.assertTrue(st["ok"] and st["output_switched"])
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.assertFalse(st["bitperfect"])
        self.assertEqual(st["phase"], {"preset": "b-normal"})
        self.assertEqual(self.chain()["phase"], "b-normal")
        self.assertIn(["pkill", "-HUP", "-x", "capstan-dsp"], self.run_.calls)
        # disable first, then enable, in one command list (both use the same hw device)
        i = self.mpd.log.index("command_list_begin")
        self.assertEqual(self.mpd.log[i + 1:i + 3], ["disableoutput 0", "enableoutput 1"])
        st = self.cmd("phase", "off")
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertTrue(st["bitperfect"])

    def test_first_effect_while_playing_is_busy(self):
        self.mpd.state, self.mpd.audio = "play", "44100:16:2"
        st = self.cmd("normalizer", "on")
        self.assertEqual((st["ok"], st["busy"], st["exit"]), (False, True, 3))
        self.assertEqual(st["normalizer"], {"preset": "off"})  # not saved
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_changes_on_dsp_path_are_seamless(self):
        self.cmd("eq", "on")
        self.mpd.state, self.mpd.audio = "play", "96000:24:2"
        st = self.cmd("phase", "a-high")  # already on dsp: chain reload only
        self.assertTrue(st["ok"])
        self.assertEqual(self.chain()["phase"], "a-high")
        st = self.cmd("eq-band", -3.5, band="1k")
        self.assertEqual(st["eq"]["bands"][5], -3.5)
        self.assertEqual(self.chain()["eq_bands"], "0,0,0,0,0,-3.5,0,0,0,0")
        self.cmd("phase", "off")
        st = self.cmd("eq", "off")  # last effect off while playing: allowed, the switch waits
        self.assertTrue(st["ok"] and st["bitperfect"])
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.assertEqual(self.chain()["eq"], "off")  # capstan-dsp passes through untouched meanwhile
        self.mpd.state = "pause"
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))
        c.close()
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_dsd_forces_bitperfect(self):
        self.disable_dsd_gain()
        self.cmd("normalizer", "gentle")
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.mpd.state, self.mpd.audio = "play", "dsd64:2"
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))  # even while playing
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        st = self.cmd("status")
        self.assertTrue(st["dsd"] and st["dsd_forced"])
        st = self.cmd("phase", "c-low")  # changing effects during DSD: saved, output stays bitperfect
        self.assertTrue(st["ok"])
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.mpd.audio = "44100:16:2"  # next track is PCM: back to dsp at the track boundary
        self.assertTrue(self.d.reconcile(c))
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        c.close()

    def test_normalizer_modes_and_values(self):
        self.assertEqual(self.cmd("normalizer", "gentle")["normalizer"], {"preset": "gentle"})
        self.assertEqual(self.chain()["normalizer"], "gentle")
        with self.assertRaises(ValueError):
            self.cmd("normalizer", "loud")
        with self.assertRaises(ValueError):
            self.cmd("phase", "a-standard")

    def test_eq_bands(self):
        st = self.cmd("eq-bands", [1, 2, 3, 4, 5, -5, -4.5, 0, 0.5, 10])
        self.assertEqual(st["eq"]["bands"], [1, 2, 3, 4, 5, -5, -4.5, 0, 0.5, 10])
        self.assertEqual(st["eq"]["preset"], "custom")
        self.assertFalse(st["eq"]["enabled"])  # bands alone don't switch the EQ on
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        for bad in ([0.3] + [0] * 9, [11] + [0] * 9, [0] * 9):
            with self.assertRaises(ValueError):
                self.cmd("eq-bands", bad)
        with self.assertRaises(ValueError):
            self.cmd("eq-band", 1, band="440")
        st = self.cmd("eq-band", 2, band="16000")
        self.assertEqual(st["eq"]["bands"][9], 2)

    def test_restore(self):
        self.cmd("replaygain", "track")
        self.cmd("phase", "b-low")
        self.mpd.rg_mode = "off"
        self.mpd.outputs = [["bitperfect", True], ["dsp", False]]  # as after an MPD restart
        Path(self.root + cd.CHAIN_FILE).unlink()
        st = self.cmd("restore")
        self.assertTrue(st["ok"])
        self.assertEqual(self.mpd.rg_mode, "track")
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.assertEqual(self.chain()["phase"], "b-low")


class Dsee(DspTest):
    def setUp(self):
        super().setUp()
        self.host = Path(self.root) / "host-status.json"
        os.environ["CAPSTAN_DSP_STATUS"] = str(self.host)

    def tearDown(self):
        os.environ.pop("CAPSTAN_DSP_STATUS", None)
        super().tearDown()

    def host_says(self, active, pid=None, name="dsee-am2"):
        self.host.write_text(json.dumps({"pid": pid or os.getpid(), "rate": 44100, "out_rate": 176400,
                                         "chain": False, "track_events": True,
                                         "source": {"name": name, "state": {"enabled": True, "active": active}}}))

    def test_on_off(self):
        st = self.cmd("status")
        self.assertEqual(st["dsee"], {"enabled": False, "active": False})
        st = self.cmd("dsee", "on")
        self.assertTrue(st["ok"] and st["output_switched"])
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.assertFalse(st["bitperfect"])
        self.assertEqual(st["dsee"], {"enabled": True, "active": False})  # no host running yet
        self.assertEqual((self.chain()["dsee"], self.chain()["dsee_out"]), ("on", "4"))
        self.assertIn(["pkill", "-HUP", "-x", "capstan-dsp"], self.run_.calls)
        self.assertTrue(json.loads(Path(self.root + cd.STATE_FILE).read_text())["dsee"])
        st = self.cmd("dsee", "off")
        self.assertTrue(st["bitperfect"])
        self.assertEqual(self.chain()["dsee"], "off")
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_active_follows_the_host(self):
        self.cmd("dsee", "on")
        self.host_says(True)
        self.assertEqual(self.cmd("status")["dsee"], {"enabled": True, "active": True})
        self.host_says(False)  # e.g. a hi-res track: on, but not processing
        self.assertFalse(self.cmd("status")["dsee"]["active"])
        self.host_says(True, name="other-source")
        self.assertFalse(self.cmd("status")["dsee"]["active"])
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.host_says(True, pid=dead.pid)  # a stale file from a host that is gone
        self.assertFalse(self.cmd("status")["dsee"]["active"])
        self.host.write_text("{not json")
        self.assertFalse(self.cmd("status")["dsee"]["active"])

    def test_on_while_playing_is_busy_and_with_other_effects_seamless(self):
        self.mpd.state, self.mpd.audio = "play", "44100:16:2"
        st = self.cmd("dsee", "on")
        self.assertEqual((st["ok"], st["busy"], st["exit"]), (False, True, 3))
        self.assertFalse(st["dsee"]["enabled"])
        self.mpd.state = "stop"
        self.cmd("eq", "on")
        self.mpd.state = "play"
        st = self.cmd("dsee", "on")  # already on the dsp output: the host applies it at the next track
        self.assertTrue(st["ok"])
        self.assertEqual(self.chain()["dsee"], "on")

    def test_dsd_still_forces_bitperfect(self):
        self.disable_dsd_gain()
        self.cmd("dsee", "on")
        self.mpd.state, self.mpd.audio = "play", "dsd64:2"
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))
        c.close()
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        st = self.cmd("status")
        self.assertTrue(st["dsd_forced"])
        self.assertFalse(st["dsee"]["active"])


class NoSonyPlugins(DspTest):
    caps = ["eq", "limiter"]

    def test_unavailable(self):
        for op, val, cap in (("phase", "a-low", "phase"), ("normalizer", "on", "normalizer"),
                             ("normalizer", "gentle", "normalizer.gentle"), ("dsee", "on", "dsee")):
            st = self.cmd(op, val)
            self.assertEqual((st["ok"], st["unavailable"], st["exit"]), (False, cap, 4))
        st = self.cmd("eq", "on")  # the public EQ is enough
        self.assertTrue(st["ok"])
        self.assertEqual(st["eq"]["engine"], "eq")
        self.assertTrue(self.cmd("phase", "off")["ok"])  # off never needs the plugin
        self.assertTrue(self.cmd("dsee", "off")["ok"])
        self.assertIn("/var/lib/capstan/vendor/dsee/", self.cmd("dsee", "on")["error"])


class Vinyl(DspTest):
    """Vinyl Processor as a standalone sound adjustment (no presets/signatures since 0.1.0-18)."""
    caps = ALL_CAPS + ["vinyl"]

    def add_vinyl_file(self, good=True):
        path = Path(self.root + cd.VINYL_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not the player's file")
        if good:  # tests never hold Sony's file: pretend this one is it
            import hashlib
            self.addCleanup(setattr, cd, "VINYL_SHA256", cd.VINYL_SHA256)
            cd.VINYL_SHA256 = hashlib.sha256(path.read_bytes()).hexdigest()

    def test_default_off_no_signature_keys(self):
        st = self.cmd("status")
        self.assertEqual(st["vinyl"], {"type": 0, "preferred_type": 1, "available": False})
        self.assertEqual(st["active_effects"], [])
        self.assertTrue(st["bitperfect"])
        for k in ("signature", "auto", "signature_modified", "trim_db"):
            self.assertNotIn(k, st)
        self.assertFalse(hasattr(cd, "SIGNATURES"))
        self.assertEqual(self.chain() if Path(self.root + cd.CHAIN_FILE).exists() else {}, {})

    def test_needs_the_file(self):
        st = self.cmd("vinyl", "1")
        self.assertEqual((st["ok"], st["unavailable"], st["exit"]), (False, "vinyl", 4))
        self.assertIn("vinylcoeff.csv", st["error"])
        self.add_vinyl_file(good=False)
        self.assertEqual(self.cmd("vinyl", "on")["unavailable"], "vinyl")
        self.assertTrue(self.cmd("vinyl", "off")["ok"])  # off never needs the file

    def test_types_on_off_and_trim(self):
        self.add_vinyl_file()
        st = self.cmd("vinyl", "on")
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["vinyl"], {"type": 1, "preferred_type": 1, "available": True})
        self.assertEqual(st["active_effects"], ["vinyl:1"])
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.assertEqual((self.chain()["vinyl"], self.chain()["trim_db"]), ("1", "0"))
        st = self.cmd("vinyl", "14")
        self.assertEqual((st["vinyl"]["type"], st["vinyl"]["preferred_type"]), (14, 14))
        self.assertEqual(self.chain()["trim_db"], "-0.2")  # applied automatically, not in status
        self.assertNotIn("trim_db", st)
        st = self.cmd("vinyl", "off")
        self.assertEqual(st["vinyl"], {"type": 0, "preferred_type": 14, "available": True})
        self.assertEqual((self.chain()["vinyl"], self.chain()["trim_db"]), ("off", "0"))
        self.assertTrue(st["bitperfect"])
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        st = self.cmd("vinyl", "on")  # back on with the last type
        self.assertEqual(st["active_effects"], ["vinyl:14"])
        self.assertEqual(cd.Dsp(root=self.root).load()["vinyl_type"], 14)  # persisted
        st = self.cmd("vinyl", 7)  # socket int
        self.assertEqual((st["active_effects"], self.chain()["trim_db"]), (["vinyl:7"], "0"))
        self.assertEqual(self.cmd("vinyl", True)["vinyl"]["type"], 7)
        self.assertEqual(self.cmd("vinyl", False)["vinyl"]["type"], 0)
        self.assertEqual(self.cmd("vinyl", 1)["vinyl"]["type"], 1)  # 1 is a type, not "on"
        for bad in (5, 8, 13, 0.5, 20, "x", None):
            with self.assertRaises(ValueError, msg=bad):
                self.cmd("vinyl", bad)

    def test_with_other_effects(self):
        self.add_vinyl_file()
        self.cmd("dsee", "on")
        self.cmd("phase", "b-normal")
        st = self.cmd("vinyl", "3")
        self.assertEqual(st["active_effects"], ["dsee", "phase:b-normal", "vinyl:3"])
        c = self.chain()
        self.assertEqual((c["phase"], c["dsee"], c["vinyl"]), ("b-normal", "on", "3"))

    def test_busy_while_playing_bitperfect(self):
        self.add_vinyl_file()
        self.mpd.state, self.mpd.audio = "play", "44100:16:2"
        st = self.cmd("vinyl", "1")
        self.assertEqual((st["ok"], st["busy"], st["exit"]), (False, True, 3))
        self.assertEqual(self.cmd("status")["vinyl"]["type"], 0)
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.mpd.state = "pause"
        self.assertTrue(self.cmd("vinyl", "1")["ok"])
        self.mpd.state = "play"  # already on dsp: changing type is seamless
        self.assertEqual(self.cmd("vinyl", "9")["vinyl"]["type"], 9)

    def test_state_from_signature_builds(self):
        Path(self.root + cd.STATE_DIR).mkdir(parents=True, exist_ok=True)
        Path(self.root + cd.STATE_FILE).write_text(json.dumps(
            {"signature": "sony-vinyl", "signature_auto": {"sony-vinyl": True}, "phase": "b-normal",
             "vinyl": 7, "vinyl_type": 7}))
        st = self.cmd("status")
        self.assertEqual(st["active_effects"], ["phase:b-normal", "vinyl:7"])  # effects stay as saved
        self.assertNotIn("signature", st)
        self.add_vinyl_file()
        self.cmd("vinyl", "off")
        saved = json.loads(Path(self.root + cd.STATE_FILE).read_text())
        self.assertNotIn("signature", saved)
        self.assertNotIn("signature_auto", saved)

    def test_removed_verbs(self):
        p = m.parse_argv
        self.assertEqual(p(["dsp", "vinyl", "off"])[1], {"cmd": "dsp", "op": "vinyl", "value": "off"})
        self.assertEqual(p(["dsp", "vinyl", "on"])[1], {"cmd": "dsp", "op": "vinyl", "value": "on"})
        self.assertEqual(p(["dsp", "vinyl", "14"])[1], {"cmd": "dsp", "op": "vinyl", "value": "14"})
        for bad in (["dsp", "signature", "list"], ["dsp", "signature", "set", "sony-analog"], ["dsp", "auto", "on"],
                    ["dsp", "vinyl"], ["dsp", "vinyl", "8"], ["dsp", "vinyl", "20"], ["dsp", "vinyl", "0"]):
            with self.assertRaises(ValueError, msg=bad):
                p(bad)
        for op, kw in (("signature", {"action": "list"}), ("auto", {"auto": True})):
            with self.assertRaises(ValueError):
                self.cmd(op, **kw)


class NoDspHost(DspTest):
    caps = []

    def test_everything_unavailable(self):
        self.assertEqual(self.cmd("eq", "on")["unavailable"], "eq")
        st = self.cmd("status")
        self.assertEqual(st["capabilities"], [])
        self.assertIsNone(st["eq"]["engine"])
        self.assertTrue(self.cmd("replaygain", "album")["ok"])  # ReplayGain is MPD's own


class MissingOutputs(DspTest):
    outputs = False

    def test_reports_missing_outputs(self):
        st = self.cmd("phase", "a-low")
        self.assertTrue(st["ok"])  # saved; the output switch can't happen until mpd.conf has the outputs
        self.assertFalse(st["output_switched"])
        self.assertIsNone(st["output"])


class Cli(unittest.TestCase):
    def test_parse(self):
        p = m.parse_argv
        self.assertEqual(p(["dsp", "status"])[1], {"cmd": "dsp", "op": "status"})
        self.assertEqual(p(["dsp", "replaygain", "auto"])[1]["value"], "auto")
        self.assertEqual(p(["dsp", "replaygain", "fallback", "-7.25"])[1], {"cmd": "dsp", "op": "replaygain-fallback",
                                                                          "value": -7.2})
        self.assertEqual(p(["dsp", "phase", "c-high"])[1]["value"], "c-high")
        self.assertEqual(p(["dsp", "eq", "bands", *["0.5"] * 10])[1]["value"], [0.5] * 10)
        self.assertEqual(p(["dsp", "dsee", "on"])[1], {"cmd": "dsp", "op": "dsee", "value": "on"})
        self.assertEqual(p(["dsp", "dsee", "off"])[1]["value"], "off")
        self.assertEqual(p(["dsp", "dsd-native"])[1], {"cmd": "dsp", "op": "dsd-native", "value": "get"})
        self.assertEqual(p(["dsp", "dsd-native", "btl"])[1]["value"], "btl")
        self.assertEqual(p(["dsp", "dsd-native", "off"])[1]["value"], "off")
        self.assertEqual(p(["dsp", "dsd-native", "se"])[1]["value"], "se")
        self.assertEqual(p(["dsp", "dsd-native", "both"])[1]["value"], "both")
        self.assertEqual(p(["dsp", "dsd-apply"])[1], {"cmd": "dsp", "op": "dsd-apply"})
        self.assertEqual(p(["dsp", "dsd-gain"])[1], {"cmd": "dsp", "op": "dsd-gain", "value": "get"})
        self.assertEqual(p(["dsp", "dsd-gain", "off"])[1]["value"], "off")
        self.assertEqual(p(["dsp", "dsd-gain", "3"])[1]["value"], 3.0)
        self.assertEqual(p(["dsp", "dsd-gain", "0"])[1]["value"], 0.0)
        for bad in (["dsp"], ["dsp", "phase", "a-standard"], ["dsp", "normalizer", "high"],
                    ["dsp", "replaygain", "preamp", "20"], ["dsp", "eq", "band", "1", "0.3"],
                    ["dsp", "replaygain", "loud"], ["dsp", "eq", "bands", "1"], ["dsp", "dsee", "4x"],
                    ["dsp", "dsee"], ["dsp", "dsd-native", "dop"], ["dsp", "dsd-apply", "now"],
                    ["dsp", "dsd-gain", "7"], ["dsp", "dsd-gain", "on"]):
            with self.assertRaises(ValueError, msg=bad):
                p(bad)

    def test_exit_codes(self):
        for st, rc in (({"ok": True}, 0), ({"ok": False, "busy": True, "exit": 3}, 3),
                       ({"ok": False, "unavailable": "phase", "exit": 4}, 4), ({"ok": False}, 1)):
            with contextlib.redirect_stdout(io.StringIO()):
                orig = m.send_socket
                m.send_socket = lambda req, timeout=2.0, st=st: st
                try:
                    self.assertEqual(m.client_or_direct({"cmd": "dsp", "op": "status"}), rc)
                finally:
                    m.send_socket = orig


class BitPerfectConfig(unittest.TestCase):
    """The packaged MPD config must not touch the samples on the bitperfect output."""

    @staticmethod
    def blocks(text):
        out, cur = [], None
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if line.startswith("audio_output"):
                cur = {}
            elif line == "}" and cur is not None:
                out.append(cur)
                cur = None
            elif line and cur is not None:
                k, v = line.split(None, 1)
                cur[k] = v.strip('"')
            elif line:
                self_line = line  # anything outside a block (e.g. replaygain) fails below
                out.append({"_global": self_line})
        return out

    def test_outputs_snippet(self):
        blocks = self.blocks((HERE.parent / "capstan-audio" / "mpd-outputs.conf").read_text())
        self.assertEqual([b.get("name") for b in blocks], ["bitperfect", "dsp", "lowpower", "remaster"])
        bp, dsp, lp, rm = blocks
        self.assertEqual(bp, {"type": "alsa", "name": "bitperfect", "device": "hw:imxaudiocxd3778,0",
                              "mixer_type": "none", "dop": "no", "auto_resample": "no", "auto_channels": "no",
                              "auto_format": "no",
                              "allowed_formats": "352800:32:2 *:16:* *:24:* *:32:* *:f:*",
                              "stop_dsd_silence": "yes"})
        # low-power: same DAC through the M7, untouched samples, off until capstan-sys selects it
        self.assertEqual(lp["device"], "hw:imxaudiocxd3778,2")
        self.assertEqual(lp["enabled"], "no")
        for k in ("mixer_type",):
            self.assertEqual(lp[k], "none")
        for k in ("dop", "auto_resample", "auto_channels", "auto_format"):
            self.assertEqual(lp[k], "no", k)
        self.assertNotIn("use_mmap", lp)
        self.assertGreaterEqual(int(lp["buffer_time"]), 4 * int(lp["period_time"]))
        self.assertEqual((int(lp["buffer_time"]) / 1e6, int(lp["period_time"]) / 1e6),
                         (cd.LP_BUFFER_S, cd.LP_PERIOD_S))             # the MPD drain timeout follows these
        self.assertEqual(dsp, {"type": "pipe", "name": "dsp", "command": "/usr/bin/capstan-dsp", "format": "*:32:2",
                               "mixer_type": "none", "enabled": "no"})
        # DSD Remastering: the 8fs upsampler pipe, opt-in, never enabled by capstan-sys's own selection
        self.assertEqual(rm, {"type": "pipe", "name": "remaster", "command": "/usr/bin/capstan-remaster",
                              "format": "*:32:2", "mixer_type": "none", "enabled": "no"})

    def test_packaged_mpd_conf(self):
        conf = (HERE.parent / "capstan-mpd" / "mpd.conf").read_text().splitlines()
        live = [x.strip() for x in conf if x.strip() and not x.strip().startswith("#")]
        for line in live:
            self.assertFalse(line.startswith(("replaygain", "volume_normalization", "mixer_type")), line)


class AllowedFormats(unittest.TestCase):
    """MPD 0.24 AlsaOutputPlugin::BestMatch + AudioFormat::MatchMask/ApplyMask, applied to our list.

    First matching mask wins; if none match, MPD uses the first entry (haystack.front()), not a
    'closest' format. A mask matches only when applying it would leave the source format unchanged
    (wildcards: rate 0, format UNDEFINED, channels 0). That is how PCM stays bit-perfect while DSD,
    which matches no PCM mask, falls back to 352800:32:2.
    """

    LIST = cd.DSD_PCM_ALLOWED_FORMATS.split()

    @staticmethod
    def parse(item):
        rate, fmt, ch = item.split(":")
        fmts = {"*": None, "16": "16", "24": "24", "32": "32", "f": "f", "dsd": "dsd"}
        return (0 if rate == "*" else int(rate), fmts[fmt], 0 if ch == "*" else int(ch))

    def apply(self, src, mask):
        srate, sfmt, sch = src
        mrate, mfmt, mch = mask
        return (mrate or srate, sfmt if mfmt is None else mfmt, mch or sch)

    def match(self, src, mask):
        return self.apply(src, mask) == src

    def best(self, src_s):
        src = self.parse(src_s)
        masks = [self.parse(i) for i in self.LIST]
        for m in masks:
            if self.match(src, m):
                return self.apply(src, m)
        return self.apply(src, masks[0])  # haystack.front()

    def test_list_order(self):
        self.assertEqual(self.LIST[0], "352800:32:2")
        self.assertEqual(self.LIST[1:], ["*:16:*", "*:24:*", "*:32:*", "*:f:*"])

    def test_pcm_is_untouched(self):
        # Rates the CXD3778GF actually takes (docs/AUDIO.md), at 16, 24 and 32 bit, stereo.
        rates = (11025, 22050, 44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000)
        for rate in rates:
            for fmt in ("16", "24", "32"):
                src = f"{rate}:{fmt}:2"
                self.assertEqual(self.best(src), self.parse(src), src)

    def test_mono_and_float_pcm_are_untouched(self):
        self.assertEqual(self.best("44100:16:1"), self.parse("44100:16:1"))
        self.assertEqual(self.best("48000:f:2"), self.parse("48000:f:2"))

    def test_dsd64_and_dsd128_become_352800_32_2(self):
        # MPD counts DSD in bytes, not bits: DSD64 is 352800, DSD128 is 705600. dsd2pcm emits one
        # PCM sample per DSD byte (S24_P32), then resamples if the chosen rate differs. 705.6 kHz
        # is not a rate the DAC takes, so both fall back to 352.8 kHz / 32 (lossless pad from S24).
        for src in ("352800:dsd:2", "705600:dsd:2"):
            self.assertEqual(self.best(src), self.parse("352800:32:2"), src)

    def test_dsd_does_not_match_a_pcm_wildcard(self):
        dsd64 = self.parse("352800:dsd:2")
        for item in self.LIST:
            self.assertFalse(self.match(dsd64, self.parse(item)), item)


class DsdNative(DspTest):
    def setUp(self):
        super().setUp()
        self.d._jack_btl = "none"
        (Path(self.root) / "etc/capstan/audio.conf").write_text(
            "[volume]\nstartup_cap = 60\n\n[dsd]\nnative_btl = off\n"
        )

    def test_converted_dsd_still_forces_bitperfect(self):
        self.disable_dsd_gain()
        # After allowed_formats, status audio is PCM; currentsong Format is still dsd128:2.
        self.cmd("normalizer", "gentle")
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.mpd.state, self.mpd.audio = "play", "352800:32:2"
        self.mpd.song_format, self.mpd.song_file = "dsd128:2", "Music/Clique/01-This Town.dsf"
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        st = self.cmd("status")
        self.assertTrue(st["dsd"] and st["dsd_forced"])
        c.close()

    def test_apply_sets_pcm_formats_by_default(self):
        st = self.cmd("dsd-apply")
        self.assertTrue(st["ok"])
        self.assertFalse(st["dsd_native_btl"])
        self.assertEqual(st["dsd_mode"], "pcm")
        self.assertEqual(self.mpd.allowed_formats, cd.DSD_PCM_ALLOWED_FORMATS)
        n = self.mpd.log.count(
            f"outputset 0 allowed_formats {cd.quote(cd.DSD_PCM_ALLOWED_FORMATS)}"
        )
        self.cmd("dsd-apply")
        self.assertEqual(
            self.mpd.log.count(f"outputset 0 allowed_formats {cd.quote(cd.DSD_PCM_ALLOWED_FORMATS)}"),
            n,
        )

    def test_native_clears_formats_only_on_btl(self):
        st = self.cmd("dsd-native", "btl")
        self.assertTrue(st["ok"] and st["dsd_native_btl"])
        self.assertEqual(st["dsd_mode"], "pcm")  # jack is not btl
        self.assertEqual(self.mpd.allowed_formats, cd.DSD_PCM_ALLOWED_FORMATS)
        conf = (Path(self.root) / "etc/capstan/audio.conf").read_text()
        self.assertIn("startup_cap = 60", conf)
        self.assertRegex(conf, r"native_btl\s*=\s*btl")

        self.d._jack_btl = "btl"
        st = self.cmd("dsd-apply")
        self.assertEqual(st["dsd_mode"], "native")
        self.assertEqual(self.mpd.allowed_formats, "")

        self.d._jack_btl = "none"
        st = self.cmd("dsd-apply")
        self.assertEqual(st["dsd_mode"], "pcm")
        self.assertEqual(self.mpd.allowed_formats, cd.DSD_PCM_ALLOWED_FORMATS)

        st = self.cmd("dsd-native", "off")
        self.assertFalse(st["dsd_native_btl"])
        self.d._jack_btl = "btl"
        st = self.cmd("dsd-apply")
        self.assertEqual(st["dsd_mode"], "pcm")

    def test_restore_applies_the_policy(self):
        self.cmd("dsd-native", "btl")
        self.d._jack_btl = "btl"
        self.mpd.allowed_formats = None
        self.mpd.outputs = [["bitperfect", True], ["dsp", False]]
        st = self.cmd("restore")
        self.assertTrue(st["ok"])
        self.assertEqual(self.mpd.allowed_formats, "")
        self.assertEqual(st["dsd_mode"], "native")

    def test_save_creates_the_section_when_missing(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text("[volume]\nstartup_cap = 40\n")
        self.cmd("dsd-native", "btl")
        text = (Path(self.root) / "etc/capstan/audio.conf").read_text()
        self.assertIn("[volume]", text)
        self.assertIn("startup_cap = 40", text)
        self.assertIn("[dsd]", text)
        self.assertRegex(text, r"native_btl\s*=\s*btl")




class DsdGain(DspTest):
    def setUp(self):
        super().setUp()
        self.d._jack_btl = "none"
        (Path(self.root) / "etc/capstan/audio.conf").write_text(
            "[volume]\nstartup_cap = 60\n\n[dsd]\nnative_btl = off\npcm_gain_db = 3\n"
        )

    def test_default_and_verb(self):
        st = self.cmd("status")
        self.assertEqual(st["dsd_gain_db"], 3.0)
        st = self.cmd("dsd-gain", 0)
        self.assertTrue(st["ok"])
        self.assertEqual(st["dsd_gain_db"], 0.0)
        conf = (Path(self.root) / "etc/capstan/audio.conf").read_text()
        self.assertIn("startup_cap = 60", conf)
        self.assertRegex(conf, r"native_btl\s*=\s*off")
        self.assertRegex(conf, r"pcm_gain_db\s*=\s*0.0")
        st = self.cmd("dsd-gain", 6)
        self.assertEqual(st["dsd_gain_db"], 6.0)
        self.assertEqual(self.chain()["dsd_gain_db"], "6")
        with self.assertRaises(ValueError):
            self.cmd("dsd-gain", 6.1)
        with self.assertRaises(ValueError):
            self.cmd("dsd-gain", -0.1)

    def test_dsd_pcm_goes_to_dsp(self):
        self.mpd.state, self.mpd.audio = "play", "352800:32:2"
        self.mpd.song_format, self.mpd.song_file = "dsd128:2", "Music/album/track.dsf"
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        st = self.cmd("status")
        self.assertTrue(st["dsd"])
        self.assertFalse(st["dsd_forced"])
        self.assertEqual(st["dsd_gain_db"], 3.0)
        self.assertEqual(st["output"], "dsp")
        # next track is PCM: back to bitperfect at once
        self.mpd.audio, self.mpd.song_format, self.mpd.song_file = "44100:16:2", "44100:16:2", "Music/a.flac"
        self.assertTrue(self.d.reconcile(c))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        c.close()

    def test_pcm_stays_bitperfect(self):
        self.mpd.state, self.mpd.audio = "play", "44100:16:2"
        self.mpd.song_format, self.mpd.song_file = "44100:16:2", "Music/a.flac"
        c = self.d.mpd()
        self.assertFalse(self.d.reconcile(c))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        c.close()

    def test_native_dsd_is_not_boosted(self):
        self.cmd("dsd-native", "btl")
        self.d._jack_btl = "btl"
        self.cmd("dsd-apply")
        self.mpd.state, self.mpd.audio = "play", "dsd64:2"
        self.mpd.song_format, self.mpd.song_file = "dsd64:2", "Music/album/track.dsf"
        c = self.d.mpd()
        self.assertFalse(self.d.reconcile(c))  # already on bitperfect; stay there
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        st = self.cmd("status")
        self.assertEqual(st["dsd_mode"], "native")
        self.assertEqual(st["dsd_gain_db"], 3.0)
        self.assertTrue(st["dsd"])
        self.assertFalse(st["dsd_forced"])
        c.close()

    def test_zero_keeps_dsd_on_bitperfect(self):
        self.cmd("dsd-gain", 0)
        self.cmd("normalizer", "gentle")
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.mpd.state, self.mpd.audio = "play", "dsd64:2"
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertTrue(self.cmd("status")["dsd_forced"])
        c.close()

    def test_missing_key_defaults_to_three(self):
        (Path(self.root) / "etc/capstan/audio.conf").write_text("[dsd]\nnative_btl = off\n")
        self.assertEqual(self.d.load_dsd_pcm_gain_db(), 3.0)


class OutputSwitchRecovery(DspTest):
    """17 Nov 2026: every DSD <-> PCM track change paused MPD with 'Failed to open audio output'."""

    def setUp(self):
        super().setUp()
        self.logs = []
        self.d.log = self.logs.append
        self.d.sleep = lambda s: None
        self.mpd.race_on_live_switch = True

    def audio_json(self, active):
        p = Path(self.root + cd.AUDIO_STATUS)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"route": "se" if active else "off", "active": active}))

    def test_audio_active_counts_the_idle_sink(self):
        p = Path(self.root + cd.AUDIO_STATUS)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"route": "off", "active": False}))
        self.assertFalse(self.d.audio_active())
        p.write_text(json.dumps({"route": "off", "active": False, "idle_sink": True}))
        self.assertTrue(self.d.audio_active())          # nothing plugged in, DAC path open: playback allowed

    def dsd_playing(self):
        self.mpd.state, self.mpd.audio = "play", "352800:32:2"
        self.mpd.song_format, self.mpd.song_file = "dsd64:2", "Patricia Barber/Clique!/09 - All in Love is Fair.dsf"

    def pcm_next(self):
        self.mpd.audio, self.mpd.song_format = "192000:24:2", "192000:24:2"
        self.mpd.song_file = "Miles Davis/Kind Of Blue/03 - Blue in Green.flac"

    def test_fake_reproduces_the_old_failure(self):
        self.dsd_playing()
        c = self.d.mpd()
        snap = self.d.snapshot(c)
        self.d.select_output(c, snap["outputs"], "dsp")   # the old plain switch
        c.close()
        self.assertEqual((self.mpd.state, self.mpd.error), ("pause", "Failed to open audio output"))

    def test_pcm_to_dsd_while_playing_keeps_playing(self):
        self.dsd_playing()                                  # 12:25:04: flac -> .dsf
        c = self.d.mpd()
        self.assertTrue(self.d.reconcile(c))
        c.close()
        self.assertEqual(self.mpd.enabled(), ["dsp"])
        self.assertEqual((self.mpd.state, self.mpd.error), ("play", ""))
        i = self.mpd.log.index("pause 1")
        self.assertLess(i, self.mpd.log.index("command_list_begin"))   # paused before the switch
        self.assertIn("pause 0", self.mpd.log[i:])
        self.assertTrue(any("switch bitperfect -> dsp while playing (DSD/PCM track change)" in x for x in self.logs))

    def test_dsd_to_pcm_while_playing_keeps_playing(self):
        self.dsd_playing()
        c = self.d.mpd()
        self.d.reconcile(c)
        self.pcm_next()                                     # 12:43:05: .dsf -> flac 192k
        self.assertTrue(self.d.reconcile(c))
        c.close()
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])
        self.assertEqual(self.mpd.state, "play")

    def test_resume_retries_once(self):
        self.dsd_playing()
        self.mpd.resume_failures = 1
        c = self.d.mpd()
        self.d.reconcile(c)
        c.close()
        self.assertEqual(self.mpd.state, "play")
        self.assertEqual(self.mpd.log.count("pause 0"), 2)

    def test_resume_gives_up_after_three_tries(self):
        self.dsd_playing()
        self.mpd.resume_failures = 5
        c = self.d.mpd()
        self.d.reconcile(c)
        c.close()
        self.assertEqual(self.mpd.state, "pause")
        self.assertEqual(self.mpd.log.count("pause 0"), 3)
        self.assertTrue(any("attempt 1 did not play" in x for x in self.logs))

    def test_self_pause_is_resumed_when_route_live(self):
        self.audio_json(True)
        self.dsd_playing()
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        c = self.d.mpd()
        snap = self.d.snapshot(c)
        self.assertTrue(self.d.recover_self_pause(c, snap, "test"))
        c.close()
        self.assertEqual((self.mpd.state, self.mpd.error), ("play", ""))
        self.assertEqual(self.mpd.enabled(), ["dsp"])       # the right output was put in place first

    def test_self_pause_without_headphones_stays_paused(self):
        self.audio_json(False)
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        c = self.d.mpd()
        self.assertFalse(self.d.recover_self_pause(c, self.d.snapshot(c), "test"))
        c.close()
        self.assertEqual(self.mpd.state, "pause")
        self.assertNotIn("pause 0", self.mpd.log)

    def test_bluetooth_output_blocks_wired_reselect(self):
        """capstan-bluealsa: with only the bluetooth output enabled the guard must not enable bitperfect again."""
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["bluetooth", True]]
        self.mpd.state = "pause"
        c = self.d.mpd()
        self.assertFalse(self.d.reconcile(c))
        c.close()
        self.assertEqual(self.mpd.enabled(), ["bluetooth"])

    def test_remaster_output_blocks_wired_reselect(self):
        """The opt-in remaster pipe: with only it enabled the guard must not enable bitperfect again."""
        for state in ("pause", "stop"):
            self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["lowpower", False], ["remaster", True]]
            self.mpd.state = state
            c = self.d.mpd()
            self.assertFalse(self.d.reconcile(c))
            c.close()
            self.assertEqual(self.mpd.enabled(), ["remaster"], state)

    def test_remaster_output_error_pause_is_left_paused(self):
        self.audio_json(True)
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["remaster", True]]
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        c = self.d.mpd()
        self.assertFalse(self.d.recover_self_pause(c, self.d.snapshot(c), "test"))
        c.close()
        self.assertEqual(self.mpd.state, "pause")
        self.assertNotIn("pause 0", self.mpd.log)
        self.assertEqual(self.mpd.enabled(), ["remaster"])

    def test_explicit_wired_select_turns_remaster_off(self):
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["remaster", True]]
        c = self.d.mpd()
        self.d.select_output(c, self.d.snapshot(c)["outputs"], "bitperfect")
        c.close()
        self.assertEqual(self.mpd.enabled(), ["bitperfect"])

    def test_bluetooth_drop_never_resumes_on_wired(self):
        """An A2DP drop (MPD self-paused on the bluetooth output) is left paused even with headphones in."""
        self.audio_json(True)
        self.mpd.outputs = [["bitperfect", False], ["dsp", False], ["bluetooth", True]]
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        c = self.d.mpd()
        self.assertFalse(self.d.recover_self_pause(c, self.d.snapshot(c), "test"))
        c.close()
        self.assertEqual(self.mpd.state, "pause")
        self.assertNotIn("pause 0", self.mpd.log)
        self.assertEqual(self.mpd.enabled(), ["bluetooth"])

    def test_plain_pause_is_never_resumed(self):
        """A pause from the player or from capstan-audio-route's unplug carries no error: left alone."""
        self.audio_json(True)
        self.mpd.state = "pause"
        c = self.d.mpd()
        self.assertFalse(self.d.recover_self_pause(c, self.d.snapshot(c), "test"))
        c.close()
        self.assertNotIn("pause 0", self.mpd.log)

    def test_self_pause_cleared_meanwhile_is_left_alone(self):
        self.audio_json(True)
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        c = self.d.mpd()
        snap = self.d.snapshot(c)
        self.d.sleep = lambda s: setattr(self.mpd, "error", "")      # someone else dealt with it
        self.assertFalse(self.d.recover_self_pause(c, snap, "test"))
        c.close()
        self.assertNotIn("pause 0", self.mpd.log)

    def test_recovery_budget(self):
        self.audio_json(True)
        c = self.d.mpd()
        results = []
        for _ in range(5):
            self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
            results.append(self.d.recover_self_pause(c, self.d.snapshot(c), "test"))
        c.close()
        self.assertEqual(results, [True, True, True, False, False])
        self.assertTrue(any("budget spent" in x for x in self.logs))

    def test_state_changes_are_logged(self):
        c = self.d.mpd()
        self.mpd.state = "play"
        self.d.note_state(self.d.snapshot(c))
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        self.d.note_state(self.d.snapshot(c))
        self.d.note_state(self.d.snapshot(c))               # no change: no line
        c.close()
        self.assertEqual(len(self.logs), 2)
        self.assertIn("mpd play -> pause #7 0:12", self.logs[1])
        self.assertIn("error='Failed to open audio output'", self.logs[1])

    def test_after_resume_paused_on_old_error_is_cleared_not_started(self):
        self.mpd.state, self.mpd.error = "pause", "Failed to open audio output"
        self.assertEqual(self.d.after_resume(), "cleared")
        self.assertEqual((self.mpd.state, self.mpd.error), ("pause", ""))
        self.assertNotIn("pause 0", self.mpd.log)

    def test_after_resume_stuck_play_is_reopened(self):
        self.mpd.state = "play"                             # elapsed does not move in the fake
        self.assertEqual(self.d.after_resume(), "reopened")
        self.assertEqual(self.mpd.state, "play")
        self.assertIn("pause 1", self.mpd.log)

    def test_after_resume_mpd_down(self):
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]
        dead.close()
        self.d._targets = [("tcp", ("127.0.0.1", port))]
        self.assertIsNone(self.d.after_resume())
        self.assertTrue(any("not reachable" in x for x in self.logs))


if __name__ == "__main__":
    unittest.main()
