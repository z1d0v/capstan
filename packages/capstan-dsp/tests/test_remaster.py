#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host DSP tests for capstan-remaster (8fs polyphase halfband FIR upsampler for LIF-MD6000 DSD Remastering)."""
from __future__ import annotations

import json
import math
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
SRC = PKG / "capstan-remaster.c"


def dft_mag_db(samples: list[float], rate: int, freq: float) -> float:
    """Hann-windowed single-frequency DFT magnitude in dB relative to full-scale sine."""
    n = len(samples)
    re = 0.0
    im = 0.0
    wsum = 0.0
    for i, x in enumerate(samples):
        w = 0.5 * (1.0 - math.cos(2.0 * math.pi * i / (n - 1)))
        wsum += w
        ang = 2.0 * math.pi * freq * i / rate
        re += w * x * math.cos(ang)
        im -= w * x * math.sin(ang)
    amp = 2.0 * math.hypot(re, im) / wsum
    return 20.0 * math.log10(max(amp, 1e-12))


class Remaster8fsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._build = tempfile.TemporaryDirectory()
        cls.bin = Path(cls._build.name) / "capstan-remaster"
        subprocess.run(
            ["gcc", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror",
             "-O2", "-ffp-contract=off", "-o", str(cls.bin), str(SRC), "-lasound", "-lm"],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._build.cleanup()

    def run_upsample(self, pcm: bytes, rate: int, fmt: str = "32", headroom_db: float = 0.0) -> bytes:
        r = subprocess.run(
            [str(self.bin), "--rate", str(rate), "--format", fmt,
             "--headroom-db", str(headroom_db), "--stdout"],
            input=pcm,
            capture_output=True,
            check=True,
        )
        return r.stdout

    def test_rate_family_plan(self):
        expected = {
            44100: (352800, 3, 8),
            88200: (352800, 2, 4),
            176400: (352800, 1, 2),
            352800: (352800, 0, 1),
            48000: (384000, 3, 8),
            96000: (384000, 2, 4),
            192000: (384000, 1, 2),
            384000: (384000, 0, 1),
        }
        for r_in, (r_out, stg, fac) in expected.items():
            r = subprocess.run([str(self.bin), "--rate", str(r_in), "--plan"],
                               capture_output=True, text=True, check=True)
            d = json.loads(r.stdout)
            self.assertEqual((d["out_rate"], d["stages"], d["factor"]), (r_out, stg, fac))

        bad = subprocess.run([str(self.bin), "--rate", "32000", "--plan"], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_44k1_to_352k8_passband_flatness_and_100db_image_rejection(self):
        rate_in = 44100
        rate_out = 352800
        n_in = 1024
        freq = 1000.0
        amp = 0.5
        pcm = b"".join(
            struct.pack("<ii",
                        int(round(amp * math.sin(2.0 * math.pi * freq * i / rate_in) * 2147483647)),
                        int(round(amp * math.cos(2.0 * math.pi * freq * i / rate_in) * 2147483647)))
            for i in range(n_in)
        )
        out = self.run_upsample(pcm, rate_in, headroom_db=0.0)
        self.assertEqual(len(out), n_in * 8 * 8)

        # Extract middle steady-state window of Left channel (away from start/end zero boundaries)
        n_out = len(out) // 8
        samples = [struct.unpack_from("<i", out, i * 8)[0] / 2147483648.0 for i in range(1024, n_out - 1024)]
        sig_db = dft_mag_db(samples, rate_out, freq)
        self.assertAlmostEqual(sig_db, 20.0 * math.log10(amp), delta=0.05)

        # Spectral images at fs - f (43.1 kHz), fs + f (45.1 kHz), 2*fs - f (87.2 kHz), 3*fs + f (133.3 kHz)
        for img_freq in (43100.0, 45100.0, 87200.0, 133300.0):
            img_db = dft_mag_db(samples, rate_out, img_freq)
            rejection = sig_db - img_db
            self.assertGreater(rejection, 100.0, f"image at {img_freq} Hz only rejected by {rejection:.1f} dB")

    def test_18khz_passband_and_default_dsd_headroom(self):
        rate_in = 44100
        rate_out = 352800
        n_in = 1024
        freq = 18000.0
        amp = 0.5
        pcm = b"".join(
            struct.pack("<ii",
                        int(round(amp * math.sin(2.0 * math.pi * freq * i / rate_in) * 2147483647)), 0)
            for i in range(n_in)
        )
        # Default headroom = -3.0 dB
        r = subprocess.run([str(self.bin), "--rate", str(rate_in), "--stdout"],
                           input=pcm, capture_output=True, check=True)
        out = r.stdout
        n_out = len(out) // 8
        samples = [struct.unpack_from("<i", out, i * 8)[0] / 2147483648.0 for i in range(1024, n_out - 1024)]
        sig_db = dft_mag_db(samples, rate_out, freq)
        expected_db = 20.0 * math.log10(amp) - 3.0
        self.assertAlmostEqual(sig_db, expected_db, delta=0.08)

    def test_20khz_passband_and_image_rejection_at_44k1(self):
        # The first 1fs->2fs stage is flat to 0.454 fs: 20 kHz passes at unity and its image (fs - f = 24.1 kHz)
        # is down by > 100 dB (a transition width in the wrong units made it -0.3 dB and a -30 dBc image).
        rate_in, rate_out, freq, amp = 44100, 352800, 20000.0, 0.5
        pcm = b"".join(
            struct.pack("<ii", int(round(amp * math.sin(2.0 * math.pi * freq * i / rate_in) * 2147483647)), 0)
            for i in range(2048)
        )
        out = self.run_upsample(pcm, rate_in, headroom_db=0.0)
        n_out = len(out) // 8
        samples = [struct.unpack_from("<i", out, i * 8)[0] / 2147483648.0 for i in range(2048, n_out - 2048)]
        sig_db = dft_mag_db(samples, rate_out, freq)
        self.assertAlmostEqual(sig_db, 20.0 * math.log10(amp), delta=0.02)
        for img_freq in (rate_in - freq, rate_in + freq):
            self.assertGreater(sig_db - dft_mag_db(samples, rate_out, img_freq), 100.0, f"image at {img_freq} Hz")

    def test_dc_unity_and_352k8_bitexact_passthrough(self):
        # DC unity through 2 stages (96k -> 384k)
        val = int(round(0.25 * 2147483648.0))
        pcm = struct.pack("<ii", val, -val) * 512
        out = self.run_upsample(pcm, 96000, headroom_db=0.0)
        self.assertEqual(len(out), 512 * 4 * 8)
        mid_l, mid_r = struct.unpack_from("<ii", out, (512 * 2) * 8)
        self.assertAlmostEqual(mid_l / 2147483648.0, 0.25, delta=1e-6)
        self.assertAlmostEqual(mid_r / 2147483648.0, -0.25, delta=1e-6)

        # 352.8 kHz with 0 dB headroom: 0 stages, 100% bit-exact pass-through
        raw = b"".join(struct.pack("<ii", i * 1234567 - 500000, -(i * 7654321)) for i in range(256))
        self.assertEqual(self.run_upsample(raw, 352800, headroom_db=0.0), raw)


if __name__ == "__main__":
    unittest.main()
