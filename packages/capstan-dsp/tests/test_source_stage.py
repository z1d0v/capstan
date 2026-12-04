#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-dsp's source stage, with a stand-in source plugin (tests/fake-source.c) and a fake MPD on a unix
socket: track events from the control pipe, the MPD query behind them, rate changes, seeks, the bitrate
refresh and the status file. Built and run on the build host (--stdout).

The exact-output tests run without limiter.so, so they compare before the final limiter (the host's -1 dBFS
hard-clip fallback holds nothing and a 0.5-level source never reaches it); the Limiter tests put it back."""
from __future__ import annotations

import array
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_capstan_dsp import CC, CFLAGS, PKG, build  # noqa: E402

RATE = 44100


class FakeMPD(threading.Thread):
    """Answers status + currentsong from a queue of songs (the last one repeats)."""

    def __init__(self, path: Path, songs: list[dict]):
        super().__init__(daemon=True)
        self.songs, self.queries = list(songs), 0
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        if path.exists():
            path.unlink()
        self.sock.bind(str(path))
        self.sock.listen(8)

    def run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                c.sendall(b"OK MPD 0.24.0\n")
                buf = b""
                while b"command_list_end\n" not in buf:
                    d = c.recv(4096)
                    if not d:
                        break
                    buf += d
                s = self.songs[min(self.queries, len(self.songs) - 1)]
                self.queries += 1
                out = "volume: -1\nstate: play\n"
                if s:
                    out += f"songid: {s['id']}\naudio: {s['audio']}\n"
                    if s.get("bitrate") is not None:
                        out += f"bitrate: {s['bitrate']}\n"
                    out += f"file: {s['file']}\nId: {s['id']}\n"
                c.sendall((out + "OK\n").encode())

    def close(self):
        self.sock.close()


def song(i, file, audio="44100:16:2", bitrate=None):
    return {"id": i, "file": file, "audio": audio, "bitrate": bitrate}


def half_level(pcm: list[int]) -> list[int]:
    """What the fake source's 0.5 gain gives after the host's S32 -> float -> S32 round trip."""
    f = array.array("f", [x / 2147483648.0 for x in pcm])
    f = array.array("f", [x * 0.5 for x in f])
    return [max(-2147483648, min(2147483647, round(x * 2147483648.0))) for x in f]


def frames_of(data: bytes) -> list[int]:
    a = array.array("i")
    a.frombytes(data)
    return list(a)


class SourceStage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.t = Path(cls._t.name)
        cls.host, cls.plugins = build(cls.t)
        subprocess.run([CC, *CFLAGS, "-shared", "-o", str(cls.plugins / "fake-source.so"),
                        str(PKG / "tests" / "fake-source.c")], check=True)
        cls.with_limiter = cls.plugins
        cls.plugins = cls.t / "no-limiter"  # compare before the limiter
        cls.plugins.mkdir()
        for so in ("eq-rbj.so", "fake-source.so"):
            (cls.plugins / so).symlink_to(cls.with_limiter / so)

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=self.t))
        self.log = self.d / "log"
        self.conf = self.d / "chain.conf"
        self.conf.write_text("")

    def run_host(self, songs, frames, ctl=None, env=None, conf="", plugins=None):
        """frames: S32 stereo input frame count (a ramp); ctl: control lines, or None for no control pipe."""
        if conf is not None:
            self.conf.write_text(conf)
        mpd = FakeMPD(self.d / "mpd.sock", songs)
        mpd.start()
        pcm = array.array("i", [((n * 2654435761) & 0x7fffffff) - 0x40000000 for n in range(2 * frames)])
        e = dict(os.environ, CAPSTAN_MPD_SOCKET=str(self.d / "mpd.sock"), FAKE_SOURCE_LOG=str(self.log),
                 CAPSTAN_DSP_STATUS=str(self.d / "status.json"), CAPSTAN_DSP_CONFIG=str(self.conf))
        e.pop("CAPSTAN_PIPE_CTL_FD", None)
        e.update(env or {})
        fds, w = (), None
        if ctl is not None:  # written up front and kept open, as MPD keeps it open for the whole stream
            r, w = os.pipe()
            os.write(w, "".join(line + "\n" for line in ctl).encode())
            e["CAPSTAN_PIPE_CTL_FD"] = str(r)
            fds = (r,)
        try:
            p = subprocess.run([str(self.host), "--rate", str(RATE), "--stdout", "--plugin-dir",
                                str(plugins or self.plugins)],
                               input=pcm.tobytes(), capture_output=True, env=e, pass_fds=fds, timeout=60)
        finally:
            for fd in (*fds, w):
                if fd is not None:
                    os.close(fd)
            mpd.close()
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        log = self.log.read_text().splitlines() if self.log.exists() else []
        return list(pcm), frames_of(p.stdout), p.stderr.decode(), log, mpd.queries

    @staticmethod
    def rates(err):
        return [int(ln.rsplit(" ", 2)[1]) for ln in err.splitlines() if " stdout at " in ln]

    def test_track_change_moves_rate_at_the_exact_frame(self):
        F1, N = 10000, 16000  # tag offsets are bytes; 10000 is not a multiple of the host's 1024-frame block
        pcm, out, err, log, q = self.run_host([song(1, "a/x.MP3"), song(1, "a/x.MP3"), song(2, "b/y.flac")], N,
                                              ctl=["tag 0", f"tag {8 * F1}"])
        self.assertEqual(self.rates(err), [88200, 44100])
        self.assertEqual(q, 3)
        half = half_level(pcm[:2 * F1])
        doubled = [v for i in range(F1) for v in (half[2 * i], half[2 * i + 1]) * 2]
        self.assertEqual(out[:4 * F1], doubled)
        self.assertEqual(out[4 * F1:], pcm[2 * F1:])  # the flac track is untouched, bit for bit
        tracks = [ln for ln in log if ln.startswith("track")]
        self.assertEqual(tracks[0], "track in=0 new=1 rate=44100 src=44100 bits=16 ch=2 dsd=0 suffix=mp3 br=0")
        self.assertEqual(tracks[1], "track in=0 new=0 rate=44100 src=44100 bits=16 ch=2 dsd=0 suffix=mp3 br=0")
        self.assertEqual(tracks[2], f"track in={F1} new=1 rate=44100 src=44100 bits=16 ch=2 dsd=0 suffix=flac br=0")
        self.assertEqual(log[-2:], [f"end in={F1}", "destroy"])

    def test_cancel_resets_at_its_offset(self):
        pcm, out, err, log, q = self.run_host([song(1, "x.mp3")], 6000, ctl=["tag 0", f"cancel {8 * 3000}"])
        self.assertIn("reset in=3000", log)
        self.assertEqual(len(out), 2 * 2 * 6000)

    def test_dsd_and_float_formats_are_parsed(self):
        _, out, err, log, _ = self.run_host([song(1, "x.dsf", audio="dsd64:2")], 2000, ctl=["tag 0"])
        self.assertIn("src=2822400 bits=0 ch=2 dsd=1 suffix=dsf", [ln for ln in log if ln.startswith("track")][0])
        _, out, err, log2, _ = self.run_host([song(1, "x.ogg", audio="48000:f:2")], 2000, ctl=["tag 0"])
        self.assertIn("src=48000 bits=0 ch=2 dsd=0 suffix=ogg", [ln for ln in log2 if ln.startswith("track")][-1])

    def test_bitrate_is_refreshed_and_averaged(self):
        songs = [song(1, "x.mp3", bitrate=0), song(1, "x.mp3", bitrate=0), song(1, "x.mp3", bitrate=180),
                 song(1, "x.mp3", bitrate=200)]
        _, out, err, log, q = self.run_host(songs, 2 * RATE, ctl=["tag 0"])
        tracks = [ln for ln in log if ln.startswith("track")]
        self.assertEqual(q, 4)
        self.assertTrue(tracks[2].startswith(f"track in={RATE // 2 // 1024 * 1024} new=0"), tracks)
        self.assertTrue(tracks[2].endswith("br=180"), tracks)
        self.assertTrue(tracks[3].endswith("br=190"), tracks)
        self.assertEqual(self.rates(err), [88200])

    def test_refresh_of_another_song_is_ignored(self):
        songs = [song(1, "x.mp3"), song(1, "x.mp3"), song(7, "z.mp3", bitrate=128)]
        _, out, err, log, q = self.run_host(songs, RATE, ctl=["tag 0"])
        self.assertEqual(len([ln for ln in log if ln.startswith("track")]), 2)

    def test_without_control_pipe_polls(self):
        songs = [song(1, "x.mp3"), song(1, "x.mp3"), song(2, "y.flac")]
        pcm, out, err, log, q = self.run_host(songs, 3 * RATE, ctl=None)
        self.assertIn("control pipe missing", err)
        self.assertEqual(self.rates(err), [88200, 44100])
        self.assertTrue(any(ln.startswith("track") and "suffix=flac" in ln and "new=1" in ln for ln in log))

    def test_status_file(self):
        _, out, err, log, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"])
        st = json.loads(next(ln for ln in log if ln.startswith("status ")).split(" ", 1)[1])
        self.assertEqual(st["rate"], RATE)
        self.assertEqual(st["out_rate"], 2 * RATE)
        self.assertEqual(st["source"], {"name": "fake-source", "state": {"active": True}})
        self.assertTrue(st["track_events"])
        self.assertFalse((self.d / "status.json").exists())  # removed at exit

    def test_unavailable_source_is_not_used_nor_its_caps_listed(self):
        pcm, out, err, log, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"],
                                              env={"FAKE_SOURCE_AVAILABLE": "0"})
        self.assertEqual(out, pcm)
        self.assertEqual(log, [])
        for avail, caps in (("0", []), ("1", ["fake"])):
            p = subprocess.run([str(self.host), "--list-plugins", "--plugin-dir", str(self.plugins)], check=True,
                               capture_output=True, text=True, env=dict(os.environ, FAKE_SOURCE_AVAILABLE=avail))
            j = json.loads(p.stdout)
            src = [x for x in j["plugins"] if x["slot"] == "source"]
            self.assertEqual(src[0]["available"], avail == "1")
            self.assertEqual(src[0]["caps"], caps)
            self.assertEqual("fake" in j["capabilities"], avail == "1")

    def test_slots_run_after_the_source_at_its_rate(self):
        pcm, out, err, log, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"], conf="normalizer=off\n")
        self.assertEqual(self.rates(err), [88200])
        self.assertEqual(len(out), 4 * 3000)


    # A caller that is not MPD (capstan-stream) describes its own track: MPD's song never decides anything.
    def fixed(self, audio="44100:16:2", suffix="mp3", kbps="320", **extra):
        e = {"CAPSTAN_DSP_TRACK": audio, "CAPSTAN_DSP_TRACK_SUFFIX": suffix, "CAPSTAN_DSP_TRACK_KBPS": kbps}
        e.update(extra)
        return e

    def test_fixed_track_never_asks_mpd(self):
        # MPD's (paused) song is a hi-res flac; the caller's track is an mp3 at 320 kbps: the mp3 decides
        pcm, out, err, log, q = self.run_host([song(9, "local/hires.flac", audio="96000:24:2")], 3 * RATE,
                                              env=self.fixed())
        self.assertEqual(q, 0, "MPD is never asked")
        self.assertIn("track from the caller", err)
        self.assertNotIn("control pipe missing", err)
        tracks = [ln for ln in log if ln.startswith("track")]
        self.assertEqual(tracks, ["track in=0 new=1 rate=44100 src=44100 bits=16 ch=2 dsd=0 suffix=mp3 br=320"],
                         "one description, no polling, no bitrate refresh")
        self.assertEqual(self.rates(err), [88200])
        half = half_level(pcm)
        self.assertEqual(out, [v for i in range(3 * RATE) for v in (half[2 * i], half[2 * i + 1]) * 2])

    def test_fixed_track_suffix_is_lower_case_and_untouched_flac_is_bit_perfect(self):
        pcm, out, err, log, q = self.run_host([song(1, "local/x.mp3")], 5000, env=self.fixed(suffix="FLAC", kbps=""))
        self.assertEqual(q, 0)
        self.assertEqual([ln for ln in log if ln.startswith("track")],
                         ["track in=0 new=1 rate=44100 src=44100 bits=16 ch=2 dsd=0 suffix=flac br=0"])
        self.assertEqual(out, pcm, "the source stage leaves it alone: bit for bit")

    def test_fixed_track_float_format(self):
        _, out, err, log, q = self.run_host([], 2000, env=self.fixed(audio="48000:f:2", suffix="m4a", kbps="96"))
        self.assertEqual(q, 0)
        self.assertIn("src=48000 bits=0 ch=2 dsd=0 suffix=m4a br=96", [ln for ln in log if ln.startswith("track")][0])

    def test_fixed_pcm_track_gets_no_dsd_gain_from_mpds_song(self):
        # dsd_gain_db is on and MPD's own song is DSD: the caller's PCM track is still not touched
        pcm, out, err, log, q = self.run_host([song(1, "x.dsf", audio="dsd64:2")], 5000, conf="dsd_gain_db=6\n",
                                              env=self.fixed(suffix="flac"))
        self.assertEqual(q, 0)
        self.assertEqual(out, pcm)

    def test_set_wins_over_the_chain_config(self):
        conf = "fake_ratio=4\n"
        _, _, err, log, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"], conf=conf)
        self.assertEqual(self.rates(err), [4 * RATE])
        _, _, err, log, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"], conf=conf,
                                          env={"CAPSTAN_DSP_SET": " fake_ratio=2;bogus;=x;other=1"})
        self.assertEqual(self.rates(err), [2 * RATE], "CAPSTAN_DSP_SET's key wins, junk is skipped")
        self.assertIn("settings in=0 ratio=2", log)
        # no file at all: the set alone
        self.conf.unlink()
        _, _, err, _, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"], conf=None,
                                        env={"CAPSTAN_DSP_SET": "fake_ratio=1"})
        self.assertEqual(self.rates(err), [RATE])


CEIL = 0.8912509381337456  # -1 dBFS


class Limiter(unittest.TestCase):
    """The final limiter runs whenever an effect is on, the source stage alone included."""

    setUpClass = classmethod(SourceStage.setUpClass.__func__)
    tearDownClass = classmethod(SourceStage.tearDownClass.__func__)
    setUp = SourceStage.setUp
    run_host = SourceStage.run_host

    def lim(self, *a, **k):
        return self.run_host(*a, plugins=self.with_limiter, **k)

    def test_source_alone_goes_through_the_limiter(self):
        # no slot on, a loud source (gain 2): nothing above -1 dBFS leaves the host
        pcm, out, err, log, _ = self.lim([song(1, "x.mp3")], 6000, ctl=["tag 0"], env={"FAKE_SOURCE_GAIN": "2"})
        self.assertIn("limiter: limiter", err)
        la = 2 * RATE // 1000
        self.assertEqual(len(out), 2 * (2 * 6000 + la))  # the look-ahead's tail is handed out at the end
        self.assertLessEqual(max(abs(v) for v in out), round(CEIL * 2147483648.0) + 1)
        self.assertGreater(max(abs(v) for v in out), int(0.85 * 2147483648.0))  # limited, not just attenuated

    def test_source_alone_without_limiter_plugin_hard_clips(self):
        pcm, out, err, log, _ = self.run_host([song(1, "x.mp3")], 3000, ctl=["tag 0"], env={"FAKE_SOURCE_GAIN": "2"})
        self.assertIn("limiter: plugin missing", err)
        self.assertLessEqual(max(abs(v) for v in out), round(CEIL * 2147483648.0) + 1)

    def test_below_the_ceiling_only_delays(self):
        # a 0.5-level source: the limiter's gain stays 1, so the output is the source output after the 1 ms
        # look-ahead, bit for bit, and its tail comes out at the end
        la = 2 * RATE // 1000
        pcm, out, err, log, _ = self.lim([song(1, "x.mp3")], 3000, ctl=["tag 0"])
        half = half_level(pcm)
        doubled = [v for i in range(3000) for v in (half[2 * i], half[2 * i + 1]) * 2]
        self.assertEqual(out, [0] * (2 * la) + doubled)

    def test_untouched_track_stays_bit_perfect(self):
        # the source stage on but not busy (flac) and no slot on: no limiter, every bit of the input
        pcm, out, err, log, _ = self.lim([song(1, "x.flac")], 5000, ctl=["tag 0"], env={"FAKE_SOURCE_GAIN": "2"})
        self.assertEqual(out, pcm)
        self.assertNotIn("limiter:", err)

    def test_tail_before_an_untouched_track(self):
        # mp3 (through the limiter) then flac: the limiter's tail is handed out before the flac's first frame,
        # which is untouched again
        F1, N = 10000, 16000
        la = 2 * RATE // 1000
        pcm, out, err, log, _ = self.lim([song(1, "a/x.mp3"), song(1, "a/x.mp3"), song(2, "b/y.flac")], N,
                                         ctl=["tag 0", f"tag {8 * F1}"])
        half = half_level(pcm[:2 * F1])
        doubled = [v for i in range(F1) for v in (half[2 * i], half[2 * i + 1]) * 2]
        self.assertEqual(out[:2 * la + 4 * F1], [0] * (2 * la) + doubled)
        self.assertEqual(out[2 * la + 4 * F1:], pcm[2 * F1:])


if __name__ == "__main__":
    unittest.main()
