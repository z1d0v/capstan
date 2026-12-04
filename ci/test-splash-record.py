#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for the splash timing recorder (SH-62, capstan-splash 2.6). A splash started on the root fs (no initramfs
splash, the 6.18 boot_a) has no late 1 / late 2, so before 2.6 `record` printed "no usable times" on every boot and
never wrote. 2.6 records such boots' takeover in a root-fs file and paces root-fs starts from it.
usage: test-splash-record.py SPLASH_BIN"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BIN = os.environ.get("SPLASH_BIN") or (sys.argv[1] if len(sys.argv) > 1 else "")

# /run/capstan-splash.times as the 2.5 daemon wrote it on the Walkman (16:11 boot, 6.18.37-capstan618-32b).
TIMES_25_ROOTFS = ("t0_from_start=0.727\nlate1=-1.000\nlate2=-1.000\ntakeover=5.552\nprogress=0.3949\n"
                   "why=compositor took over the CRTC\n")
TIMES_26_ROOTFS = TIMES_25_ROOTFS + "start=rootfs\n"
TIMES_INITRAMFS = ("t0_from_start=0.700\nlate1=4.100\nlate2=5.900\ntakeover=11.800\nprogress=0.9900\n"
                   "why=compositor took over the CRTC\nstart=initramfs\n")


def run(*a):
    return subprocess.run([str(x) for x in a], capture_output=True, text=True)


def data(p: Path) -> list[str]:
    return [ln for ln in p.read_text().splitlines() if ln and not ln.startswith("#")] if p.exists() else []


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="splash-record-"))
        self.v1 = self.d / "splash-timings"
        self.rootfs = self.d / "splash-timings-rootfs"
        self.times = self.d / "capstan-splash.times"

    def record(self, times: str | None, boot_id: str = "b1", journal: str | None = None):
        args = [BIN, "record", "--timings", self.v1, "--rootfs-timings", self.rootfs, "--boot-id", boot_id,
                "--from", self.times]
        if times is not None:
            self.times.write_text(times)
        elif self.times.exists():
            self.times.unlink()
        if journal is not None:
            j = self.d / "journal.txt"
            j.write_text(journal)
            args += ["--journal", j]
        return run(*args)

    def test_root_fs_boot_is_recorded(self):
        r = self.record(TIMES_26_ROOTFS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("recorded root-fs takeover 5.552", r.stdout)
        self.assertEqual(data(self.rootfs), ["5.552 b1"])
        self.assertFalse(self.v1.exists(), "the late1/late2 file is not touched by a root-fs boot")

    def test_same_boot_twice_is_skipped(self):
        self.record(TIMES_26_ROOTFS, "b1")
        r = self.record(TIMES_26_ROOTFS, "b1")
        self.assertIn("already recorded", r.stdout)
        self.assertEqual(data(self.rootfs), ["5.552 b1"])

    def test_rolling_last_five(self):
        for i, t in enumerate(("5.1", "5.2", "5.3", "5.4", "5.5", "5.6")):
            self.record(TIMES_26_ROOTFS.replace("takeover=5.552", f"takeover={t}"), f"b{i}")
        self.assertEqual(data(self.rootfs), ["5.200 b1", "5.300 b2", "5.400 b3", "5.500 b4", "5.600 b5"])
        self.assertTrue(self.rootfs.read_text().startswith("# capstan-splash-timings-rootfs v1"))

    def test_initramfs_boot_still_goes_to_the_v1_file(self):
        r = self.record(TIMES_INITRAMFS)
        self.assertIn("recorded 4.100 5.900 11.800", r.stdout)
        self.assertEqual(data(self.v1), ["4.100 5.900 11.800"])
        self.assertFalse(self.rootfs.exists())

    def test_unmarked_times_without_milestones_are_not_guessed(self):
        """A 2.5 daemon's .times has no start= line: nothing is written (the old 'no usable times')."""
        r = self.record(TIMES_25_ROOTFS)
        self.assertIn("no usable times", r.stderr)
        self.assertFalse(self.v1.exists())
        self.assertFalse(self.rootfs.exists())

    def test_journal_fallback_for_a_root_fs_boot(self):
        j = ("capstan-splash[301]: root-fs start (no initramfs splash): 5 root-fs boot(s) in /x, "
             "expected handover 5.4s\n"
             "capstan-splash[301]: exiting: compositor took over the CRTC "
             "(6.3 s after start, 5.6 s after frame 0, p=0.900)\n")
        r = self.record(None, "b9", journal=j)
        self.assertEqual(data(self.rootfs), ["5.600 b9"], r.stdout + r.stderr)

    def test_implausible_takeover_is_refused(self):
        self.record(TIMES_26_ROOTFS.replace("takeover=5.552", "takeover=-1.000"))
        self.record(TIMES_26_ROOTFS.replace("takeover=5.552", "takeover=200.0"), "b2")
        self.assertFalse(self.rootfs.exists())


class RootFsPacingTest(unittest.TestCase):
    def sim(self, timings: str, end: float) -> float:
        d = Path(tempfile.mkdtemp(prefix="splash-sim-"))
        (d / "r").write_text(timings)
        r = run(BIN, "simulate", "--rootfs-timings", d / "r", "--end", end, "--out", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        return float(r.stdout.split("p_end=")[1].split()[0])

    def test_about_ninety_percent_at_the_recorded_handover(self):
        # mean of the last five usable lines = 5.54 s; bad lines are ignored
        rows = "# h\n5.3 a\nnot-a-number\n5.2 b\n6.3 c\n999 z\n5.4 d\n5.5 e\n5.3 f\n"
        p = self.sim(rows, 5.54)
        self.assertAlmostEqual(p, 0.90, delta=0.02)

    def test_no_root_fs_timings_keeps_the_old_pacing(self):
        p = self.sim("# empty\n", 5.5)
        self.assertLess(p, 0.2)   # paced for the built-in 60 s, as before 2.6

    def test_version(self):
        self.assertEqual(run(BIN, "--version").stdout.strip(), "capstan-splash 2.6")


if __name__ == "__main__":
    if not BIN:
        sys.exit("usage: test-splash-record.py SPLASH_BIN")
    unittest.main(argv=sys.argv[:1], verbosity=1)
