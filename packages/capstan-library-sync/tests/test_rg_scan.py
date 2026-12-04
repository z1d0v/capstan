#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for capstan-rg-measure (ITU-R BS.1770-4 / EBU R128 C11 meter) and capstan-rg-scan."""
from __future__ import annotations

import json
import os
import sys
import time
import math
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]
SRC = PKG / "capstan-rg-measure.c"


def write_sine_wav(path: Path, rate: int, duration_s: float, freq: float, amp: float,
                   channels: int = 2, sampwidth: int = 2) -> None:
    n = int(round(rate * duration_s))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(sampwidth)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            v = amp * math.sin(2.0 * math.pi * freq * i / rate)
            if sampwidth == 2:
                iv = max(-32768, min(32767, int(round(v * 32767.0))))
                sample = struct.pack("<h", iv)
            elif sampwidth == 3:
                iv = max(-8388608, min(8388607, int(round(v * 8388607.0))))
                sample = struct.pack("<i", iv)[:3]
            else:
                raise ValueError(sampwidth)
            frames.extend(sample * channels)
        w.writeframes(bytes(frames))


class RgMeasureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._build = tempfile.TemporaryDirectory()
        cls.bin = Path(cls._build.name) / "capstan-rg-measure"
        subprocess.run(
            ["gcc", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror",
             "-O2", "-o", str(cls.bin), str(SRC), "-lm"],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._build.cleanup()

    def test_bs1770_1khz_calibration_across_sample_rates(self):
        # EBU Tech 3341: stereo 1000 Hz sine at -20 dBFS peak (amp = 0.1) measures ~ -20.00 LUFS
        # (gain_db = -18.0 - (-20.00) = +2.00 dB) regardless of sample rate!
        with tempfile.TemporaryDirectory() as t:
            for rate, sw in ((44100, 2), (48000, 2), (96000, 3), (192000, 2)):
                p = Path(t) / f"cal_{rate}.wav"
                write_sine_wav(p, rate, 1.5, 1000.0, 0.1, channels=2, sampwidth=sw)
                r = subprocess.run([str(self.bin), "--blocks", str(p)], capture_output=True, text=True, check=True)
                data = json.loads(r.stdout)
                self.assertTrue(data["ok"])
                self.assertEqual(data["rate"], rate)
                self.assertAlmostEqual(data["lufs"], -20.0, delta=0.1, msg=f"rate={rate}: {data}")
                self.assertAlmostEqual(data["gain_db"], 2.0, delta=0.1, msg=f"rate={rate}: {data}")
                self.assertAlmostEqual(data["peak"], 0.1, delta=0.001)
                self.assertGreaterEqual(len(data["blocks"]), 10)

    def test_silence_returns_null_lufs(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "silent.wav"
            write_sine_wav(p, 48000, 1.0, 1000.0, 0.0, channels=2, sampwidth=2)
            r = subprocess.run([str(self.bin), str(p)], capture_output=True, text=True, check=True)
            data = json.loads(r.stdout)
            self.assertTrue(data["ok"])
            self.assertIsNone(data["lufs"])
            self.assertIsNone(data["gain_db"])
            self.assertEqual(data["peak"], 0.0)

    def test_end_to_end_scan_charging_guard_and_mpd_cpp_parser(self):
        import hashlib

        scan_bin = PKG / "capstan-rg-scan"
        mpd_hdr = REPO / "packages" / "capstan-mpd" / "capstan-replaygain.hxx"
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            root = tmp / "Library"
            album = root / "Artist" / "Album"
            album.mkdir(parents=True)
            t1 = album / "01 Quiet.wav"
            t2 = album / "02 Loud.wav"
            # Track 1: -20 dBFS (amp=0.1 -> ~+2.0 dB gain), Track 2: -14 dBFS (amp=0.2 -> ~-4.0 dB gain)
            # Equal length album combined mean-square = (0.01 + 0.04) / 2 = 0.025 -> ~-16.02 LUFS
            # -> ~-1.98 dB album gain
            write_sine_wav(t1, 48000, 1.2, 1000.0, 0.1, channels=2, sampwidth=2)
            write_sine_wav(t2, 48000, 1.2, 1000.0, 0.2, channels=2, sampwidth=2)
            h1 = hashlib.sha256(t1.read_bytes()).hexdigest()
            h2 = hashlib.sha256(t2.read_bytes()).hexdigest()

            # Fake sysfs: discharging (on battery) -> --check must exit 75 and write nothing
            sysroot = tmp / "sysroot"
            bat = sysroot / "sys" / "class" / "power_supply" / "battery"
            bat.mkdir(parents=True)
            (bat / "type").write_text("Battery\n")
            (bat / "status").write_text("Discharging\n")

            r_bat = subprocess.run(
                ["python3", str(scan_bin), "--root", str(root), "--measure-bin", str(self.bin),
                 "--check", "--sysroot", str(sysroot), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(r_bat.returncode, 75)
            self.assertFalse((album / ".capstan-replaygain").exists())

            # Now charging -> scans album, writes .capstan-replaygain and replaygain.json
            (bat / "status").write_text("Charging\n")
            cat = tmp / "replaygain.json"
            r_chg = subprocess.run(
                ["python3", str(scan_bin), "--root", str(root), "--measure-bin", str(self.bin),
                 "--check", "--sysroot", str(sysroot), "--catalog", str(cat), "--json"],
                capture_output=True, text=True, check=True,
            )
            summary = json.loads(r_chg.stdout)
            self.assertEqual(summary["albums_scanned"], 1)
            self.assertEqual(summary["tracks_scanned"], 2)

            # Audio files untouched
            self.assertEqual(hashlib.sha256(t1.read_bytes()).hexdigest(), h1)
            self.assertEqual(hashlib.sha256(t2.read_bytes()).hexdigest(), h2)

            # Second pass skips fresh album
            r_skip = subprocess.run(
                ["python3", str(scan_bin), "--root", str(root), "--measure-bin", str(self.bin),
                 "--check", "--sysroot", str(sysroot), "--json"],
                capture_output=True, text=True, check=True,
            )
            s2 = json.loads(r_skip.stdout)
            self.assertEqual(s2["albums_scanned"], 0)
            self.assertEqual(s2["albums_skipped"], 1)

            # Verify replaygain.json catalog
            cdoc = json.loads(cat.read_text())
            self.assertEqual(cdoc["version"], 1)
            self.assertEqual(cdoc["library_tracks"], 2)
            self.assertEqual(len(cdoc["tracks"]), 2)

            # Cross-verify sidecar against capstan-mpd's real C++20 parser!
            sc = album / ".capstan-replaygain"
            harness = tmp / "check_mpd_rg.cxx"
            harness.write_text(
                f'#include "{mpd_hdr}"\n'
                '#include <cmath>\n#include <cstdio>\n#include <fstream>\n'
                'int main(int, char **argv) {\n'
                '  std::ifstream f(argv[1]);\n'
                '  capstan_rg::Gains g1, g2;\n'
                '  if (capstan_rg::Find(f, "01 Quiet.wav", g1) != capstan_rg::Result::FOUND) return 1;\n'
                '  f.clear(); f.seekg(0);\n'
                '  if (capstan_rg::Find(f, "02 Loud.wav", g2) != capstan_rg::Result::FOUND) return 2;\n'
                '  if (std::fabs(g1.track_gain - 2.0f) > 0.15f) return 3;\n'
                '  if (std::fabs(g2.track_gain - (-4.0f)) > 0.15f) return 4;\n'
                '  if (std::fabs(g1.album_gain - (-2.0f)) > 0.25f) return 5;\n'
                '  if (std::fabs(g1.album_gain - g2.album_gain) > 0.001f) return 6;\n'
                '  if (std::fabs(g1.album_peak - 0.2f) > 0.005f) return 7;\n'
                '  std::puts("mpd sidecar parse ok");\n'
                '  return 0;\n'
                '}\n'
            )
            checker = tmp / "check_mpd_rg"
            subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror", "-O1",
                            "-o", str(checker), str(harness)], check=True)
            r_mpd = subprocess.run([str(checker), str(sc)], capture_output=True, text=True, check=True)
            self.assertIn("mpd sidecar parse ok", r_mpd.stdout)



    def test_is_charging_treats_full_and_plugged_as_charging(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("capstan_rg_scan", str(PKG / "capstan-rg-scan"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        rg = importlib.util.module_from_spec(spec)
        loader.exec_module(rg)
        with tempfile.TemporaryDirectory() as t:
            sysroot = Path(t)
            bat = sysroot / "sys" / "class" / "power_supply" / "battery"
            bat.mkdir(parents=True)
            (bat / "type").write_text("Battery\n")
            (bat / "status").write_text("Discharging\n")
            self.assertFalse(rg.is_charging(str(sysroot)))
            (bat / "status").write_text("Full\n")
            self.assertTrue(rg.is_charging(str(sysroot)))
            (bat / "status").write_text("Discharging\n")
            chg = sysroot / "sys" / "class" / "power_supply" / "bq25898-charger"
            chg.mkdir()
            (chg / "type").write_text("USB\n")
            (chg / "online").write_text("1\n")
            self.assertTrue(rg.is_charging(str(sysroot)))

    def test_conf_rg_no_exits_75_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            root = tmp / "Library" / "Album"
            root.mkdir(parents=True)
            write_sine_wav(root / "a.wav", 48000, 0.5, 1000.0, 0.1)
            conf = tmp / "library-sync.conf"
            conf.write_text("enabled = yes\nrg = no\n")
            r = subprocess.run(
                ["python3", str(PKG / "capstan-rg-scan"), "--root", str(tmp / "Library"),
                 "--measure-bin", str(self.bin), "--conf", str(conf), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 75)
            self.assertFalse((root / ".capstan-replaygain").exists())
            self.assertIn("disabled", r.stdout)

    def test_unplug_during_measure_stops_without_sidecar(self):
        """A long measure is killed when the charger goes away mid-track; no sidecar is written."""
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            root = tmp / "Library" / "Album"
            root.mkdir(parents=True)
            write_sine_wav(root / "a.wav", 48000, 0.4, 1000.0, 0.1)
            sysroot = tmp / "sysroot"
            bat = sysroot / "sys" / "class" / "power_supply" / "battery"
            bat.mkdir(parents=True)
            (bat / "type").write_text("Battery\n")
            (bat / "status").write_text("Charging\n")
            slow = tmp / "slow-measure"
            slow.write_text(
                "#!" + sys.executable + "\n"
                "import json, sys, time\n"
                "time.sleep(4)\n"
                "print(json.dumps({\"ok\": True, \"lufs\": -20, \"gain_db\": 2.0, \"peak\": 0.1,"
                " \"blocks\": [0.01] * 12}))\n"
            )
            slow.chmod(0o755)
            proc = subprocess.Popen(
                ["python3", str(PKG / "capstan-rg-scan"), "--root", str(tmp / "Library"),
                 "--measure-bin", str(slow), "--check", "--sysroot", str(sysroot), "--json"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            time.sleep(0.8)
            (bat / "status").write_text("Discharging\n")
            try:
                out, err = proc.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                self.fail("scan did not stop after unplug")
            self.assertFalse((root / ".capstan-replaygain").exists(), err)
            # A stop on unplug exits 75 (EX_TEMPFAIL), like the up-front on-battery check.
            self.assertEqual(proc.returncode, 75, err)
            self.assertEqual(json.loads(out)["stopped"], "unplugged")
            self.assertFalse((root / ".capstan-replaygain").exists())

    def test_invalid_meter_json_does_not_crash_or_write(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            root = tmp / "Library" / "Album"
            root.mkdir(parents=True)
            write_sine_wav(root / "a.wav", 48000, 0.4, 1000.0, 0.1)
            bad = tmp / "bad-measure"
            bad.write_text("#!" + sys.executable + "\nprint(\"not-json\")\n")
            bad.chmod(0o755)
            r = subprocess.run(
                ["python3", str(PKG / "capstan-rg-scan"), "--root", str(tmp / "Library"),
                 "--measure-bin", str(bad), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0)
            summary = json.loads(r.stdout)
            self.assertEqual(summary["albums_scanned"], 0)
            self.assertFalse((root / ".capstan-replaygain").exists())

    def test_unwritable_album_dir_does_not_crash(self):
        # Root can still write after chmod 555, so drive write_sidecar to raise OSError instead.
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("capstan_rg_scan_uw", str(PKG / "capstan-rg-scan"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        rg = importlib.util.module_from_spec(spec)
        loader.exec_module(rg)
        def boom(*_a, **_k):
            raise OSError("read-only filesystem")
        rg.write_sidecar = boom
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            root = tmp / "Library" / "Album"
            root.mkdir(parents=True)
            write_sine_wav(root / "a.wav", 48000, 0.6, 1000.0, 0.1)
            res = rg.scan_roots(
                [tmp / "Library"],
                measure_bin=str(self.bin),
                max_minutes=2,
                defer_lowpower=False,
            )
            self.assertEqual(res["exit"], 0)
            self.assertEqual(res["albums_scanned"], 0)
            self.assertFalse((root / ".capstan-replaygain").exists())



    def test_import_queue_scans_and_drops_album_on_success(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("capstan_rg_scan_q", str(PKG / "capstan-rg-scan"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        rg = importlib.util.module_from_spec(spec)
        loader.exec_module(rg)
        with tempfile.TemporaryDirectory() as tdir:
            tmp = Path(tdir)
            album = tmp / "Library" / "Imported"
            album.mkdir(parents=True)
            write_sine_wav(album / "a.wav", 48000, 0.6, 1000.0, 0.1)
            qpath = tmp / "rg-queue.json"
            rg.save_rg_queue(qpath, [str(album), str(tmp / "gone")])
            res = rg.scan_roots(
                [tmp / "unused-root"],
                measure_bin=str(self.bin),
                max_minutes=2,
                defer_lowpower=False,
                queue_path=qpath,
            )
            self.assertEqual(res["exit"], 0)
            self.assertEqual(res["albums_scanned"], 1)
            self.assertTrue((album / ".capstan-replaygain").exists())
            self.assertEqual(rg.load_rg_queue(qpath), [])

    def test_import_queue_keeps_album_when_meter_fails(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("capstan_rg_scan_qf", str(PKG / "capstan-rg-scan"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        rg = importlib.util.module_from_spec(spec)
        loader.exec_module(rg)
        with tempfile.TemporaryDirectory() as tdir:
            tmp = Path(tdir)
            album = tmp / "Library" / "Imported"
            album.mkdir(parents=True)
            write_sine_wav(album / "a.wav", 48000, 0.4, 1000.0, 0.1)
            qpath = tmp / "rg-queue.json"
            rg.save_rg_queue(qpath, [str(album)])
            bad = tmp / "bad-measure"
            bad.write_text("#!" + sys.executable + "\nprint(\"not-json\")\n")
            bad.chmod(0o755)
            res = rg.scan_roots(
                [],
                measure_bin=str(bad),
                max_minutes=2,
                defer_lowpower=False,
                queue_path=qpath,
            )
            self.assertEqual(res["albums_scanned"], 0)
            self.assertEqual(rg.load_rg_queue(qpath), [str(album)])
            self.assertFalse((album / ".capstan-replaygain").exists())




def load_rg():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("capstan_rg_scan_t", str(PKG / "capstan-rg-scan"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    rg = importlib.util.module_from_spec(spec)
    loader.exec_module(rg)
    return rg


class RgScanReviewFixTests(unittest.TestCase):
    """capstan-library-sync 0.6.0-6.2: SIGTERM, album mtime, page cache, compact album blocks."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.rg = load_rg()

    def tearDown(self):
        self._t.cleanup()

    def _album(self, n=1, seconds=0.4):
        album = self.tmp / "Library" / "Artist" / "Album"
        album.mkdir(parents=True)
        for i in range(n):
            write_sine_wav(album / f"0{i + 1}.wav", 48000, seconds, 1000.0, 0.1)
        return album

    def _measure(self, body: str) -> Path:
        m = self.tmp / "measure"
        m.write_text("#!" + sys.executable + "\n" + body)
        m.chmod(0o755)
        return m

    def test_sigterm_mid_track_exits_75_without_sidecar_or_temp_files(self):
        album = self._album()
        slow = self._measure(
            "import json, time\n"
            "time.sleep(6)\n"
            "print(json.dumps({'ok': True, 'lufs': -20, 'gain_db': 2.0, 'peak': 0.1, 'blocks': [0.01] * 12}))\n")
        proc = subprocess.Popen(
            ["python3", str(PKG / "capstan-rg-scan"), "--root", str(self.tmp / "Library"),
             "--measure-bin", str(slow), "--json", "--conf", "/dev/null"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1.0)
        t0 = time.monotonic()
        proc.terminate()
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            self.fail("scan ignored SIGTERM")
        self.assertLess(time.monotonic() - t0, 3.0)        # the meter is killed, not waited for
        self.assertEqual(proc.returncode, 75, err)         # SuccessExitStatus, not a failed unit
        self.assertEqual(json.loads(out)["stopped"], "stopped")
        self.assertIn("stopped (SIGTERM", err)
        self.assertEqual(sorted(p.name for p in album.iterdir()), ["01.wav"])  # no sidecar, no .tmp

    def test_sigterm_keeps_finished_albums_in_the_catalog(self):
        root = self.tmp / "Library"
        first = root / "A" / "One"
        second = root / "B" / "Two"
        for d in (first, second):
            d.mkdir(parents=True)
            write_sine_wav(d / "01.wav", 48000, 0.3, 1000.0, 0.1)
        # Fast for the first album, slow for the second.
        m = self._measure(
            "import json, sys, time\n"
            "time.sleep(6 if '/B/' in sys.argv[-1] else 0)\n"
            "print(json.dumps({'ok': True, 'lufs': -20, 'gain_db': 2.0, 'peak': 0.1, 'blocks': [0.01] * 12}))\n")
        cat = self.tmp / "replaygain.json"
        proc = subprocess.Popen(
            ["python3", str(PKG / "capstan-rg-scan"), "--root", str(root), "--measure-bin", str(m),
             "--catalog", str(cat), "--json", "--conf", "/dev/null"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        deadline = time.monotonic() + 5
        while not (first / ".capstan-replaygain").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        proc.terminate()
        out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 75, err)
        self.assertTrue((first / ".capstan-replaygain").exists())
        self.assertFalse((second / ".capstan-replaygain").exists())
        paths = [t["path"] for t in json.loads(cat.read_text())["tracks"]]
        self.assertEqual(paths, ["A/One/01.wav"])

    def test_sidecar_write_keeps_the_album_folder_mtime(self):
        album = self._album()
        old = 1_600_000_000_000_000_000
        os.utime(album, ns=(old, old))
        self.rg.write_sidecar(album, [{"filename": "01.wav", "track_gain": 1.0, "track_peak": 0.5,
                                       "album_gain": 1.0, "album_peak": 0.5}])
        self.assertTrue((album / ".capstan-replaygain").exists())
        self.assertEqual(album.stat().st_mtime_ns, old)
        self.assertEqual(sorted(p.name for p in album.iterdir()), [".capstan-replaygain", "01.wav"])

    def test_sidecar_write_does_not_hide_a_file_that_arrived_meanwhile(self):
        album = self._album()
        old = 1_600_000_000_000_000_000
        os.utime(album, ns=(old, old))
        real = self.rg._visible_names
        calls = []

        def names(d):
            calls.append(1)
            if len(calls) == 2:  # after the rename: a copy landed in the same instant
                (album / "02.wav").write_bytes(b"RIFF")
            return real(d)

        self.rg._visible_names = names
        self.rg.write_sidecar(album, [{"filename": "01.wav", "track_gain": 1.0}])
        self.assertNotEqual(album.stat().st_mtime_ns, old)

    def test_page_cache_is_dropped_while_and_after_measuring(self):
        album = self._album()
        m = self._measure(
            "import json, time\n"
            "time.sleep(1.2)\n"
            "print(json.dumps({'ok': True, 'lufs': -20, 'gain_db': 2.0, 'peak': 0.1, 'blocks': [0.01] * 12}))\n")
        calls = []
        real = os.posix_fadvise

        def fadvise(fd, off, ln, advice):
            calls.append((os.readlink(f"/proc/self/fd/{fd}"), advice))
            return real(fd, off, ln, advice)

        os.posix_fadvise = fadvise
        try:
            self.rg.WATCH_S = 0.2
            res = self.rg.measure_track(album / "01.wav", str(m))
        finally:
            os.posix_fadvise = real
        self.assertEqual(res["gain_db"], 2.0)
        self.assertGreaterEqual(len(calls), 3)  # periodic + the final drop
        self.assertTrue(all(p.endswith("01.wav") and a == os.POSIX_FADV_DONTNEED for p, a in calls))

    def test_ffmpeg_decodes_with_one_thread(self):
        real = self.rg.shutil.which
        self.rg.shutil.which = lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None
        try:
            argv = self.rg.decoder_argv(Path("/m/a.m4a"))
        finally:
            self.rg.shutil.which = real
        self.assertEqual(argv[argv.index("-threads") + 1], "1")

    def test_streaming_gate_matches_the_list_version(self):
        import random

        def reference(blocks):
            above_abs = [z for z in blocks if z > 0.0 and (-0.691 + 10.0 * math.log10(z)) > -70.0]
            if not above_abs:
                return None
            rel = -0.691 + 10.0 * math.log10(sum(above_abs) / len(above_abs)) - 10.0
            above_rel = [z for z in above_abs if (-0.691 + 10.0 * math.log10(z)) > rel]
            if not above_rel:
                return None
            return -0.691 + 10.0 * math.log10(sum(above_rel) / len(above_rel))

        import array
        rnd = random.Random(7)
        for _ in range(20):
            blocks = [0.0] * rnd.randint(0, 5) + [10 ** rnd.uniform(-9, 0) for _ in range(rnd.randint(1, 3000))]
            rnd.shuffle(blocks)
            self.assertEqual(self.rg.compute_gated_lufs(array.array("d", blocks)), reference(blocks))
        self.assertIsNone(self.rg.compute_gated_lufs(array.array("d")))
        self.assertIsNone(self.rg.compute_gated_lufs([0.0, 1e-12]))

    def test_unit_counts_a_stop_as_success(self):
        unit = (PKG / "capstan-library-rg.service").read_text()
        line = next(ln for ln in unit.splitlines() if ln.startswith("SuccessExitStatus="))
        self.assertEqual(line.split("=", 1)[1].split(), ["75", "SIGTERM"])
        self.assertIn("MemoryHigh=96M", unit)


if __name__ == "__main__":
    unittest.main()
