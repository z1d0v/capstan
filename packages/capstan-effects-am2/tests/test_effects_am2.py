#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-effects-am2 plugins, built and run on the build host:
- dcpl-am2: bit-exact against the player's own reference outputs (tests/dcpl-refs.sha256, 189 cases)
- normalizer-am2: bit-exact against the reference outputs (tests/normalizer-refs.sha256)
- eq-am2: flat is untouched; each band's gain at its centre matches the table's design gain
- with capstan-dsp: capability strings, and eq-am2 wins over eq-rbj where it supports the rate."""
from __future__ import annotations

import array
import cmath
import hashlib
import json
import math
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
DSP = PKG.parent / "capstan-dsp"
VEC = PKG / "tests" / "vectors"
CC = os.environ.get("CC", "cc")
CFLAGS = ["-O2", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror", "-ffp-contract=off", "-fPIC",
          f"-I{PKG}"]
PLUGINS = {
    "dcpl-am2.so": ["plugin_dcpl.c", "dcpl.c"],
    "eq-am2.so": ["plugin_eq_am2.c", "sony_eq.c"],
    "normalizer-am2.so": ["plugin_normalizer.c", "dynnorm.c"],
}


def refs(name: str):
    for line in (PKG / "tests" / name).read_text().splitlines():
        if line and not line.startswith("#"):
            yield line.split()


class Effects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        t = cls.t = Path(cls._t.name)
        cls.pdir = t / "plugins"
        cls.pdir.mkdir()
        for so, srcs in PLUGINS.items():
            subprocess.run([CC, *CFLAGS, "-shared", "-o", str(cls.pdir / so), *[str(PKG / s) for s in srcs], "-lm"],
                           check=True)
        cls.runner = t / "plugin-run"
        subprocess.run([CC, "-O2", "-std=c11", "-Wall", f"-I{DSP}", "-o", str(cls.runner),
                        str(DSP / "tests" / "plugin-run.c"), "-ldl"], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def run_plugin(self, so: str, rate, data: bytes, *kv: str, block=1024) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.runner), str(self.pdir / so), str(rate), str(block), *kv],
                              input=data, capture_output=True, check=False)

    def test_dcpl_bit_exact(self):
        n = 0
        for rate, typ, sig, sha in refs("dcpl-refs.sha256"):
            preset = typ.replace("type_", "").replace("_", "-", 1)
            data = (VEC / f"in_{rate}_{sig}.f32").read_bytes()
            for block in (1024, 96):  # the state carries across blocks
                r = self.run_plugin("dcpl-am2.so", rate, data, f"phase={preset}", block=block)
                self.assertEqual(r.returncode, 0)
                self.assertEqual(hashlib.sha256(r.stdout).hexdigest(), sha, f"{rate} {typ} {sig} block {block}")
            n += 1
        self.assertEqual(n, 189)

    def test_dcpl_declines(self):
        data = (VEC / "in_48000_noise.f32").read_bytes()
        for kv in ("phase=off", "phase=d-low", "phase=a-standard", "phase_mode=bogus"):
            args = [kv] if kv.startswith("phase=") else ["phase=b-normal", kv]
            self.assertEqual(self.run_plugin("dcpl-am2.so", 48000, data, *args).returncode, 3, kv)
        # backward-compat alias phase_mode=sony matches default phase_mode=am2
        a = self.run_plugin("dcpl-am2.so", 48000, data, "phase=b-normal", "phase_mode=am2")
        b = self.run_plugin("dcpl-am2.so", 48000, data, "phase=b-normal", "phase_mode=sony")
        self.assertEqual(a.returncode, 0)
        self.assertEqual(b.returncode, 0)
        self.assertEqual(a.stdout, b.stdout)

    def test_normalizer_bit_exact(self):
        n = 0
        for rate, mode, soft, sig, sha in refs("normalizer-refs.sha256"):
            data = (VEC / f"in_{rate}_{sig}.f32").read_bytes()
            r = self.run_plugin("normalizer-am2.so", rate, data, "normalizer=" + ("gentle" if mode == "1" else "on"),
                                f"normalizer_soft={soft}")
            self.assertEqual(r.returncode, 0)
            self.assertEqual(hashlib.sha256(r.stdout).hexdigest(), sha, f"{rate} mode {mode} soft {soft} {sig}")
            n += 1
        self.assertEqual(n, 48)
        self.assertEqual(self.run_plugin("normalizer-am2.so", 32000, b"", "normalizer=on").returncode, 3)

    def test_eq_am2_flat_untouched(self):
        data = (VEC / "in_48000_noise.f32").read_bytes()
        a = array.array("f")
        a.frombytes(data)
        a = array.array("f", [max(-1.0, min(1.0, x)) for x in a])  # the EQ clips at +-1 like the player
        r = self.run_plugin("eq-am2.so", 48000, a.tobytes(), "eq_bands=0,0,0,0,0,0,0,0,0,0")
        self.assertEqual(r.stdout, a.tobytes())

    def test_eq_am2_band_gains(self):
        fc = [31.25, 62.5, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
        n = 32768
        for rate in (48000, 96000):
            for band in range(10):
                for gain in (10.0, -10.0, 3.5):
                    bands = ["0"] * 10
                    bands[band] = str(gain)
                    imp = array.array("f", [0.0] * (2 * n))
                    imp[0] = imp[1] = 0.25
                    r = self.run_plugin("eq-am2.so", rate, imp.tobytes(), "eq_bands=" + ",".join(bands))
                    h = array.array("f")
                    h.frombytes(r.stdout)
                    w = 2 * math.pi * fc[band] / rate
                    resp = sum(h[2 * k] * cmath.exp(-1j * w * k) for k in range(n)) / 0.25
                    got = 20 * math.log10(abs(resp))
                    tol = 0.25 if band >= 2 else 0.8  # low bands: the float32 tables sit slightly off design
                    self.assertAlmostEqual(got, gain, delta=tol, msg=f"{rate} band {band} {gain:+} dB")
        self.assertEqual(self.run_plugin("eq-am2.so", 32000, b"", "eq_bands=1,0,0,0,0,0,0,0,0,0").returncode, 3)

    def test_host_capabilities_and_priority(self):
        host = self.t / "capstan-dsp"
        subprocess.run([CC, "-O2", "-std=c11", "-D_DEFAULT_SOURCE", f"-I{DSP}", "-o", str(host),
                        str(DSP / "capstan-dsp.c"), "-lasound", "-ldl", "-lm"], check=True)
        both = self.t / "both"
        both.mkdir()
        for so in PLUGINS:
            (both / so).symlink_to(self.pdir / so)
        for so, src in (("eq-rbj.so", "plugin_eq_rbj.c"), ("limiter.so", "plugin_limiter.c")):
            subprocess.run([CC, *CFLAGS, "-shared", "-o", str(both / so), str(DSP / src), "-lm"], check=True)
        j = json.loads(subprocess.run([str(host), "--list-plugins", "--plugin-dir", str(both)], capture_output=True,
                                      text=True, check=True).stdout)
        self.assertEqual(j["capabilities"], ["eq", "eq.am2", "limiter", "normalizer", "normalizer.gentle", "phase"])
        conf = self.t / "chain.conf"
        conf.write_text("eq=on\neq_bands=2,0,0,0,0,0,0,0,0,0\nphase=b-normal\nnormalizer=gentle\n")
        silence = bytes(8 * 2048)
        for rate, eq in (("48000", "eq-am2"), ("32000", "eq-rbj")):
            r = subprocess.run([str(host), "--stdout", "--rate", rate, "--config", str(conf),
                                "--plugin-dir", str(both)], input=silence, capture_output=True, check=True)
            log = r.stderr.decode()
            self.assertIn(f"eq: {eq}", log)
            self.assertIn("phase: dcpl-am2", log)
            self.assertIn("limiter: limiter", log)
            if rate == "48000":
                self.assertIn("normalizer: normalizer-am2", log)
            else:
                self.assertIn("normalizer: no plugin for 32000 Hz", log)


if __name__ == "__main__":
    unittest.main()
