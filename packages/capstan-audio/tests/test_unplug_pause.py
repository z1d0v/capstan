#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route unplug pause: a live route (se/btl) going off while MPD plays pauses MPD before the mute and
output-off; no resume on plug-in; the same at service start with no output; MPD down or slow never stops routing.
Fake mixer, fake jack events, and a fake MPD speaking the protocol on a loopback port. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route_pause", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class FakeMPD:
    """Answers status / outputs / pause like MPD 0.24, records every command and when it arrived."""

    def __init__(self, state="play", outputs=(("bitperfect", "1"), ("dsp", "0")), delay=0.0, journal=None):
        self.state, self.outputs, self.delay = state, list(outputs), delay
        self.commands = []
        self.journal = journal if journal is not None else []
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.stop = False
        self.t = threading.Thread(target=self.loop, daemon=True)
        self.t.start()

    def loop(self):
        self.srv.settimeout(0.1)
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with c:
                c.sendall(b"OK MPD 0.24.0\n")
                f = c.makefile("rb")
                while True:
                    line = f.readline()
                    if not line:
                        break
                    cmd = line.decode().strip()
                    self.commands.append(cmd)
                    self.journal.append(("mpd", cmd))
                    if self.delay:
                        time.sleep(self.delay)
                    if cmd == "status":
                        c.sendall(f"volume: -1\nstate: {self.state}\nOK\n".encode())
                    elif cmd == "outputs":
                        body = "".join(f"outputid: {i}\noutputname: {n}\nplugin: alsa\noutputenabled: {e}\n"
                                       for i, (n, e) in enumerate(self.outputs))
                        c.sendall((body + "OK\n").encode())
                    elif cmd in ("pause 1", "pause"):
                        if self.state == "play":
                            self.state = "pause"
                        c.sendall(b"OK\n")
                    elif cmd in ("play", "pause 0"):
                        self.state = "play"
                        c.sendall(b"OK\n")
                    else:
                        c.sendall(f"ACK [5@0] {{{cmd}}} unknown command\n".encode())

    def close(self):
        self.stop = True
        self.srv.close()
        self.t.join(1)


