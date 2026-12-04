#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""updsums.py with package paths relative to the current directory (SH-60 cleanup): bash sources the PKGBUILD from
the package directory, so a relative path used to be looked up twice, fail, read as "no sources" and pass --check."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "updsums.py"
STALE = "0" * 64

PKGBUILD = """pkgname=fake
pkgver=1
pkgrel=1
source=('a.txt' 'b.conf')
sha256sums=('{a}'
            '{b}')
"""


def run(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd, capture_output=True, text=True)


class UpdsumsRelativePathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pkg = self.root / "pkgs" / "fake"
        self.pkg.mkdir(parents=True)
        (self.pkg / "a.txt").write_text("alpha\n")
        (self.pkg / "b.conf").write_text("beta\n")
        self.good = [hashlib.sha256(b"alpha\n").hexdigest(), hashlib.sha256(b"beta\n").hexdigest()]
        (self.pkg / "PKGBUILD").write_text(PKGBUILD.format(a=self.good[0], b=STALE))

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_relative_dir_sees_stale_sum(self):
        r = run(self.root, "--check", "pkgs/fake")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("sha256sums out of date", r.stdout)

    def test_check_relative_pkgbuild_and_dotdot(self):
        self.assertEqual(run(self.root, "--check", "pkgs/fake/PKGBUILD").returncode, 1)
        self.assertEqual(run(self.pkg, "--check", ".").returncode, 1)
        self.assertEqual(run(self.pkg, "--check", "../fake").returncode, 1)

    def test_update_relative_dir(self):
        r = run(self.root, "pkgs/fake")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("updated 2 sums", r.stdout)
        text = (self.pkg / "PKGBUILD").read_text()
        self.assertIn(self.good[1], text)
        self.assertNotIn(STALE, text)
        self.assertEqual(run(self.root, "--check", "pkgs/fake").returncode, 0)

    def test_unreadable_pkgbuild_is_an_error_not_up_to_date(self):
        (self.pkg / "PKGBUILD").chmod(0)
        try:
            if os.access(self.pkg / "PKGBUILD", os.R_OK):
                self.skipTest("running as root: chmod 0 still readable")
            self.assertNotEqual(run(self.root, "--check", "pkgs/fake").returncode, 0)
        finally:
            (self.pkg / "PKGBUILD").chmod(0o644)

    def test_missing_dir(self):
        r = run(self.root, "--check", "pkgs/none")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no PKGBUILD", r.stderr)

    def test_absolute_still_works(self):
        self.assertEqual(run(Path("/"), "--check", str(self.pkg)).returncode, 1)


if __name__ == "__main__":
    unittest.main()
