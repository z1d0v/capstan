#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-dsp host and public plugins (eq-rbj, limiter), built and run on the build host (no ALSA device:
--stdout). Needs a C compiler and the alsa-lib headers."""
from __future__ import annotations

import array
import json
import math
import os
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
CC = os.environ.get("CC", "cc")
CFLAGS = ["-O2", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror", "-ffp-contract=off", "-fPIC",
          f"-I{PKG}"]
FULL = 2147483648.0


def build(out: Path) -> tuple[Path, Path]:
    plugins = out / "plugins"
    plugins.mkdir()
    host = out / "capstan-dsp"
    subprocess.run([CC, *CFLAGS, "-o", str(host), str(PKG / "capstan-dsp.c"), "-lasound", "-ldl", "-lm"], check=True)
    for so, src in (("eq-rbj.so", "plugin_eq_rbj.c"), ("peq-rbj.so", "plugin_peq.c"),
                    ("crossfeed-bs2b.so", "plugin_crossfeed.c"), ("limiter.so", "plugin_limiter.c")):
        subprocess.run([CC, *CFLAGS, "-shared", "-o", str(plugins / so), str(PKG / src), "-lm"], check=True)
    return host, plugins


def s32(samples) -> bytes:
    return array.array("i", samples).tobytes()


def from_s32(data: bytes) -> list[int]:
    a = array.array("i")
    a.frombytes(data)
    return list(a)


def sine(rate: int, freq: float, amp: float, frames: int) -> list[int]:
    out = []
    for n in range(frames):
        v = int(round(amp * math.sin(2 * math.pi * freq * n / rate) * (FULL - 1)))
        out += [v, v]
    return out


def level_db(samples: list[int], skip: int) -> float:
    xs = samples[2 * skip::2]
    return 20 * math.log10(math.sqrt(sum(x * x for x in xs) / len(xs)) * math.sqrt(2) / FULL)


class Host(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.t = Path(cls._t.name)
        cls.host, cls.plugins = build(cls.t)
        cls.empty = cls.t / "no-plugins"
        cls.empty.mkdir()

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def run_host(self, data: bytes, config: str | None, plugins: Path | None = None, rate="48000", fmt="32",
                 env_rate=False, extra_env: dict | None = None) -> subprocess.CompletedProcess:
        conf = self.t / "chain.conf"
        if config is None:
            conf.unlink(missing_ok=True)
        else:
            conf.write_text(config)
        env = {k: v for k, v in os.environ.items() if not k.startswith("CAPSTAN_")}
        if extra_env:
            env.update(extra_env)
        args = [str(self.host), "--stdout", "--config", str(conf), "--plugin-dir", str(plugins or self.plugins)]
        if env_rate:
            env.update(CAPSTAN_PIPE_RATE=rate, CAPSTAN_PIPE_FORMAT=fmt, CAPSTAN_PIPE_CHANNELS="2")
        else:
            args += ["--rate", rate, "--format", fmt]
        return subprocess.run(args, input=data, capture_output=True, env=env, check=False)

    def test_passthrough_is_bit_exact(self):
        rnd = random.Random(7)
        extremes = [-(2**31), 2**31 - 1, 0, -1, 1]
        samples = extremes * 2 + [rnd.randint(-(2**31), 2**31 - 1) for _ in range(2 * 5000 - 10)]
        data = s32(samples)
        for config, plugins in ((None, None), ("eq=off\nphase=off\nnormalizer=off\n", None), (None, self.empty),
                                ("eq=on\neq_bands=0,0,0,0,0,0,0,0,0,0\n", self.empty)):
            with self.subTest(config=config, plugins=str(plugins)):
                r = self.run_host(data, config, plugins)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, data)  # no effect (or no plugin to run it): untouched

    def test_odd_tail_and_env_rate(self):
        data = s32(list(range(-3001, 3001)))[: 8 * 2999]  # 2999 frames: not a multiple of the block
        r = self.run_host(data, None, env_rate=True, rate="44100")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, data)

    def test_refuses_unknown_input(self):
        self.assertEqual(self.run_host(b"", None, rate="0").returncode, 2)
        self.assertEqual(self.run_host(b"", None, fmt="16").returncode, 2)
        self.assertEqual(self.run_host(b"", None, fmt="dsd").returncode, 2)

    def test_eq_band_gain_with_headroom(self):
        rate, frames = 48000, 24000
        data = s32(sine(rate, 1000.0, 0.25, frames))
        base = level_db(from_s32(data), 4800)
        bands = ["0"] * 10
        bands[5] = "6"  # 1 kHz +6 dB; headroom pre-gain -6 dB, so a 1 kHz tone comes out at its input level
        r = self.run_host(data, "eq=on\neq_bands=" + ",".join(bands) + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = from_s32(r.stdout)
        self.assertEqual(len(out), len(data) // 4)
        self.assertAlmostEqual(level_db(out, 4800), base, delta=0.1)
        bands[5] = "-6"  # a cut needs no headroom: -6 dB
        r = self.run_host(data, "eq=on\neq_bands=" + ",".join(bands) + "\n")
        self.assertAlmostEqual(level_db(from_s32(r.stdout), 4800), base - 6.0, delta=0.1)
        bands = ["0"] * 10
        bands[0] = "10"  # 31 Hz +10: pre-gain -10 dB, 1 kHz is outside the band
        r = self.run_host(data, "eq=on\neq_bands=" + ",".join(bands) + "\n")
        self.assertAlmostEqual(level_db(from_s32(r.stdout), 4800), base - 10.0, delta=0.15)

    def test_level_trim(self):
        rate, frames = 48000, 24000
        data = s32(sine(rate, 1000.0, 0.25, frames))
        base = level_db(from_s32(data), 4800)
        # a trim alone runs the chain (and the limiter): -6 dB
        r = self.run_host(data, "trim_db=-6\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertAlmostEqual(level_db(from_s32(r.stdout), 4800), base - 6.0, delta=0.05)
        # it adds to the EQ headroom
        bands = ["0"] * 10
        bands[5] = "6"
        r = self.run_host(data, "eq=on\neq_bands=" + ",".join(bands) + "\ntrim_db=-0.5\n")
        self.assertAlmostEqual(level_db(from_s32(r.stdout), 4800), base - 0.5, delta=0.1)
        # Direct: zero or no trim, or one out of range, is bit-perfect
        rnd = random.Random(11)
        raw = s32([rnd.randint(-(2**31), 2**31 - 1) for _ in range(2 * 4000)])
        for conf in ("trim_db=0\n", "trim_db=0.001\n", "trim_db=-40\n", "trim_db=x\n",
                     "eq=off\nphase=off\nvinyl=off\nnormalizer=off\ndsee=off\ntrim_db=0\n", "vinyl=0\n"):
            with self.subTest(conf=conf):
                r = self.run_host(raw, conf)
                self.assertEqual(r.stdout, raw)

    def test_eq_rejects_bad_bands(self):
        data = s32(sine(48000, 1000.0, 0.25, 2048))
        for bad in ("11,0,0,0,0,0,0,0,0,0", "0,0,0", "0,0,0,0,0,0,0,0,0,0,0", "a,0,0,0,0,0,0,0,0,0"):
            r = self.run_host(data, f"eq=on\neq_bands={bad}\n")
            self.assertEqual(r.stdout, data, bad)  # plugin declines: slot left empty, nothing else on
            self.assertIn("no plugin", r.stderr.decode())

    def test_limiter_ceiling(self):
        rate = 48000
        data = s32(sine(rate, 997.0, 1.0, 9600))  # full scale; flat EQ switches the chain on
        r = self.run_host(data, "eq=on\neq_bands=0,0,0,0,0,0,0,0,0,0\n")
        out = from_s32(r.stdout)
        ceiling = 10 ** (-1 / 20) * FULL
        self.assertLessEqual(max(abs(x) for x in out), ceiling + 1)
        self.assertGreater(max(abs(x) for x in out[2 * 4800:]), 0.98 * ceiling)  # limited, not muted
        r = self.run_host(data, "eq=on\neq_bands=0,0,0,0,0,0,0,0,0,0\n",
                          plugins=self._only("eq-rbj.so"))  # limiter missing: hard clip at -1 dBFS
        self.assertLessEqual(max(abs(x) for x in from_s32(r.stdout)), ceiling + 1)
        self.assertIn("limiter: plugin missing", r.stderr.decode())

    def test_float_input(self):
        vals = array.array("f", [0.5, -0.5, 0.25, -1.0] * 512)
        r = self.run_host(vals.tobytes(), None, fmt="f")
        out = from_s32(r.stdout)
        self.assertEqual(out[:4], [1073741824, -1073741824, 536870912, -(2**31)])

    def test_float_to_s32_rounds_half_to_even_and_clamps(self):
        """emit() rounds with rint() (inlined), as lrint() did: ties to even, and full scale clamps."""
        ties = [(2 * k + 1) * 2.0**-32 for k in range(6)]  # k + 0.5 after the 2^31 scale
        vals = ties + [-v for v in ties] + [1.0, 1.5, -1.0, -2.0, 0.999999940395, 2.0**-31, -(2.0**-31), 0.0]
        vals += [0.0] * (64 - len(vals))
        r = self.run_host(array.array("f", vals).tobytes(), None, fmt="f")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = from_s32(r.stdout)
        even = [k if k % 2 == 0 else k + 1 for k in range(6)]
        self.assertEqual(out[:6], even)
        self.assertEqual(out[6:12], [-e for e in even])
        self.assertEqual(out[12:20], [2**31 - 1, 2**31 - 1, -(2**31), -(2**31), 2147483520, 1, -1, 0])

    def test_no_libm_call_per_output_sample(self):
        """The S32 conversion runs for every output sample (352800 a second at 176.4 kHz): no lrint() call."""
        nm = subprocess.run(["nm", "-u", str(self.host)], capture_output=True, text=True, check=True).stdout
        self.assertNotRegex(nm, r"\blrint")


    def test_dsd_gain_is_off_without_the_flag(self):
        # Without CAPSTAN_DSP_DSD the host cannot see a DSD track (no MPD), so the gain must not run:
        # PCM stays bit-perfect even if dsd_gain_db is set.
        rnd = random.Random(3)
        samples = [rnd.randint(-(2**31) + 1, 2**31 - 1) for _ in range(2 * 4096)]
        data = s32(samples)
        r = self.run_host(data, "dsd_gain_db=3\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, data)

    def test_dsd_gain_plus_limiter(self):
        rate, frames = 48000, 24000
        # A -6 dBFS tone with +3 dB ends at -3 dBFS, under the -1 dBFS ceiling: gain only, plus 1 ms delay.
        data = s32(sine(rate, 997.0, 0.5, frames))
        base = level_db(from_s32(data), 4800)
        r = self.run_host(data, "dsd_gain_db=3\n", extra_env={"CAPSTAN_DSP_DSD": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = from_s32(r.stdout)
        # The limiter's 1 ms look-ahead is flushed at the end, so the stream is 1 ms longer.
        self.assertGreaterEqual(len(out), len(data) // 4)
        self.assertAlmostEqual(level_db(out, 4800), base + 3.0, delta=0.1)
        # A full-scale tone would be +3 dB over 0 dBFS; the limiter holds the ceiling.
        loud = s32(sine(rate, 997.0, 1.0, frames))
        r = self.run_host(loud, "dsd_gain_db=3\n", extra_env={"CAPSTAN_DSP_DSD": "1"})
        ceiling = 10 ** (-1 / 20) * FULL
        limited = from_s32(r.stdout)
        self.assertLessEqual(max(abs(x) for x in limited), ceiling + 1)
        self.assertGreater(max(abs(x) for x in limited[2 * 4800:]), 0.98 * ceiling)
        # Zero (off) is passthrough even with the force flag.
        r = self.run_host(data, "dsd_gain_db=0\n", extra_env={"CAPSTAN_DSP_DSD": "1"})
        self.assertEqual(r.stdout, data)

    # DSD128/DSD256 reach the dsp pipe as 705.6/1411.2 kHz PCM (MPD's dsd2pcm); the DAC stops at 384 kHz.
    # The host halves the rate with halfband FIRs before the chain. --stdout assumes a 384 kHz device.
    def _tone_frames(self, rate, freq, amp, frames):
        return s32(sine(rate, freq, amp, frames))

    def _fit(self, out: list[int], rate: int, freq: float, skip: int) -> tuple[float, float]:
        """least-squares fit of a sine at freq: (amplitude re full scale, rms residual re full scale)"""
        xs = out[2 * skip:len(out) - 2 * skip:2]  # the tone's start and end ring through the filter: left out
        w = 2 * math.pi * freq / rate
        ss = sc = cc = ys = yc = 0.0
        for i, y in enumerate(xs):
            n = i + skip
            sn, cn = math.sin(w * n), math.cos(w * n)
            ss += sn * sn; sc += sn * cn; cc += cn * cn; ys += y * sn; yc += y * cn
        det = ss * cc - sc * sc
        a = (ys * cc - yc * sc) / det
        b = (yc * ss - ys * sc) / det
        res = sum((y - a * math.sin(w * (i + skip)) - b * math.cos(w * (i + skip))) ** 2 for i, y in enumerate(xs))
        return math.hypot(a, b) / FULL, math.sqrt(res / len(xs)) / FULL, b / FULL

    def test_dsd128_rate_is_decimated_to_352800(self):
        rate, frames = 705600, 70560
        data = self._tone_frames(rate, 1000.0, 0.5, frames)
        r = self.run_host(data, None, rate=str(rate))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decimation by 2 to 352800 Hz", r.stderr.decode())
        self.assertIn("stdout at 352800 Hz", r.stderr.decode())
        out = from_s32(r.stdout)
        self.assertLessEqual(abs(len(out) // 2 - frames // 2), 4)  # same duration, half the frames
        amp, res, quad = self._fit(out, 352800, 1000.0, 2000)
        self.assertAlmostEqual(amp, 0.5, delta=0.5 * 0.001)     # flat passband (< 0.01 dB)
        self.assertLess(abs(quad), 1e-4)                       # time-aligned: the filter delay is removed
        self.assertLess(res, 1e-6)                             # clean: residual under -120 dBFS
        loud = self._tone_frames(rate, 30000.0, 0.9, frames)   # ultrasonic but in band: kept
        out = from_s32(self.run_host(loud, None, rate=str(rate)).stdout)
        self.assertAlmostEqual(self._fit(out, 352800, 30000.0, 2000)[0], 0.9, delta=0.9 * 0.001)

    def test_decimation_rejects_images(self):
        # 250 kHz at 705.6 kHz would fold to 102.8 kHz at 352.8 kHz; 200 kHz to 152.8 kHz
        for rate, freq, _out_rate in ((705600, 250000.0, 352800), (705600, 200000.0, 352800),
                                      (1411200, 400000.0, 352800), (1411200, 250000.0, 352800)):
            with self.subTest(rate=rate, freq=freq):
                frames = rate // 20
                r = self.run_host(self._tone_frames(rate, freq, 1.0, frames), None, rate=str(rate))
                self.assertEqual(r.returncode, 0, r.stderr)
                out = from_s32(r.stdout)
                peak = max(abs(x) for x in out[2 * 1000:-2 * 1000]) / FULL  # away from the tone's edges
                self.assertLess(peak, 10 ** (-100 / 20), f"{freq} Hz leaks at {20 * math.log10(peak + 1e-30):.1f} dB")

    def test_dsd256_rate_is_decimated_twice(self):
        rate, frames = 1411200, 141120
        r = self.run_host(self._tone_frames(rate, 1000.0, 0.5, frames), None, rate=str(rate), fmt="32")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decimation by 4 to 352800 Hz", r.stderr.decode())
        out = from_s32(r.stdout)
        self.assertLessEqual(abs(len(out) // 2 - frames // 4), 4)
        amp, res, quad = self._fit(out, 352800, 1000.0, 2000)
        self.assertAlmostEqual(amp, 0.5, delta=0.5 * 0.001)
        self.assertLess(abs(quad), 1e-4)
        self.assertLess(res, 1e-6)

    def test_decimation_float_input_and_odd_lengths(self):
        rate = 705600
        vals = array.array("f", [0.25 * math.sin(2 * math.pi * 1000 * (n // 2) / rate) for n in range(2 * 30001)])
        r = self.run_host(vals.tobytes(), None, rate=str(rate), fmt="f")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = from_s32(r.stdout)
        self.assertLessEqual(abs(len(out) // 2 - 30001 // 2), 4)
        self.assertAlmostEqual(self._fit(out, 352800, 1000.0, 2000)[0], 0.25, delta=0.25 * 0.001)

    def test_rates_the_dac_takes_are_not_decimated(self):
        rnd = random.Random(11)
        data = s32([rnd.randint(-(2**31), 2**31 - 1) for _ in range(2 * 3000)])
        for rate in ("352800", "384000"):
            with self.subTest(rate=rate):
                r = self.run_host(data, None, rate=rate)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, data)  # PCM bit-perfect, no decimation
                self.assertNotIn("decimation", r.stderr.decode())
        # a 192 kHz device (override): 384 kHz is halved, 192 kHz passes
        r = self.run_host(data, None, rate="192000", extra_env={"CAPSTAN_DSP_MAX_RATE": "192000"})
        self.assertEqual(r.stdout, data)
        r = self.run_host(data, None, rate="384000", extra_env={"CAPSTAN_DSP_MAX_RATE": "192000"})
        self.assertIn("decimation by 2 to 192000 Hz", r.stderr.decode())
        # can't be halved down far enough (3 stages max), or an odd rate: refused
        r = self.run_host(b"", None, rate="3072000", extra_env={"CAPSTAN_DSP_MAX_RATE": "44100"})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.run_host(b"", None, rate="705601").returncode, 2)

    # The AM2's machine driver lists 2822400 among its rates (for DSD formats), so for S32_LE rate_max says
    # 2822400 while 705600 is refused. CAPSTAN_DSP_STDOUT_RATES stands in for that rate list.
    AM2_RATES = "11025,22050,44100,48000,88200,96000,176400,192000,352800,384000,2822400"

    def test_rate_max_above_the_real_list_is_capped(self):
        for rate, factor in ((705600, 2), (1411200, 4)):
            with self.subTest(rate=rate):
                frames = rate // 50
                r = self.run_host(self._tone_frames(rate, 1000.0, 0.5, frames), None, rate=str(rate),
                                  extra_env={"CAPSTAN_DSP_STDOUT_RATES": self.AM2_RATES})
                err = r.stderr.decode()
                self.assertEqual(r.returncode, 0, err)
                self.assertIn("rate_max 2822400, cap 384000", err)
                self.assertIn(f"decimation by {factor} to 352800 Hz", err)
                self.assertIn("stdout at 352800 Hz", err)
                self.assertNotIn(f"stdout at {rate} Hz", err)
                self.assertLessEqual(abs(len(from_s32(r.stdout)) // 2 - frames // factor), 4)

    def test_candidate_rates_must_be_in_the_device_list(self):
        # a device whose list skips 352800 but takes 176400: DSD128 needs two halvings
        rate = 705600
        r = self.run_host(self._tone_frames(rate, 1000.0, 0.5, rate // 50), None, rate=str(rate),
                          extra_env={"CAPSTAN_DSP_STDOUT_RATES": "44100,176400,2822400"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decimation by 4 to 176400 Hz", r.stderr.decode())
        r = self.run_host(b"", None, rate=str(rate), extra_env={"CAPSTAN_DSP_STDOUT_RATES": "48000,2822400"})
        self.assertEqual(r.returncode, 2)  # nothing reachable by halving

    def test_einval_at_open_halves_and_retries(self):
        # the probe can't rule 705600 out (cap raised to 768000), hw_params refuses it: halve and open again
        rate, frames = 705600, 14112
        r = self.run_host(self._tone_frames(rate, 1000.0, 0.5, frames), None, rate=str(rate),
                          extra_env={"CAPSTAN_DSP_MAX_RATE": "768000", "CAPSTAN_DSP_STDOUT_REFUSE": "705600"})
        err = r.stderr.decode()
        self.assertEqual(r.returncode, 0, err)
        self.assertIn("stdout at 705600 Hz S32_LE stereo: Invalid argument", err)
        self.assertIn("retrying at 352800 Hz", err)
        self.assertIn("decimation by 2 to 352800 Hz", err)
        out = from_s32(r.stdout)
        self.assertLessEqual(abs(len(out) // 2 - frames // 2), 4)
        self.assertAlmostEqual(self._fit(out, 352800, 1000.0, 1000)[0], 0.5, delta=0.5 * 0.001)

    def test_pcm_with_the_device_list_stays_bit_perfect(self):
        rnd = random.Random(5)
        data = s32([rnd.randint(-(2**31), 2**31 - 1) for _ in range(2 * 3000)])
        for rate in ("44100", "352800", "384000"):
            with self.subTest(rate=rate):
                r = self.run_host(data, None, rate=rate, extra_env={"CAPSTAN_DSP_STDOUT_RATES": self.AM2_RATES})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, data)
                self.assertNotIn("decimation", r.stderr.decode())

    def test_dsd128_gain_and_limiter_after_decimation(self):
        rate, frames = 705600, 70560
        r = self.run_host(self._tone_frames(rate, 997.0, 0.5, frames), "dsd_gain_db=3\n",
                          rate=str(rate), extra_env={"CAPSTAN_DSP_DSD": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = from_s32(r.stdout)
        self.assertAlmostEqual(level_db(out, 4000), 20 * math.log10(0.5) + 3.0, delta=0.05)
        cfg = "dsd_gain_db=3\neq=on\neq_bands=0,0,7,0,0,0,0,0,0,0\n"
        r = self.run_host(self._tone_frames(rate, 997.0, 1.0, frames), cfg,
                          rate=str(rate), extra_env={"CAPSTAN_DSP_DSD": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("eq: eq-rbj", r.stderr.decode())
        limited = from_s32(r.stdout)
        ceiling = 10 ** (-1 / 20) * FULL
        self.assertLessEqual(max(abs(x) for x in limited), ceiling + 1)
        self.assertGreater(max(abs(x) for x in limited[2 * 4000:]), 0.5 * ceiling)

    def test_peq_filters_and_preamp(self):
        rate, frames = 48000, 24000
        tone_1k = s32(sine(rate, 1000.0, 0.25, frames))
        tone_100 = s32(sine(rate, 100.0, 0.25, frames))
        tone_10k = s32(sine(rate, 10000.0, 0.25, frames))
        base = level_db(from_s32(tone_1k), 4800)

        # Peaking +6 dB at 1 kHz with -6 dB preamp -> 1 kHz stays at base, 100 Hz drops by ~6 dB
        cfg = "peq=on\npeq_preamp_db=-6\npeq_bands=PK:1000:6:2.0\n"
        r = self.run_host(tone_1k, cfg)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("peq: peq-rbj", r.stderr.decode())
        self.assertAlmostEqual(level_db(from_s32(r.stdout), 4800), base, delta=0.1)
        r_lo = self.run_host(tone_100, cfg)
        self.assertAlmostEqual(level_db(from_s32(r_lo.stdout), 4800), base - 6.0, delta=0.15)

        # Low shelf +6 dB at 200 Hz (Q=0.71) with -6 dB preamp -> 100 Hz boosted vs 10 kHz
        cfg_ls = "peq=on\npeq_preamp_db=-6\npeq_bands=LS:200:6:0.71\n"
        lv_lo = level_db(from_s32(self.run_host(tone_100, cfg_ls).stdout), 4800)
        lv_hi = level_db(from_s32(self.run_host(tone_10k, cfg_ls).stdout), 4800)
        self.assertGreater(lv_lo - lv_hi, 4.5)

        # High shelf -6 dB at 4000 Hz -> 10 kHz attenuated, 100 Hz untouched
        cfg_hs = "peq=on\npeq_bands=HS:4000:-6:0.71\n"
        self.assertAlmostEqual(level_db(from_s32(self.run_host(tone_100, cfg_hs).stdout), 4800), base, delta=0.15)
        self.assertLess(level_db(from_s32(self.run_host(tone_10k, cfg_hs).stdout), 4800), base - 4.5)

        # Low-pass at 1 kHz attenuates 10 kHz heavily; high-pass at 1 kHz attenuates 100 Hz heavily
        lp = self.run_host(tone_10k, "peq=on\npeq_bands=LP:1000:0:0.707\n").stdout
        hp = self.run_host(tone_100, "peq=on\npeq_bands=HP:1000:0:0.707\n").stdout
        self.assertLess(level_db(from_s32(lp), 4800), base - 30.0)
        self.assertLess(level_db(from_s32(hp), 4800), base - 30.0)

        # Bands above 0.45*rate are skipped gracefully without failing the profile
        r_hi = self.run_host(tone_1k, "peq=on\npeq_bands=PK:1000:-3:1.4;HS:23000:4:0.71\n")
        self.assertEqual(r_hi.returncode, 0, r_hi.stderr)
        self.assertAlmostEqual(level_db(from_s32(r_hi.stdout), 4800), base - 3.0, delta=0.15)

        # Rejects malformed specs cleanly (bit-exact passthrough)
        for bad in ("XX:1000:3:1.0", "PK:5:3:1.0", "PK:1000:30:1.0", "PK:1000:3:0.01", "PK:1000:3"):
            r_bad = self.run_host(tone_1k, f"peq=on\npeq_bands={bad}\n")
            self.assertEqual(r_bad.stdout, tone_1k, bad)

        # peq=off is bit-exact even with peq_bands and peq_preamp_db present
        self.assertEqual(self.run_host(tone_1k, "peq=off\npeq_preamp_db=-6\npeq_bands=PK:1000:6:1.0\n").stdout, tone_1k)

    def test_crossfeed_mono_invariance_and_separation(self):
        rate, frames = 48000, 24000
        # 1. Mono invariance: L == R comes out at exact 0 dB across LF, mid, and HF (zero coloration)
        for freq in (80.0, 700.0, 10000.0):
            mono = s32(sine(rate, freq, 0.25, frames))
            base = level_db(from_s32(mono), 4800)
            r = self.run_host(mono, "crossfeed=default\n")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("crossfeed: crossfeed-bs2b", r.stderr.decode())
            self.assertAlmostEqual(level_db(from_s32(r.stdout), 4800), base, delta=0.05)

        # 2. Hard-panned LF (60 Hz left-only): L - R separation matches preset feed_db
        left_60 = []
        for n in range(frames):
            v = int(round(0.25 * math.sin(2 * math.pi * 60.0 * n / rate) * (FULL - 1)))
            left_60 += [v, 0]
        data_60 = s32(left_60)
        presets = (("default", 4.5), ("cmoy", 6.0), ("jmeier", 9.5), ("subtle", 12.0), ("700,8.0", 8.0))
        for preset, expected_db in presets:
            r = self.run_host(data_60, f"crossfeed={preset}\n")
            self.assertEqual(r.returncode, 0, r.stderr)
            out = from_s32(r.stdout)
            l_db = level_db(out, 4800)
            # right channel sits at odd indices
            r_samples = out[2 * 4800 + 1::2]
            r_db = 20 * math.log10(math.sqrt(sum(x * x for x in r_samples) / len(r_samples)) * math.sqrt(2) / FULL)
            self.assertAlmostEqual(l_db - r_db, expected_db, delta=0.35, msg=preset)

        # 3. Hard-panned HF (10 kHz left-only): full stereo separation preserved (>20 dB)
        left_10k = []
        for n in range(frames):
            v = int(round(0.25 * math.sin(2 * math.pi * 10000.0 * n / rate) * (FULL - 1)))
            left_10k += [v, 0]
        out_hf = from_s32(self.run_host(s32(left_10k), "crossfeed=default\n").stdout)
        l_hf = level_db(out_hf, 4800)
        r_hf_s = out_hf[2 * 4800 + 1::2]
        r_hf = 20 * math.log10(math.sqrt(sum(x * x for x in r_hf_s) / len(r_hf_s)) * math.sqrt(2) / FULL)
        self.assertGreater(l_hf - r_hf, 20.0)

        # 4. Off is bit-exact; invalid values decline cleanly
        self.assertEqual(self.run_host(data_60, "crossfeed=off\n").stdout, data_60)
        for bad in ("bogus", "100,4.5", "700,25.0", "700"):
            self.assertEqual(self.run_host(data_60, f"crossfeed={bad}\n").stdout, data_60, bad)

    def test_list_plugins(self):
        r = subprocess.run([str(self.host), "--list-plugins", "--plugin-dir", str(self.plugins)],
                           capture_output=True, text=True, check=True)
        j = json.loads(r.stdout)
        self.assertEqual(j["abi"], 1)
        self.assertEqual(j["capabilities"], ["crossfeed", "eq", "limiter", "peq"])
        self.assertEqual({p["name"] for p in j["plugins"]}, {"eq-rbj", "peq-rbj", "crossfeed-bs2b", "limiter"})
        bogus = self.t / "bogus"
        bogus.mkdir(exist_ok=True)
        (bogus / "junk.so").write_bytes(b"not an elf")
        r = subprocess.run([str(self.host), "--list-plugins", "--plugin-dir", str(bogus)],
                           capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(r.stdout)["plugins"], [])

    def _only(self, name: str) -> Path:
        d = self.t / ("only-" + name)
        if not d.exists():
            d.mkdir()
            (d / name).symlink_to(self.plugins / name)
        return d


class LimiterMatchesReference(unittest.TestCase):
    """plugin_limiter.c keeps the window minimum in a monotonic queue; tests/limiter-reference.c is the old full
    scan of the look-ahead window. Same input, same rate, any block size: the output must be bit-identical."""

    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        t = Path(cls._t.name)
        cls.new, cls.ref, cls.runner = t / "limiter.so", t / "limiter-ref.so", t / "plugin-run"
        subprocess.run([CC, *CFLAGS, "-shared", "-o", str(cls.new), str(PKG / "plugin_limiter.c"), "-lm"], check=True)
        subprocess.run([CC, *CFLAGS, "-shared", "-o", str(cls.ref), str(PKG / "tests" / "limiter-reference.c"),
                        "-lm"], check=True)
        subprocess.run([CC, *CFLAGS, "-o", str(cls.runner), str(PKG / "tests" / "plugin-run.c"), "-ldl"], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def run_plugin(self, so: Path, data: bytes, rate: int, block: int, *kv: str) -> bytes:
        r = subprocess.run([str(self.runner), str(so), str(rate), str(block), *kv], input=data, capture_output=True,
                           check=True)
        return r.stdout

    @staticmethod
    def signal(rate: int, seconds: float, seed: int) -> bytes:
        rnd = random.Random(seed)
        out = array.array("f")
        for n in range(int(rate * seconds)):
            burst = 1.7 if (n // 997) % 7 == 0 else 0.8   # peaks well over the ceiling, then quiet stretches
            env = burst * (0.5 + 0.5 * math.sin(n * 2e-4))
            out.append(env * rnd.uniform(-1, 1))
            out.append(env * rnd.uniform(-1, 1) * (0.3 if n % 5000 < 900 else 1.0))
        return out.tobytes()

    def test_bit_identical_at_all_rates_and_blocks(self):
        for rate in (44100, 48000, 96000, 176400, 192000):
            data = self.signal(rate, 0.6, rate)
            for block in (32, 1024, 4096):
                with self.subTest(rate=rate, block=block):
                    a = self.run_plugin(self.ref, data, rate, block)
                    b = self.run_plugin(self.new, data, rate, block)
                    self.assertEqual(len(a), len(data))
                    self.assertEqual(a, b)

    def test_bit_identical_with_other_ceiling(self):
        data = self.signal(176400, 0.4, 7)
        self.assertEqual(self.run_plugin(self.ref, data, 176400, 512, "limiter_ceiling_db=-6"),
                         self.run_plugin(self.new, data, 176400, 512, "limiter_ceiling_db=-6"))


if __name__ == "__main__":
    unittest.main()
