"""One version source (capstan_ui.__version__) and the package depends that follow from the imports."""
from __future__ import annotations

import importlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class VersionTests(unittest.TestCase):
    def test_every_package_reexports_the_toolkit_version(self):
        import capstan_ui

        self.assertEqual(capstan_ui.__version__, "0.7.0")
        for mod in ("capstan_shell", "capstan_settings", "capstan_player_ui.version"):
            self.assertEqual(importlib.import_module(mod).__version__, capstan_ui.__version__, mod)

    def test_no_dated_version_string_is_left(self):
        for pkg in ("capstan-ui", "capstan-widgets", "capstan-shell", "capstan-settings", "capstan-player"):
            for p in (ROOT / pkg).rglob("*.py"):
                if "__pycache__" in p.parts:
                    continue
                self.assertNotRegex(p.read_text(encoding="utf-8"), r'__version__ = "20\d{6}', str(p))


@unittest.skipUnless((ROOT / "capstan-ui" / "PKGBUILD").exists(), "PKGBUILDs only in the dev tree")
class DependsTests(unittest.TestCase):
    def depends(self, pkg: str) -> str:
        m = re.search(r"^depends=\((.*)\)", (ROOT / pkg / "PKGBUILD").read_text(encoding="utf-8"), re.M)
        return m.group(1)

    def test_packages_that_import_the_toolkit_need_0_5(self):
        self.assertIn("'capstan-ui>=0.7.0'", self.depends("capstan-player"))   # unchanged in 0.8.0
        # 0.8.0: the UI apps use capstan_ui.case and the home prefs without the sound tile
        self.assertIn("'capstan-ui>=0.8.0'", self.depends("capstan-shell"))
        # capstan-widgets uses capstan_ui.controls slider knob/detent + sheet scale-down (0.8.0-9)
        self.assertIn("'capstan-ui>=0.8.0-9'", self.depends("capstan-widgets"))
        # capstan-settings uses capstan_ui.controls.paint_slider_knob + sheet scale-down (0.8.0-9)
        self.assertIn("'capstan-ui>=0.8.0-9'", self.depends("capstan-settings"))

    def test_shell_and_settings_depend_on_widgets(self):
        for pkg in ("capstan-shell", "capstan-settings"):
            self.assertIn("capstan-widgets", self.depends(pkg).split(), pkg)


if __name__ == "__main__":
    unittest.main()
