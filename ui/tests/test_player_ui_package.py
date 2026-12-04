"""The player UI lives in capstan_player_ui; deprecated capstan_ui.<module> shims are removed."""
import importlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAYER = ROOT / "capstan-widgets" / "capstan_player_ui"
LEGACY_SHIMS = ROOT / "capstan-widgets" / "capstan_ui"


class PlayerUiPackageTests(unittest.TestCase):
    def test_deprecated_capstan_ui_shims_removed(self):
        self.assertFalse(LEGACY_SHIMS.exists(), "deprecated capstan-widgets/capstan_ui shims should be removed")

    def test_core_modules_import_from_capstan_player_ui(self):
        for name in ("layout", "model", "version", "covermatch", "render", "gestures"):
            mod = importlib.import_module(f"capstan_player_ui.{name}")
            self.assertEqual(mod.__name__, f"capstan_player_ui.{name}")

    def test_toolkit_version_matches_player(self):
        import capstan_ui
        self.assertEqual(capstan_ui.__version__, importlib.import_module("capstan_player_ui.version").__version__)

    def test_tab_icons_follow_the_package(self):
        from capstan_player_ui import tab_icons
        self.assertEqual(Path(tab_icons.ICON_DIR), PLAYER / "tab_icons")
        self.assertTrue(any(Path(tab_icons.ICON_DIR).glob("*.svg")))


if __name__ == "__main__":
    unittest.main()
