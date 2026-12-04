#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""DSEE Ultimate plugin (dsee-am2):
- the track rules (dsee_gate.c), on the build host;
- the loader, the plugin and the host protocol (rates, latency, drain, seek, track changes, toggles), against a
  stand-in vendor library (tests/fake-dsee-vendor.c): needs aarch64 (natively, or CAPSTAN_AARCH64_CC plus
  CAPSTAN_AARCH64_RUN, e.g. "qemu-aarch64 -L <aarch64 root>");
- bit-exactness against reference outputs (tests/dsee-refs.sha256) with the real files from your own firmware:
  also needs CAPSTAN_DSEE_TEST_VENDOR=<folder with the three files>. Skipped otherwise; the files are never
  part of this repository. CAPSTAN_AARCH64_CFLAGS / CAPSTAN_AARCH64_LDFLAGS build the plugin with other flags
  (e.g. makepkg's).
- the dsee/ manifest (dsee.sha256, checked by the PKGBUILD) is up to date."""
from __future__ import annotations

import array
import hashlib
import json
import os
import platform
import shlex
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
DSP = PKG.parent / "capstan-dsp"
CC = os.environ.get("CC", "cc")
VENDOR = os.environ.get("CAPSTAN_DSEE_TEST_VENDOR")
LIB, MODEL, CFG = "libIzmEffectProcessor.so", "DseeAi_ICX1293.bin", "DseeAi_ICX1293.dcfg"

# (input rate, output rate, codec, bitrate): the library's own codec numbers (2 MP3, 3 AAC, 4 WMA, 11 Vorbis,
# 16 lossless, -1 unknown)
REF_CASES = [
    (44100, 44100, 2, 128), (44100, 88200, 2, 128), (44100, 176400, 2, 128), (44100, 176400, 2, 320),
    (48000, 192000, 3, 256), (48000, 96000, 3, 128), (44100, 176400, 3, 96), (44100, 176400, 11, 160),
    (44100, 176400, 4, 128), (44100, 176400, -1, -1), (44100, 176400, 16, -1), (48000, 192000, 16, -1),
    (48000, 48000, 2, 192),
]


def frames_for(rate: int) -> int:
    return (43 if rate == 44100 else 46) * 1024


def make_input(rate: int, planar: bool = True) -> bytes:
    """About one second of low-passed noise at -6 dBFS, the same on every machine (float32)."""
    n = frames_for(rate)
    chans = []
    for seed in (1, 2):
        s, y, out = seed, 0.0, array.array("f")
        for _ in range(n):
            s = (s * 1664525 + 1013904223) & 0xFFFFFFFF
            x = s / 2147483648.0 - 1.0
            y += 0.35 * (x - y)
            out.append(0.5 * y)
        chans.append(out)
    if planar:
        return chans[0].tobytes() + chans[1].tobytes()
    il = array.array("f", [0.0]) * (2 * n)
    il[0::2], il[1::2] = chans[0], chans[1]
    return il.tobytes()


def floats(b: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(b)
    return a


def aarch64():
    if platform.machine() in ("aarch64", "arm64"):
        return shlex.split(CC), []
    if os.environ.get("CAPSTAN_AARCH64_CC"):
        return (shlex.split(os.environ["CAPSTAN_AARCH64_CC"]),
                shlex.split(os.environ.get("CAPSTAN_AARCH64_RUN", "qemu-aarch64")))
    return None


TC = aarch64()


def build_plugin(out: Path, extra=(), env_cc=None) -> None:
    env = dict(os.environ, CC=" ".join(env_cc or TC[0]))
    # CAPSTAN_AARCH64_CFLAGS / _LDFLAGS: e.g. the distribution's makepkg flags, to test the packaged build
    env["CFLAGS"] = os.environ.get("CAPSTAN_AARCH64_CFLAGS", "")
    env["LDFLAGS"] = os.environ.get("CAPSTAN_AARCH64_LDFLAGS", "")
    subprocess.run(["sh", str(PKG / "dsee" / "build.sh"), str(out), *extra], check=True, env=env)


def build_helpers(out: Path) -> None:
    cc = TC[0]
    subprocess.run([*cc, "-O2", "-std=c11", "-Wall", f"-I{DSP}", "-o", str(out / "source-run"),
                    str(DSP / "tests" / "source-run.c"), "-ldl"], check=True)
    subprocess.run([*cc, "-O2", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", f"-I{PKG / 'dsee'}",
                    "-o", str(out / "dsee-run"),
                    str(PKG / "tests" / "dsee-run.c"), *map(str, sorted((out / "obj").glob("*.o"))), "-lm"], check=True)


class Gate(unittest.TestCase):
    """The track rules: the same as the player's own (any bit depth at 44.1/48 kHz, nothing at 32 kHz or below,
    no hi-res or DSD, lossless only when upsampling, unknown codecs as MP3 at 192 kbps)."""

    CASES = [
        # rate  sr     bits ch dsd suffix br mult -> reason codec bitrate out_rate
        ("44100 44100 16 2 0 flac 900 4", "ok 16 -1 176400"),
        ("44100 44100 24 2 0 flac 1500 4", "ok 16 -1 176400"),
        ("48000 48000 24 2 0 wav 2304 4", "ok 16 -1 192000"),
        ("44100 44100 16 2 0 FLAC 900 4", "ok 16 -1 176400"),
        ("48000 48000 32 2 0 aiff 3072 2", "ok 16 -1 96000"),
        ("44100 44100 16 2 0 flac 900 1", "lossless-1x 0 0 0"),
        ("88200 88200 24 2 0 flac 3000 4", "rate 0 0 0"),
        ("96000 96000 24 2 0 flac 3000 4", "rate 0 0 0"),
        ("192000 192000 24 2 0 wav 9216 4", "rate 0 0 0"),
        ("32000 32000 0 2 0 mp3 128 4", "rate 0 0 0"),
        ("22050 22050 0 2 0 m4a 64 4", "rate 0 0 0"),
        ("44100 44100 0 2 0 mp3 128 4", "ok 2 128 176400"),
        ("44100 44100 24 2 0 mp3 320 1", "ok 2 320 44100"),
        ("44100 44100 0 2 0 mp3 0 4", "ok 2 -1 176400"),
        ("44100 44100 0 2 0 mp3 1500 4", "ok 2 -1 176400"),
        ("48000 48000 0 2 0 m4a 256 4", "ok 3 256 192000"),
        ("44100 44100 0 2 0 aac 96 2", "ok 3 96 88200"),
        ("44100 44100 0 2 0 wma 128 4", "ok 4 128 176400"),
        ("44100 44100 0 2 0 ogg 160 4", "ok 11 160 176400"),
        ("44100 44100 16 2 0 ogg 800 4", "ok 16 -1 176400"),
        ("48000 48000 0 2 0 opus 96 4", "ok -1 -1 192000"),
        ("44100 44100 0 2 0 xyz 128 4", "ok -1 -1 176400"),
        ("44100 44100 16 2 0 - 0 4", "ok -1 -1 176400"),
        ("44100 0 0 0 0 - 0 4", "no-track-info 0 0 0"),
        ("2822400 0 0 2 1 dsf 5644 4", "dsd 0 0 0"),
        ("44100 44100 16 2 1 dsf 0 4", "dsd 0 0 0"),
        ("44100 44100 16 1 0 flac 500 4", "channels 0 0 0"),
        ("48000 48000 24 6 0 flac 5000 4", "channels 0 0 0"),
        ("48000 44100 16 2 0 flac 900 4", "resampled 0 0 0"),
    ]

    def test_rules(self):
        with tempfile.TemporaryDirectory() as t:
            exe = Path(t) / "gate"
            subprocess.run([*shlex.split(CC), "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror",
                            f"-I{PKG}", f"-I{PKG / 'dsee'}",
                            "-o", str(exe), str(PKG / "tests" / "dsee-gate-run.c"), str(PKG / "dsee" / "dsee_gate.c")],
                           check=True)
            r = subprocess.run([str(exe)], input="\n".join(c for c, _ in self.CASES) + "\n", capture_output=True,
                               text=True, check=True)
            got = r.stdout.splitlines()
            for (case, want), line in zip(self.CASES, got, strict=True):
                self.assertEqual(line, want, case)


class Manifest(unittest.TestCase):
    def test_dsee_manifest_is_fresh(self):
        """dsee.sha256 lists every file under dsee/ (the PKGBUILD checks the tree against it). Regenerate with
        (cd packages/capstan-effects-am2 && find dsee -type f | LC_ALL=C sort | xargs sha256sum > dsee.sha256)"""
        want = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(PKG)}\n"
                       for f in sorted((PKG / "dsee").rglob("*"), key=lambda p: str(p.relative_to(PKG)).encode())
                       if f.is_file())
        self.assertEqual((PKG / "dsee.sha256").read_text(), want)


def script(path: Path, lines) -> Path:
    path.write_text("".join(f"{line}\n" for line in lines))
    return path


TRACK = {
    "mp3": "track new=1 sr={r} bits=0 ch=2 suffix=mp3 br=128",
    "aac": "track new=1 sr={r} bits=0 ch=2 suffix=m4a br=256",
    "flac": "track new=1 sr={r} bits=16 ch=2 suffix=flac br=900",
    "mono": "track new=1 sr={r} bits=16 ch=1 suffix=flac br=500",
}


@unittest.skipUnless(TC, "needs aarch64 (natively, or CAPSTAN_AARCH64_CC and CAPSTAN_AARCH64_RUN)")
class Plugin(unittest.TestCase):
    """The loader, the plugin and the source-stage protocol, with the stand-in library (latency 64 x ratio
    frames for lossy, 32 x ratio for lossless; output = each input sample held for the period, times 0.5)."""

    RATE = 44100

    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        t = cls.t = Path(cls._t.name)
        cls.vendor = t / "vendor"
        cls.vendor.mkdir()
        subprocess.run([*TC[0], "-O2", "-shared", "-fPIC", "-o", str(cls.vendor / LIB),
                        str(PKG / "tests" / "fake-dsee-vendor.c")],
                       check=True)
        (cls.vendor / MODEL).write_bytes(bytes(range(256)) * 234 + bytes(96))
        (cls.vendor / CFG).write_bytes(struct.pack("<5i", 0, 0, 0, 1, 1))
        sums = {n: hashlib.sha256((cls.vendor / n).read_bytes()).hexdigest() for n in (LIB, MODEL, CFG)}
        cls.out = t / "build"
        build_plugin(cls.out, [f'-DDSEE_LIB_SHA256="{sums[LIB]}"', f'-DDSEE_MODEL_SHA256="{sums[MODEL]}"',
                               f'-DDSEE_CONFIG_SHA256="{sums[CFG]}"'])
        build_helpers(cls.out)
        cls.x = floats(make_input(cls.RATE, planar=False))
        cls.n = len(cls.x) // 2

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def run_src(self, lines, *kv, data=None, vendor=None, block=1000, rate=None):
        sc = script(self.t / "script.txt", lines)
        env = dict(os.environ, CAPSTAN_DSEE_DIR=str(vendor or self.vendor))
        r = subprocess.run([*TC[1], str(self.out / "source-run"), str(self.out / "dsee-am2.so"),
                            str(rate or self.RATE),
                            str(block), str(sc), *kv], input=data if data is not None else self.x.tobytes(),
                           capture_output=True, env=env, check=False)
        rates = [tuple(int(v) for v in ln.split()[1:])
                 for ln in r.stderr.decode().splitlines() if ln.startswith("rate ")]
        st = [json.loads(ln[7:]) for ln in r.stderr.decode().splitlines() if ln.startswith("status ")]
        return r, floats(r.stdout), rates, (st[0] if st else None)

    def expect_wet(self, start_in, n_in, ratio, latency):
        """The stand-in's output for input frames [start_in, start_in + n_in) after a fresh start."""
        out = array.array("f", [0.0]) * (2 * (n_in * ratio + latency))
        for i in range(n_in):
            for c in range(2):
                v = 0.5 * self.x[2 * (start_in + i) + c]
                for k in range(ratio):
                    out[2 * (latency + i * ratio + k) + c] = v
        return array.array("f", out)

    def test_unavailable_without_matching_files(self):
        r, _, _, _ = self.run_src([], "dsee=on", vendor=self.t / "nowhere")
        self.assertEqual(r.returncode, 4)
        bad = self.t / "bad"
        bad.mkdir(exist_ok=True)
        for n in (LIB, MODEL, CFG):
            (bad / n).write_bytes((self.vendor / n).read_bytes())
        m = bytearray((bad / MODEL).read_bytes())
        m[100] ^= 1
        (bad / MODEL).write_bytes(bytes(m))
        r, _, _, _ = self.run_src([], "dsee=on", vendor=bad)
        self.assertEqual(r.returncode, 4)

    def test_off_is_untouched(self):
        r, y, rates, st = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE)], "dsee=off")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(y.tobytes(), self.x.tobytes())
        self.assertEqual(rates, [])
        self.assertEqual((st["enabled"], st["active"]), (False, False))

    def test_skipped_tracks_are_untouched(self):
        for t in ("track new=1 sr=44100 bits=16 ch=1 suffix=flac br=500",
                  "track new=1 sr=44100 bits=16 ch=2 suffix=dsf dsd=1 br=0",
                  "track new=1 sr=48000 bits=16 ch=2 suffix=flac br=900"):
            r, y, rates, st = self.run_src(["0 " + t], "dsee=on")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(y.tobytes(), self.x.tobytes(), t)
            self.assertEqual(rates, [], t)
            self.assertFalse(st["active"], t)
        r, y, rates, st = self.run_src(["0 track new=1 sr=96000 bits=24 ch=2 suffix=flac br=3000"], "dsee=on",
                                       rate=96000)
        self.assertEqual((y.tobytes(), rates, st["reason"]), (self.x.tobytes(), [], "rate"))
        r, y, rates, st = self.run_src(["0 " + TRACK["flac"].format(r=44100)], "dsee=on", "dsee_out=1")
        self.assertEqual((y.tobytes(), rates, st["reason"]), (self.x.tobytes(), [], "lossless-1x"))

    def test_4x_lossy_and_lossless_same_latency(self):
        for kind in ("mp3", "flac"):
            r, y, rates, st = self.run_src(["0 " + TRACK[kind].format(r=self.RATE)], "dsee=on")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(rates, [(0, 176400)])
            self.assertEqual(st, {"enabled": True, "active": True, "pending": False, "reason": "ok",
                                  "out_rate": 176400, "latency_frames": 256})
            self.assertEqual(y.tobytes(), self.expect_wet(0, self.n, 4, 256).tobytes(), kind)

    def test_seek_reset_equals_fresh_start(self):
        F = 20000
        _, y, _, _ = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE), f"{F} reset"], "dsee=on")
        _, z, _, _ = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE)], "dsee=on",
                                  data=self.x[2 * F:].tobytes())
        head = (F // 64) * 64 * 4  # output written before the reset: whole library blocks
        self.assertEqual(y[2 * head:].tobytes(), z.tobytes())

    def test_model_change_between_tracks_is_seamless(self):
        F = 20000
        _, y, rates, st = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE),
                                        f"{F} " + TRACK["aac"].format(r=self.RATE)], "dsee=on")
        self.assertEqual(rates, [(0, 176400)])
        self.assertEqual(y.tobytes(), self.expect_wet(0, self.n, 4, 256).tobytes())

    def test_rate_change_drains_then_bit_perfect(self):
        F = 20000
        _, y, rates, _ = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE),
                                       f"{F} " + TRACK["mono"].format(r=self.RATE),
                                       f"{F + 10000} " + TRACK["flac"].format(r=self.RATE)], "dsee=on")
        wet = self.expect_wet(0, F, 4, 256)
        self.assertEqual(rates, [(0, 176400), (F * 4 + 256, 44100), (F * 4 + 256 + 10000, 176400)])
        self.assertEqual(y[:len(wet)].tobytes(), wet.tobytes())
        mid = y[len(wet):len(wet) + 2 * 10000]
        self.assertEqual(mid.tobytes(), self.x[2 * F:2 * (F + 10000)].tobytes())
        tail = y[len(wet) + 2 * 10000:]
        self.assertEqual(tail.tobytes(), self.expect_wet(F + 10000, self.n - F - 10000, 4, 256).tobytes())

    def test_toggle_applies_at_next_track(self):
        F, G = 15000, 30000
        _, y, rates, st = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE), f"{F} settings dsee=off",
                                        f"{G} " + TRACK["mp3"].format(r=self.RATE)], "dsee=on")
        self.assertEqual(rates, [(0, 176400), (G * 4 + 256, 44100)])
        self.assertEqual(y[2 * (G * 4 + 256):].tobytes(), self.x[2 * G:].tobytes())
        self.assertEqual((st["enabled"], st["active"]), (False, False))
        # and on again at the next track
        _, y, rates, st = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE), f"{F} settings dsee=on",
                                        f"{G} " + TRACK["mp3"].format(r=self.RATE)], "dsee=off")
        self.assertEqual(rates, [(G, 176400)])
        self.assertEqual(y[:2 * G].tobytes(), self.x[:2 * G].tobytes())
        self.assertTrue(st["active"])

    def test_1x_toggle_crossfades_at_once(self):
        F = 12800
        _, y, rates, st = self.run_src(["0 " + TRACK["mp3"].format(r=self.RATE), f"{F} settings dsee=off dsee_out=1"],
                                       "dsee=on", "dsee_out=1")
        L, X = 64, 44100 * 20 // 1000
        self.assertEqual(rates, [])
        self.assertEqual(len(y), 2 * (self.n + L))
        wet = self.expect_wet(0, self.n, 1, L)
        self.assertEqual(y[:2 * (F + L)].tobytes(), wet[:2 * (F + L)].tobytes())
        # after the hold (L) and the crossfade (X): the input itself, still delayed by L
        s = F + 2 * L + X
        self.assertEqual(y[2 * s:].tobytes(), self.x[2 * (s - L):].tobytes())
        self.assertEqual((st["enabled"], st["active"], st["reason"]), (False, False, "ok"))


