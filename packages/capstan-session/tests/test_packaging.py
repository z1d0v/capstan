#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-session's PKGBUILD: capstan-settings and capstan-player-ui are preloaded with the session through static
Wants links (checked by running package() into a scratch pkgdir, so the real links are what is tested)."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
PKGBUILD = (PKG / "PKGBUILD").read_text()
TARGET = (PKG / "capstan-session.target").read_text()
WANTS_DIR = "usr/lib/systemd/user/capstan-session.target.wants"
PRELOADED = ("capstan-settings.service", "capstan-player-ui.service")


class TestPreloadLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tempfile.TemporaryDirectory()
        cls.pkgdir = Path(cls._t.name) / "pkg"
        script = f'set -e; source "{PKG}/PKGBUILD"; cd "{PKG}"; pkgdir="{cls.pkgdir}"; package'
        subprocess.run(["bash", "-c", script], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def test_links_point_at_the_units_next_door(self):
        d = self.pkgdir / WANTS_DIR
        self.assertEqual(sorted(p.name for p in d.iterdir()), sorted(PRELOADED))
        for u in PRELOADED:
            with self.subTest(unit=u):
                self.assertTrue((d / u).is_symlink())
                self.assertEqual(os.readlink(d / u), f"../{u}")

    def test_soft_dependencies_only(self):
        out = subprocess.run(["bash", "-c", f'source "{PKG}/PKGBUILD"; printf "%s\\n" "${{depends[@]}}"; echo ---; '
                              'printf "%s\\n" "${optdepends[@]}"'], check=True, capture_output=True, text=True).stdout
        deps, opt = out.split("---\n")
        for pkg in ("capstan-settings", "capstan-widgets"):
            with self.subTest(pkg=pkg):
                self.assertNotIn(pkg, deps, "a Wants link must not turn into a hard dependency")
                self.assertIn(f"{pkg}:", opt)

    def test_target_does_not_require_them(self):
        for u in PRELOADED:
            self.assertNotIn(f"Requires={u}", TARGET)

if __name__ == "__main__":
    unittest.main()
