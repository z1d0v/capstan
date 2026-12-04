"""spectrum_bar per shipped theme (Capstan 0.8.0; values from player dev's spectrum review, 30 Nov 2026).

The key sits at the top level of colors.toml. Modern pins its own dark value so the UI loader's last
fallback (tokyo-night, then the bundled default) never supplies it; bright keeps its [modes.bright.colors] pin.
Run against the staged themes (tools/dev/stage-themes.sh, CAPSTAN_THEMES_DIR), as ci/test.sh does."""
from __future__ import annotations

import os
import tomllib
import unittest
from pathlib import Path

THEMES = Path(os.environ.get("CAPSTAN_THEMES_DIR", "/usr/share/capstan/themes"))
WANT = {"midnight-gold": "#b8ae98", "tokyo-night": "#9aa5ce", "modern": "#989898", "atlas-liner": "#7fb3ab",
        "sage-bureau": "#6a5c3c", "washi": "#3b3834"}


class SpectrumBar(unittest.TestCase):
    def setUp(self):
        if not (THEMES / "modern" / "colors.toml").is_file():
            self.skipTest(f"no staged themes in {THEMES}")

    def test_top_level_value(self):
        for tid, want in WANT.items():
            colors = tomllib.loads((THEMES / tid / "colors.toml").read_text())
            self.assertEqual(colors.get("spectrum_bar"), want, tid)

    def test_modern_standalone_has_no_inherits(self):
        manifest = tomllib.loads((THEMES / "modern" / "theme.toml").read_text())
        self.assertNotIn("inherits", manifest.get("theme", {}))
        self.assertNotIn("modes", manifest)


if __name__ == "__main__":
    unittest.main()
