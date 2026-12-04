#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""vinyl-am2 (the Vinyl colour stage), built and run on the build host with SYNTHETIC settings files only (the
player's own vinylcoeff.csv is never part of this repository): the file check, each block on its own, block-size
independence, and the host's color slot."""
from __future__ import annotations

import array
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
DSP = PKG.parent / "capstan-dsp"
CC = os.environ.get("CC", "cc")
CFLAGS = ["-O2", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror", "-ffp-contract=off", "-fPIC",
          f"-I{PKG}"]


def columns():
    c = ["", "vinyl_vib_is_enable", "uvinyl_vib_delay_time_usec"]
    def bank(pfx, n):
        for k in ("type", "order", "fc"):
            c.extend(f"{pfx}_iir2_{k}[{i}][{ch}]" for i in range(n) for ch in (0, 1))
        for k in ("gain", "qval", "a0", "a1", "a2", "b1", "b2"):
            c.extend(f"f_{pfx}_iir2_{k}[{i}][{ch}]" for i in range(n) for ch in (0, 1))
    bank("vinyl_vib", 10)
    c += ["f_vinyl_vib_gain[0]", "f_vinyl_vib_gain[1]", "arm_resonance_is_enable"]
    c += [f"f_arm_resonance_{k}_{w}" for w in ("freq", "gain") for k in "abm"]
    c += ["stylus_scratch_is_enable"]
    c += [f"stylus_scratch_sg_waveform[{i}]" for i in range(10)] + [f"f_stylus_scratch_sg_freq[{i}]" for i in range(10)]
    c += [f"f_stylus_scratch_sg_{k}[{i}][{ch}]" for k in ("gain", "phase") for i in range(10) for ch in (0, 1)]
    c += [f"stylus_scratch_sg_is_{k}[{i}]" for k in ("invert", "direct") for i in range(10)]
    bank("stylus_scratch", 10)
    c += ["f_stylus_scratch_gain[0]", "f_stylus_scratch_gain[1]", "surface_noise_is_enable"]
    c += [f"f_surface_noise_mls_gain[{ch}]" for ch in (0, 1)]
    bank("surface_noise", 16)
    c += [f"f_surface_noise_{k}_gain[{ch}]" for k in ("a", "b", "c", "cartridge") for ch in (0, 1)]
    c += ["cartridge_is_enable"]
    bank("cartridge", 10)
    c += [f"f_{k}[{ch}]" for k in ("cartridge_pre_gain", "cartridge_post_gain", "original_input_gain", "final_gain")
          for ch in (0, 1)]
    return c


def csv(rows: dict[int, dict[str, float]]) -> str:
    cols = columns()
    lines = [",".join(cols), ",note", ",,", ",label"]
    for t in range(20):
        vals = rows.get(t, {})
        lines.append(",".join([str(t)] + [f"{vals.get(n, 0)} " for n in cols[1:]]))
    return "\n".join(lines) + "\n"


def f32(xs) -> bytes:
    return array.array("f", xs).tobytes()


def from_f32(b: bytes) -> list[float]:
    a = array.array("f")
    a.frombytes(b)
    return list(a)


def rms_db(xs) -> float:
    return 10 * math.log10(sum(x * x for x in xs) / len(xs))


