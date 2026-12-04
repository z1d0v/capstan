"""capstan-levels waveform feed (SH-58, the Scope style): "wave N" opt-in, per client.

Host builds against a fake MPD (skipped without a C compiler). Frames to a client that did not opt in are byte
for byte the 0.8.0-1 frames (tests/fixtures/frames-0.8.0-1.txt was made by wave_check.c built against 0.8.0-1,
the timestamp aside); an opted-in client gets "wave" with N values; a known sine gives the expected trace; a bad
size gets an error line; and opt-in ends with the connection (a reused slot starts without it).
"""
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from test_levels_panel_hold import CC
from test_lifecycle import Lifecycle

HERE = Path(__file__).resolve().parent
RATE, SPAN = 44100, 44100 * 21 // 1000
T = re.compile(rb'^\{"t": [0-9]+\.[0-9]{3}, ', re.M)


@unittest.skipUnless(CC, "no C compiler")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.mkdtemp()
        cls.exe = os.path.join(cls.build, "wave_check")
        subprocess.run([CC, "-O1", "-Wall", "-Werror", "-Wno-format-truncation", "-Wno-unused-function",
                        "-o", cls.exe, str(HERE / "wave_check.c"), "-lm"], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.build, ignore_errors=True)

    def run_(self, *args):
        return subprocess.run([self.exe, *args], capture_output=True, check=True).stdout

    def test_no_opt_in_frames_are_byte_identical_to_0_8_0_1(self):
        got = T.sub(b'{"t": T, ', self.run_("frames"))
        self.assertEqual(got, (HERE / "fixtures" / "frames-0.8.0-1.txt").read_bytes())

    def wave(self, n, f=1000.0, a=0.5):
        line = self.run_("wave", str(n), str(f), str(a))
        self.assertTrue(line.endswith(b"]}\n") and line.count(b"\n") == 1, line[-40:])
        obj = json.loads(line)
        self.assertEqual(list(obj), ["t", "bands", "peak", "wave"])
        return obj["wave"], line

    def test_length_and_format(self):
        for n in (64, 100, 512, 926, 1024):
            w, line = self.wave(n)
            self.assertEqual(len(w), n)
            body = line[line.index(b'"wave": [') + 9:-3]
            self.assertTrue(all(re.fullmatch(rb"-?[01]\.[0-9]{3}", v) for v in body.split(b",")), body[:80])
        _, line = self.wave(512)
        self.assertLess(len(line), 4200, "about 3.5 KB a frame at 512 points")

    def test_known_sine_gives_the_expected_trace(self):
        """The ring's newest SPAN samples are x[i] = A sin(2 pi f i / RATE), i = 4096 - SPAN .. 4095; each point
        is the mean of its bucket."""
        for n, f, a in ((512, 1000.0, 0.5), (512, 100.0, 0.9), (128, 440.0, 0.25), (1024, 1000.0, 0.5)):
            w, _ = self.wave(n, f, a)
            x = [a * math.sin(2 * math.pi * f * i / RATE) for i in range(4096 - SPAN, 4096)]
            exp, lo = [], 0
            for i in range(n):
                hi = max(lo + 1, (i + 1) * SPAN // n)
                exp.append(sum(x[lo:hi]) / (hi - lo))
                lo = (i + 1) * SPAN // n
            err = max(abs(g - e) for g, e in zip(w, exp, strict=True))
            self.assertLess(err, 0.0011, (n, f, a, err))
            rising = sum(1 for p, q in zip(w, w[1:], strict=False) if p < 0 <= q)
            self.assertAlmostEqual(rising, f * SPAN / RATE, delta=1.01)   # ~21 cycles of 1 kHz in 21 ms
            self.assertAlmostEqual(max(w), a, delta=0.02 + a * (1 - math.cos(math.pi * f * SPAN / RATE / n)))

    def test_full_scale_is_clamped(self):
        w, _ = self.wave(512, 50.0, 1.5)
        self.assertEqual(max(w), 1.0)
        self.assertEqual(min(w), -1.0)

    def test_commands(self):
        def cmd(*lines):
            out = self.run_("cmd", *lines).decode().splitlines()
            return out[:-1], out[-1]
        err = '{"error": "wave: size must be 64..1024 (or 0 / off)"}'
        self.assertEqual(cmd("hz 30\nwave 512\n"), ([], "wave=512 hz=30"))
        self.assertEqual(cmd("wave\n"), ([], "wave=512 hz=25"))
        self.assertEqual(cmd("wave 64\n"), ([], "wave=64 hz=25"))
        self.assertEqual(cmd("wa", "ve 1024\r\n"), ([], "wave=1024 hz=25"))
        self.assertEqual(cmd("wave 300\n", "wave off\n"), ([], "wave=0 hz=25"))
        self.assertEqual(cmd("wave 300\n", "wave 0\n"), ([], "wave=0 hz=25"))
        for bad in ("wave 63\n", "wave 1025\n", "wave -5\n", "wave abc\n", "wave 512x\n"):
            self.assertEqual(cmd(bad), ([err], "wave=0 hz=25"), bad)
        self.assertEqual(cmd("wave 300\n", "wave 2\n"), ([err], "wave=300 hz=25"), "a bad size changes nothing")
        self.assertEqual(cmd("wavey 64\n", "hz 30"), ([], "wave=0 hz=30"), "other words ignored, bare hz as before")
        self.assertEqual(cmd("x" * 200 + "wave 64\n"), ([], "wave=0 hz=25"), "an over-long line is dropped")

    def test_opt_in_is_per_client_and_ends_with_the_connection(self):
        self.assertEqual(self.run_("slots").decode().splitlines(),
                         ["A wave", "B none", "after-drop slot1 wave=0 len=0", "C none", "B none"])


@unittest.skipUnless(CC and os.path.exists("/proc/self/status"), "no C compiler or no /proc")
class Daemon(Lifecycle):
    """The real daemon and tap, a 1 kHz tone at 12000/32768."""

    def lines(self, c, secs):
        c.settimeout(0.1)
        buf, end = b"", time.monotonic() + secs
        while time.monotonic() < end:
            try:
                d = c.recv(1 << 16)
            except TimeoutError:
                continue
            if not d:
                break
            buf += d
        return [ln for ln in buf.split(b"\n")[:-1] if ln]

    def test_wave_for_the_client_that_asked_only(self):
        plain = self.subscribe(30)
        scope = self.subscribe(30)
        scope.send(b"wave 512\n")
        self.play()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        self.lines(plain, 0.6)
        self.lines(scope, 0.6)
        p, s = self.lines(plain, 1.0), self.lines(scope, 1.0)
        self.assertGreater(len(s), 20)
        self.assertTrue(all(b'"wave"' not in ln for ln in p))
        self.assertTrue(all(ln.endswith(b"]}") for ln in p + s))
        for ln in s[-5:]:
            w = json.loads(ln)["wave"]
            self.assertEqual(len(w), 512)
            self.assertAlmostEqual(max(w), 12000 / 32768, delta=0.01)
            rising = sum(1 for a, b in zip(w, w[1:], strict=False) if a < 0 <= b)
            self.assertAlmostEqual(rising, 1000 * SPAN / RATE, delta=1.01)
        scope.send(b"wave 5000\n")
        self.assertTrue(any(ln.startswith(b'{"error": "wave:') for ln in self.lines(scope, 0.5)))
        self.assertTrue(all(b'"wave"' in ln for ln in self.lines(scope, 0.3) if ln.startswith(b'{"t"')),
                        "a bad size keeps the old one")
        scope.close()
        self.clients.remove(scope)
        time.sleep(0.2)
        late = self.subscribe(30)                       # takes the slot the scope client left
        got = self.lines(late, 0.8)
        self.assertGreater(len(got), 10)
        self.assertTrue(all(b'"wave"' not in ln for ln in got))

    def test_zero_frame_carries_zeros(self):
        c = self.subscribe(30)
        c.send(b"wave 128\n")
        self.play()
        self.wait(lambda: self.mpd.enabled, "enableoutput")
        self.lines(c, 0.6)
        self.stop.set()
        self.tap.stdin.close()
        self.tap.wait(5)
        self.tap = None
        last = json.loads(self.lines(c, 0.6)[-1])
        self.assertEqual(last["peak"], [0, 0])
        self.assertEqual(last["wave"], [0] * 128)


# Lifecycle's own tests run in test_lifecycle.py; here only the Daemon ones.
for _name in [n for n in dir(Lifecycle) if n.startswith("test_")]:
    setattr(Daemon, _name, None)
del Lifecycle

if __name__ == "__main__":
    unittest.main()
