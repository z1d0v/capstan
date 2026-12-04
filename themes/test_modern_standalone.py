#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Modern stands alone: with only modern installed (no tokyo-night, the engine's base fallback), `capstan-theme set`
works, every contract icon resolves inside modern, and the UI's theme loader sees modern alone with its own fonts,
palette and look. Reads the staged themes in $CAPSTAN_THEMES_DIR (tools/dev/stage-themes.sh); skipped without them.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "packages/capstan-theme/capstan-theme"
UI = ROOT / "ui/capstan-ui"
THEMES = Path(os.environ.get("CAPSTAN_THEMES_DIR") or ROOT / "build/themes")
SRC = ROOT / "packages/capstan-theme-modern/theme"

PROBE = r"""
import json, os, sys
from capstan_ui import theme as T
out = {}
def attr(o, n):
    v = getattr(o, n)
    return v() if callable(v) else v
for mode in ("dark",):
    os.environ["CAPSTAN_THEME_MODE"] = mode
    th = T.load_theme(T.theme_dir())
    out[mode] = {
        "id": th.id, "chain": [str(p) for p in th.chain],
        "family": attr(th, "font_family"), "settings_style": attr(th, "settings_style"),
        "accent": T.to_hex(th.color("accent")),
        "icons": {n: str(th.resolve(n) or "") for n in sys.argv[1:]},
        "wallpaper": str(attr(th, "wallpaper") or ""),
    }
print(json.dumps(out))
"""


class ModernStandaloneTests(unittest.TestCase):
    def setUp(self):
        self.manifest = tomllib.loads((SRC / "theme.toml").read_text())
        self.icon_names = sorted(p.stem for p in (SRC / "icons").glob("*.svg"))
        self.tmp = Path(tempfile.mkdtemp(prefix="capstan-modern-"))
        self.sys = self.tmp / "themes"
        self.sys.mkdir()
        staged = THEMES / "modern"
        shutil.copytree(staged if staged.is_dir() else SRC, self.sys / "modern")
        (self.sys / "DEFAULT").write_text("midnight-gold\n")
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), CAPSTAN_THEMES_DIR=str(self.sys),
                        PYTHONPATH=str(UI), XDG_CACHE_HOME=str(self.tmp / "cache"))
        for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "WAYLAND_DISPLAY", "SWAYSOCK",
                  "HYPRLAND_INSTANCE_SIGNATURE"):
            self.env.pop(k, None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *argv):
        return subprocess.run([sys.executable, str(CLI), *argv], env=self.env, capture_output=True, text=True,
                              timeout=60)

    def test_manifest_has_no_inherits_and_its_own_icons(self):
        self.assertNotIn("inherits", self.manifest["theme"])
        code = "\n".join(line.split("#")[0] for line in (SRC / "theme.toml").read_text().splitlines())
        self.assertNotIn("tokyo", code)
        self.assertEqual(len(self.icon_names), 50)
        for name in self.icon_names:
            self.assertTrue((SRC / "icons" / f"{name}.svg").is_file(), f"{name} svg")
            self.assertTrue((SRC / "icons" / f"{name}.png").is_file(), f"{name} png")
        self.assertFalse(list((SRC / "fonts").glob("IBMPlex*")))
        self.assertEqual((SRC / "icons.theme").read_text().strip(), "Adwaita")

    def test_pkgbuild_does_not_depend_on_tokyo_night(self):
        pkb = (ROOT / "packages/capstan-theme-modern/PKGBUILD").read_text()
        own = [line for line in pkb.splitlines() if not line.startswith(("#", "optdepends", "makedepends"))]
        self.assertNotIn("depends=(", "\n".join(own))
        self.assertNotIn("tokyo-night'", pkb)

    def test_set_and_assets_without_tokyo_night(self):
        r = self.cli("set", "modern")
        self.assertEqual(r.returncode, 0, r.stderr)
        root = (self.sys / "modern").resolve()
        cur = (self.home / ".config/capstan/theme/current").resolve()
        for name in self.icon_names:
            a = self.cli("asset", name)
            self.assertEqual(a.returncode, 0, f"{name}: {a.stderr}")
            p = Path(a.stdout.strip()).resolve()
            self.assertTrue(p.is_relative_to(root) or p.is_relative_to(cur), f"{name} -> {p}")

    def test_ui_loader_sees_modern_alone(self):
        self.assertEqual(self.cli("set", "modern").returncode, 0)
        names = list(self.icon_names)
        r = subprocess.run([sys.executable, "-c", PROBE, *names], env=self.env, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        for mode, want in (("dark", "#c39f64"),):
            d = out[mode]
            self.assertEqual(d["id"], "modern")
            self.assertFalse([c for c in d["chain"] if "tokyo" in c], d["chain"])
            self.assertEqual(d["family"], "Inter")
            self.assertEqual(d["settings_style"], "list")
            self.assertEqual(d["accent"].lower(), want)
            self.assertTrue(d["wallpaper"], mode)
            missing = [n for n, p in d["icons"].items() if not p]
            self.assertEqual(missing, [], mode)


if __name__ == "__main__":
    unittest.main()