class Vinyl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        t = cls.t = Path(cls._t.name)
        cls.pdir = t / "plugins"
        cls.pdir.mkdir()
        subprocess.run([CC, *CFLAGS, "-shared", "-o", str(cls.pdir / "vinyl-am2.so"), str(PKG / "plugin_vinyl.c"),
                        str(PKG / "vinyl.c"), str(PKG / "dsee" / "sha256.c"), "-lm"], check=True)
        cls.runner = t / "plugin-run"
        subprocess.run([CC, "-O2", "-std=c11", "-Wall", f"-I{DSP}", "-o", str(cls.runner),
                        str(DSP / "tests" / "plugin-run.c"), "-ldl"], check=True)
        cls.host = t / "capstan-dsp"
        subprocess.run([CC, *CFLAGS, f"-I{DSP}", "-o", str(cls.host), str(DSP / "capstan-dsp.c"), "-lasound", "-ldl",
                        "-lm"], check=True)
        subprocess.run([CC, *CFLAGS, f"-I{DSP}", "-shared", "-o", str(cls.pdir / "limiter.so"),
                        str(DSP / "plugin_limiter.c"), "-lm"], check=True)
        cls.file = t / "vinylcoeff.csv"
        dry_only = {"original_input_gain": 0}
        vib = {"vinyl_vib_is_enable": 1, "uvinyl_vib_delay_time_usec": 12000, "f_vinyl_vib_gain[0]": -20,
               "f_vinyl_vib_gain[1]": -20}
        noise = {"surface_noise_is_enable": 1, "f_surface_noise_mls_gain[0]": -40, "f_surface_noise_mls_gain[1]": -40,
                 "f_original_input_gain[0]": -110, "f_original_input_gain[1]": -110}
        scratch = {"stylus_scratch_is_enable": 1, "stylus_scratch_sg_waveform[0]": 9, "f_stylus_scratch_sg_freq[0]": 10,
                   "f_stylus_scratch_sg_phase[0][1]": 0.25, "stylus_scratch_sg_is_invert[0]": 1,
                   "f_stylus_scratch_gain[0]": -6, "f_stylus_scratch_gain[1]": -6,
                   "f_original_input_gain[0]": -110, "f_original_input_gain[1]": -110}
        peak = dict(vib, **{"vinyl_vib_iir2_type[0][0]": 1007, "vinyl_vib_iir2_type[0][1]": 1007,
                            "vinyl_vib_iir2_order[0][0]": 2, "vinyl_vib_iir2_order[0][1]": 2,
                            "vinyl_vib_iir2_fc[0][0]": 50, "vinyl_vib_iir2_fc[0][1]": 50,
                            "f_vinyl_vib_iir2_gain[0][0]": 13, "f_vinyl_vib_iir2_gain[0][1]": 13,
                            "f_vinyl_vib_iir2_qval[0][0]": 3, "f_vinyl_vib_iir2_qval[0][1]": 3,
                            "surface_noise_is_enable": 1, "f_surface_noise_mls_gain[0]": -48,
                            "f_surface_noise_mls_gain[1]": -48, "arm_resonance_is_enable": 1,
                            "f_arm_resonance_a_freq": 10.5, "f_arm_resonance_a_gain": -54,
                            "f_arm_resonance_m_gain": -110, "f_arm_resonance_b_gain": -110})
        cls.file.write_text(csv({1: dry_only, 2: vib, 3: noise, 4: scratch, 6: peak}))
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith("CAPSTAN_")}
        cls.env.update(CAPSTAN_VINYL_FILE=str(cls.file), CAPSTAN_VINYL_ANY_FILE="1")

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def run_plugin(self, rate, data, *kv, block=1024, env=None):
        return subprocess.run([str(self.runner), str(self.pdir / "vinyl-am2.so"), str(rate), str(block), *kv],
                              input=data, capture_output=True, env=env or self.env, check=False)

    def test_declines(self):
        data = f32([0.0] * 64)
        for kv in (("vinyl=off",), ("vinyl=0",), ("vinyl=20",), ("vinyl=x",), ()):
            self.assertEqual(self.run_plugin(48000, data, *kv).returncode, 3, kv)
        no_file = dict(self.env, CAPSTAN_VINYL_FILE=str(self.t / "missing.csv"))
        r = self.run_plugin(48000, data, "vinyl=1", env=no_file)
        self.assertEqual(r.returncode, 3)
        self.assertIn(b"not found", r.stderr)
        strict = {k: v for k, v in self.env.items() if k != "CAPSTAN_VINYL_ANY_FILE"}
        r = self.run_plugin(48000, data, "vinyl=1", env=strict)  # a file that isn't the player's: refused
        self.assertEqual(r.returncode, 3)
        self.assertIn(b"sha256", r.stderr)
        bad = self.t / "bad.csv"
        bad.write_text("a,b,c\n1,2,3\n")
        r = self.run_plugin(48000, data, "vinyl=1", env=dict(self.env, CAPSTAN_VINYL_FILE=str(bad)))
        self.assertEqual(r.returncode, 3)

    def test_dry_only_is_bit_exact(self):
        xs = [math.sin(n * 0.01) * 0.9 for n in range(2 * 5000)] + [1.0, -1.0, 1e-30, -0.0]
        data = f32(xs)
        r = self.run_plugin(44100, data, "vinyl=1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, data)

    def test_vib_is_a_delayed_copy(self):
        for rate in (44100, 48000, 96000, 352800):
            n = rate // 20
            xs = [0.0] * (2 * n)
            xs[0] = xs[1] = 0.5
            out = from_f32(self.run_plugin(rate, f32(xs), "vinyl=2").stdout)
            d = round(0.012 * rate)
            self.assertEqual(out[0], 0.5)
            self.assertTrue(all(v == 0.0 for v in out[2:2 * d]), rate)
            self.assertAlmostEqual(out[2 * d], 0.5 * 10 ** (-20 / 20), places=6)  # all-bypass bank: a plain copy

    def test_surface_noise_level_and_decorrelation(self):
        rate, n = 48000, 48000
        out = from_f32(self.run_plugin(rate, f32([0.0] * (2 * n)), "vinyl=3").stdout)
        L, R = out[0::2], out[1::2]
        self.assertAlmostEqual(rms_db(L), -40.0, delta=0.05)
        self.assertAlmostEqual(rms_db(R), -40.0, delta=0.05)
        corr = sum(a * b for a, b in zip(L, R, strict=False)) / math.sqrt(sum(a * a for a in L) * sum(b * b for b in R))
        self.assertLess(abs(corr), 0.02)

    def test_scratch_clicks(self):
        rate, n = 48000, 48000
        out = from_f32(self.run_plugin(rate, f32([0.0] * (2 * n)), "vinyl=4").stdout)
        L, R = out[0::2], out[1::2]
        starts = [i for i in range(n) if L[i] != 0.0 and (i == 0 or L[i - 1] == 0.0)]
        self.assertEqual(len(starts), 10)  # 10 Hz for one second
        self.assertTrue(all(abs((b - a) - rate / 10) <= 1 for a, b in zip(starts, starts[1:], strict=False)))
        self.assertAlmostEqual(max(L), 10 ** (-6 / 20), delta=0.01)
        self.assertLess(min(R), -0.4)  # inverted on the right, a quarter period later
        self.assertEqual(max(R), 0.0)

    def test_block_size_does_not_matter(self):
        xs = [math.sin(n * 0.003) * 0.5 for n in range(2 * 20000)]
        a = self.run_plugin(48000, f32(xs), "vinyl=6", block=32).stdout
        b = self.run_plugin(48000, f32(xs), "vinyl=6", block=4096).stdout
        self.assertEqual(a, b)
        self.assertNotEqual(a, f32(xs))

    def test_host_color_slot(self):
        conf = self.t / "chain.conf"
        conf.write_text("vinyl=2\n")
        xs = array.array("i", [0] * (2 * 4800))
        xs[0] = xs[1] = 2**28
        r = subprocess.run([str(self.host), "--stdout", "--rate", "48000", "--format", "32", "--config", str(conf),
                            "--plugin-dir", str(self.pdir)], input=xs.tobytes(), capture_output=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"color: vinyl-am2", r.stderr)
        out = array.array("i")
        out.frombytes(r.stdout)
        self.assertNotEqual(out.tobytes(), xs.tobytes())
        conf.write_text("vinyl=off\n")
        r = subprocess.run([str(self.host), "--stdout", "--rate", "48000", "--format", "32", "--config", str(conf),
                            "--plugin-dir", str(self.pdir)], input=xs.tobytes(), capture_output=True, env=self.env)
        self.assertEqual(r.stdout, xs.tobytes())


if __name__ == "__main__":
    unittest.main()