@unittest.skipUnless(TC and VENDOR, "needs aarch64 and CAPSTAN_DSEE_TEST_VENDOR (the files from your own firmware)")
class RealLibrary(unittest.TestCase):
    """Bit-exact against the reference outputs, and the plugin's guarantees with the real library."""

    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.t = Path(cls._t.name)
        cls.out = cls.t / "build"
        build_plugin(cls.out)
        build_helpers(cls.out)
        cls.refs = {}
        for line in (PKG / "tests" / "dsee-refs.sha256").read_text().splitlines():
            if line and not line.startswith("#"):
                h, case = line.split(None, 1)
                cls.refs[tuple(int(v) for v in case.split())] = h

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def dsee_run(self, fi, fo, codec, br, data, chunk=1024, reset_at=None):
        i, o = self.t / "in.f32", self.t / "out.f32"
        i.write_bytes(data)
        args = [*TC[1], str(self.out / "dsee-run"), VENDOR, str(fi), str(fo), str(codec), str(br),
                str(i), str(o), str(chunk)]
        if reset_at is not None:
            args.append(str(reset_at))
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        delay = int(r.stdout.split()[0].split("=")[1])
        return o.read_bytes(), delay

    def run_src(self, lines, *kv, data, rate):
        sc = script(self.t / "script.txt", lines)
        env = dict(os.environ, CAPSTAN_DSEE_DIR=VENDOR)
        r = subprocess.run([*TC[1], str(self.out / "source-run"), str(self.out / "dsee-am2.so"), str(rate), "1000",
                            str(sc), *kv], input=data, capture_output=True, env=env, check=True)
        st = [json.loads(ln[7:]) for ln in r.stderr.decode().splitlines() if ln.startswith("status ")]
        return floats(r.stdout), st[0]

    def test_reference_outputs(self):
        self.assertEqual(sorted(self.refs), sorted(REF_CASES))
        for case in REF_CASES:
            data = make_input(case[0])
            for chunk in (1024, 64):
                out, _ = self.dsee_run(*case, data, chunk=chunk)
                self.assertEqual(hashlib.sha256(out).hexdigest(), self.refs[case], (case, chunk))

    def test_seek_reset_equals_fresh_start(self):
        data = make_input(44100)
        n = frames_for(44100)
        F = 20 * 1024
        # planar: restart at F == a fresh instance on the rest
        out, _ = self.dsee_run(44100, 176400, 2, 128, data, reset_at=F)
        rest = data[4 * F:4 * n] + data[4 * (n + F):]
        fresh, _ = self.dsee_run(44100, 176400, 2, 128, rest)
        a, b = floats(out), floats(fresh)
        m = (n // 1024) * 1024 * 4
        k = len(b) // 2
        self.assertEqual(a[F * 4:m].tobytes(), b[:k].tobytes())
        self.assertEqual(a[m + F * 4:].tobytes(), b[k:].tobytes())

    def plugin_vs_instance(self, rate, track, codec, br):
        il = make_input(rate, planar=False)
        y, st = self.run_src(["0 " + track.format(r=rate)], "dsee=on", data=il, rate=rate)
        self.assertTrue(st["active"])
        inst, delay = self.dsee_run(rate, rate * 4, codec, br, make_input(rate))
        p = floats(inst)
        k = len(p) // 2
        pad = st["latency_frames"] - delay
        il_inst = array.array("f", [0.0]) * (2 * k)
        il_inst[0::2], il_inst[1::2] = p[:k], p[k:]
        self.assertEqual(y[2 * pad:2 * (pad + k)].tobytes(), il_inst.tobytes())
        self.assertTrue(all(v == 0.0 for v in y[:2 * pad]))
        self.assertEqual(len(y) // 2, frames_for(rate) * 4 + st["latency_frames"])

    def test_plugin_is_the_instance_output(self):
        self.plugin_vs_instance(44100, TRACK["mp3"], 2, 128)
        self.plugin_vs_instance(48000, TRACK["flac"], 16, -1)

    def test_instances_are_independent(self):
        """Two instances run side by side during a model change; afterwards the output is exactly that of a
        fresh instance started at the change (no shared state inside the library)."""
        rate = 44100
        il = make_input(rate, planar=False)
        F = 320 * 64  # on a library block boundary, so the new instance starts exactly at the change
        y, st = self.run_src(["0 " + TRACK["mp3"].format(r=rate), f"{F} " + TRACK["aac"].format(r=rate)], "dsee=on",
                             data=il, rate=rate)
        z, _ = self.run_src(["0 " + TRACK["aac"].format(r=rate)], "dsee=on", data=il[8 * F:], rate=rate)
        L = st["latency_frames"]
        X = 176400 * 20 // 1000
        skip = L + X
        self.assertEqual(y[2 * (4 * F + skip):].tobytes(), z[2 * skip:].tobytes())



@unittest.skipUnless(TC, "needs aarch64 (natively, or CAPSTAN_AARCH64_CC and CAPSTAN_AARCH64_RUN)")
class StreamCaller(unittest.TestCase):
    """capstan-dsp started by capstan-stream: the stream's own track (CAPSTAN_DSP_TRACK*) and DSEE setting
    (CAPSTAN_DSP_SET) decide, never MPD's song or the local chain config's dsee key. The host, the plugin and the
    stand-in library, end to end (S32 in, S32 out on --stdout)."""

    RATE = 44100

    @classmethod
    def setUpClass(cls):
        Plugin.setUpClass.__func__(cls)
        cls.plugins = cls.t / "plugins"
        cls.plugins.mkdir()
        (cls.plugins / "dsee-am2.so").symlink_to(cls.out / "dsee-am2.so")
        cls.host = cls.out / "capstan-dsp"
        subprocess.run([*TC[0], "-O2", "-std=c11", "-D_DEFAULT_SOURCE", f"-I{DSP}", "-o", str(cls.host),
                        str(DSP / "capstan-dsp.c"), "-lasound", "-ldl", "-lm"], check=True)
        cls.s32 = array.array("i", [max(-2147483648, min(2147483647, round(v * 2147483648.0))) for v in cls.x])

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def run_host(self, audio, suffix, kbps, dsee_set, conf, rate=None):
        d = Path(tempfile.mkdtemp(dir=self.t))
        (d / "chain.conf").write_text(conf)
        env = dict(os.environ, CAPSTAN_DSEE_DIR=str(self.vendor), CAPSTAN_DSP_CONFIG=str(d / "chain.conf"),
                   CAPSTAN_DSP_STATUS=str(d / "status.json"), CAPSTAN_MPD_SOCKET=str(d / "no-mpd.sock"),
                   CAPSTAN_DSP_TRACK=audio, CAPSTAN_DSP_TRACK_SUFFIX=suffix, CAPSTAN_DSP_TRACK_KBPS=kbps,
                   CAPSTAN_DSP_SET=f"dsee={dsee_set}")
        env.pop("CAPSTAN_PIPE_CTL_FD", None)
        r = subprocess.run([*TC[1], str(self.host), "--rate", str(rate or self.RATE), "--format", "32", "--stdout",
                            "--plugin-dir", str(self.plugins)], input=self.s32.tobytes(), capture_output=True,
                           env=env, timeout=600)
        err = r.stderr.decode()
        self.assertEqual(r.returncode, 0, err)
        rates = [int(ln.rsplit(" ", 2)[1]) for ln in err.splitlines() if " stdout at " in ln]
        return r.stdout, rates, err

    def test_stream_dsee_on_over_a_local_dsee_off(self):
        out, rates, err = self.run_host("44100:f:2", "m4a", "320", "on", "dsee=off\ndsee_out=4\n")
        self.assertIn("source: dsee-am2", err)
        self.assertIn("track from the caller", err)
        self.assertEqual(rates[-1], 4 * self.RATE, err)
        self.assertGreater(len(out), 3 * len(self.s32.tobytes()))
        self.assertNotEqual(out[:len(self.s32.tobytes())], self.s32.tobytes())

    def test_stream_lossless_cd_rate_is_processed_at_4x(self):
        out, rates, err = self.run_host("44100:16:2", "flac", "0", "on", "")
        self.assertEqual(rates[-1], 4 * self.RATE, err)

    def test_stream_dsee_off_over_a_local_dsee_on_is_bit_perfect(self):
        out, rates, err = self.run_host("44100:16:2", "flac", "0", "off", "dsee=on\ndsee_out=4\n")
        self.assertEqual(rates, [self.RATE], err)
        self.assertEqual(out, self.s32.tobytes())

    def test_stream_hires_is_bit_perfect_with_dsee_on(self):
        out, rates, err = self.run_host("96000:24:2", "flac", "0", "on", "", rate=96000)
        self.assertEqual(rates, [96000], err)
        self.assertEqual(out, self.s32.tobytes())


if __name__ == "__main__":
    unittest.main()
