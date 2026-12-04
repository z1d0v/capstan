"""Every non-Python asset inside a package's Python dirs must be installed by
its PKGBUILD (the packaged tab icons were once missing and the dock vanished)."""
import re
import unittest
from pathlib import Path
from unittest import mock

import cairo

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ["capstan-ui", "capstan-player", "capstan-shell", "capstan-settings", "capstan-widgets"]


class PackagedAssetsTests(unittest.TestCase):
    def test_pkgbuild_installs_every_asset_dir(self):
        for pkg in PACKAGES:
            pkgbuild = (ROOT / pkg / "PKGBUILD").read_text()
            for f in (ROOT / pkg).glob("capstan_*/**/*"):
                if not f.is_file() or f.suffix in {".py", ".pyc"} or "__pycache__" in f.parts:
                    continue
                rel_dir = f.parent.relative_to(ROOT / pkg).as_posix()
                with self.subTest(pkg=pkg, asset=f.name):
                    self.assertRegex(pkgbuild, re.escape(f"/{rel_dir}/"),
                                     f"{pkg}/PKGBUILD does not install {rel_dir}/")


class MissingIconTests(unittest.TestCase):
    def test_missing_icon_does_not_raise(self):
        from capstan_player_ui import tab_icons
        tab_icons._tree.cache_clear()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
        cr = cairo.Context(surf)
        with mock.patch.object(tab_icons, "ICON_DIR", ROOT / "does-not-exist"):
            tab_icons.paint(cr, "player", 32, 32, 24, (1, 1, 1))
        tab_icons._tree.cache_clear()


if __name__ == "__main__":
    unittest.main()
