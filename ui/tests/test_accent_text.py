"""accent_text drives small gold text (style.GOLD_TEXT); themes without it
fall back to the accent so they render as before."""
from __future__ import annotations

import unittest

from testsupport.themes import PAD_TOML, load_toml
from testsupport.paths import dev_themes_dir  # noqa: E402

WITH = PAD_TOML + '\n[colors]\n'


class AccentTextTests(unittest.TestCase):
    def test_falls_back_to_accent(self):
        from capstan_ui import style

        with load_toml(PAD_TOML + "\n") as th:
            self.assertEqual(tuple(style.GOLD_TEXT), tuple(style.GOLD))
            self.assertEqual(th.color("accent_text"), th.color("accent"))

    def test_role_is_used_when_set(self):
        import os
        import tempfile
        from pathlib import Path

        from capstan_ui import style, theme

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "t"
            root.mkdir()
            (root / "theme.toml").write_text('[theme]\nid = "at"\nname = "at"\n')
            (root / "colors.toml").write_text(
                'background = "#f6f4ef"\nforeground = "#111113"\naccent = "#c9a227"\naccent_text = "#85690f"\n')
            old = os.environ.get("CAPSTAN_THEME_DIR")
            os.environ["CAPSTAN_THEME_DIR"] = str(root)
            try:
                style.retheme(theme.reload(root))
                self.assertEqual(theme.to_hex(style.GOLD), "#c9a227")
                self.assertEqual(theme.to_hex(style.GOLD_TEXT), "#85690f")
                # a light accent gets dark ink for glyphs; a readable default is kept
                self.assertEqual(style.on_accent(style.FULL_BG), style.FG)
                self.assertEqual(style.on_accent(style.FG), style.FG)
            finally:
                if old is None:
                    os.environ.pop("CAPSTAN_THEME_DIR", None)
                else:
                    os.environ["CAPSTAN_THEME_DIR"] = old
                style.retheme(theme.reload())

    def test_modern_dark_text_gold_equals_accent(self):
        import os

        modern = dev_themes_dir() / "modern"
        if not modern.is_dir():
            self.skipTest("modern theme not in the dev tree")
        from capstan_ui import style, theme

        old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_DIR"] = str(modern)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        try:
            os.environ["CAPSTAN_THEME_MODE"] = "dark"
            style.retheme(theme.reload(modern))
            self.assertEqual(tuple(style.GOLD_TEXT), tuple(style.GOLD))
            os.environ["CAPSTAN_THEME_MODE"] = "bright"
            style.retheme(theme.reload(modern))
            self.assertEqual(theme.to_hex(style.GOLD_TEXT), "#85690f")
            self.assertEqual(theme.to_hex(style.GOLD), "#c9a227")
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            style.retheme(theme.reload())

    def test_text_draws_use_gold_text(self):
        """No small text is painted in the fill gold any more."""
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "capstan-widgets" / "capstan_player_ui"
        bad = []
        for f in ("render.py", "render_library.py", "render_eq.py", "render_sound.py", "render_search.py",
                  "render_help.py", "render_phase.py", "render_vinyl.py", "listpage.py"):
            for n, line in enumerate((root / f).read_text().splitlines(), 1):
                if re.search(r"_text\(.*\bGOLD\b(?!_)", line):
                    bad.append(f"{f}:{n}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