class UnplugPause(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        t = Path(self._t.name)
        self.journal = []
        self.mixer = {"jack status se": "none", "jack status btl": "none", "master volume": 0}

        def cset(n, v):
            self.journal.append(("mixer", n, v))
            self.mixer[n] = v
        (t / "volume").write_text("60\n")
        (t / "a.conf").write_text("[output]\nidle_sink = off\n")   # these tests cover the output-off behaviour
        self.logs = []
        patches = [
            mock.patch.object(m, "VOL_FILE", str(t / "volume")), mock.patch.object(m, "MUTE_FILE", str(t / "muted")),
            mock.patch.object(m, "GAIN_FILE", str(t / "gain")), mock.patch.object(m, "AUDIO_CONF", str(t / "a.conf")),
            mock.patch.object(m, "STATUS_FILE", str(t / "audio.json")), mock.patch.object(m, "RUN_DIR", str(t)),
            mock.patch.object(m, "cset", side_effect=cset),
            mock.patch.object(m, "cget", side_effect=lambda n: self.mixer.get(n)),
            mock.patch.object(m, "notify_dsd_policy"),
            mock.patch.object(m, "log", side_effect=lambda *a: self.logs.append(" ".join(map(str, a)))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def mpd(self, **kw):
        f = FakeMPD(journal=self.journal, **kw)
        self.addCleanup(f.close)
        p = mock.patch.object(m, "MPD_PORT", f.port)
        p.start()
        self.addCleanup(p.stop)
        return f

    def router(self):
        r = m.Router()
        r.write_status = lambda *a, **k: {}
        return r

    def jack(self, r, se="none", btl="none"):
        """A jack uevent: the kcontrols change, then the daemon's debounced apply_if_changed."""
        self.mixer["jack status se"], self.mixer["jack status btl"] = se, btl
        self.journal.clear()
        r.apply_if_changed("jack uevent")

    def first_mute_index(self):
        for i, ev in enumerate(self.journal):
            if ev[0] == "mixer" and ev[1] == "analog playback mute" and ev[2] == "on":
                return i
        return None

    def test_unplug_se_while_playing_pauses_before_mute(self):
        mpd = self.mpd()
        r = self.router()
        self.jack(r, se="3pin")
        self.assertEqual(r.route, "se")
        self.jack(r)                                       # 12:08-style unplug
        self.assertEqual(r.route, "off")
        self.assertEqual(mpd.state, "pause")
        i_pause = self.journal.index(("mpd", "pause 1"))
        self.assertIsNotNone(self.first_mute_index())
        self.assertLess(i_pause, self.first_mute_index())  # paused BEFORE the mute
        self.assertLess(i_pause, self.journal.index(("mixer", "output device", "off")))
        self.assertTrue(any("MPD paused (se -> off" in x for x in self.logs))

    def test_unplug_btl_while_playing_pauses(self):
        mpd = self.mpd()
        r = self.router()
        self.jack(r, btl="btl")
        self.jack(r)
        self.assertEqual(mpd.state, "pause")

    def test_no_resume_on_plug_in(self):
        mpd = self.mpd()
        r = self.router()
        self.jack(r, se="3pin")
        self.jack(r)
        self.jack(r, se="3pin")
        self.assertEqual(mpd.state, "pause")
        self.assertNotIn("play", mpd.commands)
        self.assertNotIn("pause 0", mpd.commands)
        self.assertEqual(mpd.commands.count("pause 1"), 1)

    def test_se_to_btl_does_not_pause(self):
        mpd = self.mpd()
        r = self.router()
        self.jack(r, se="3pin")
        self.jack(r, se="3pin", btl="btl")                 # 4.4 mm wins, still live
        self.assertEqual(r.route, "btl")
        self.assertEqual(mpd.state, "play")
        self.assertEqual(mpd.commands, [])

    def test_unplug_while_paused_sends_no_pause(self):
        mpd = self.mpd(state="pause")
        r = self.router()
        self.jack(r, se="4pin")
        self.jack(r)
        self.assertNotIn("pause 1", mpd.commands)

    def test_route_mode_off_pauses(self):
        mpd = self.mpd()
        r = self.router()
        self.jack(r, se="3pin")
        r.set_mode("off")
        self.assertEqual(mpd.state, "pause")

    def test_other_enabled_output_is_left_playing(self):
        mpd = self.mpd(outputs=(("bitperfect", "0"), ("dsp", "0"), ("bluetooth", "1")))
        r = self.router()
        self.jack(r, se="3pin")
        self.jack(r)
        self.assertEqual(mpd.state, "play")
        self.assertTrue(any("not pausing" in x for x in self.logs))

    def test_lowpower_output_is_routed(self):
        # the Cortex-M7 low-power output plays through the same DAC route: unplug pauses it too
        mpd = self.mpd(outputs=(("bitperfect", "0"), ("dsp", "0"), ("lowpower", "1")))
        r = self.router()
        self.jack(r, se="3pin")
        self.jack(r)
        self.assertEqual(mpd.state, "pause")

    def test_mpd_down_logs_and_routes(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()                                          # nothing listens there
        with mock.patch.object(m, "MPD_PORT", port):
            r = self.router()
            self.jack(r, se="3pin")
            self.jack(r)
        self.assertEqual(r.route, "off")
        self.assertEqual(self.mixer["output device"], "off")
        self.assertEqual(self.mixer["analog playback mute"], "on")
        self.assertTrue(any("MPD unavailable" in x for x in self.logs))

    def test_mpd_slow_times_out_and_routes(self):
        mpd = self.mpd(delay=1.0)
        r = self.router()
        self.jack(r, se="3pin")
        t0 = time.monotonic()
        self.jack(r)
        self.assertLess(time.monotonic() - t0, 0.9)        # bounded by MPD_TIMEOUT_S, not MPD
        self.assertEqual(r.route, "off")
        self.assertEqual(self.mixer["analog playback mute"], "on")
        self.assertTrue(any("MPD unavailable" in x for x in self.logs))
        self.assertTrue(mpd.commands)

    def test_mpd_ack_is_handled(self):
        client = mock.Mock()
        client.run.side_effect = m.MPDError("ACK [4@0] {status} you don't have permission")
        self.assertEqual(m.mpd_pause_if_playing("test", client=client), "unavailable")

    def test_start_with_no_output_while_playing_pauses(self):
        mpd = self.mpd()
        r = self.router()
        r.safe_off("boot")
        r.apply("boot")                                    # no headphones in
        self.assertFalse(r.active)
        self.assertEqual(m.start_pause(r), "paused")
        self.assertEqual(mpd.state, "pause")

    def test_start_with_headphones_in_does_not_pause(self):
        mpd = self.mpd()
        r = self.router()
        self.mixer["jack status se"] = "3pin"
        r.safe_off("boot")
        r.apply("boot")
        self.assertTrue(r.active)
        self.assertIsNone(m.start_pause(r))
        self.assertEqual(mpd.commands, [])
        self.assertEqual(mpd.state, "play")

    def test_jack_controls_from_device_description(self):
        self.assertEqual(m.JACK_SE_CONTROL, "jack status se")
        self.assertEqual(m.JACK_BTL_CONTROL, "jack status btl")
        self.assertEqual(m.jack_control("nonexistent", "fallback"), "fallback")


if __name__ == "__main__":
    unittest.main()
