"""Modern mini bar: equal gaps left / right / above the dock / below the page
content (mini_margin), and a cover inset equal on left, top and bottom with
a concentric corner radius."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from testsupport.paths import dev_themes_dir  # noqa: E402

MODERN = dev_themes_dir() / "modern"


@unittest.skipUnless(MODERN.is_dir(), "modern theme not in the dev tree")
class ModernMiniTests(unittest.TestCase):
    def setUp(self):
        from capstan_ui import style, theme

        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE")}
        os.environ["CAPSTAN_THEME_DIR"] = str(MODERN)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        os.environ["CAPSTAN_THEME_MODE"] = "dark"
        style.retheme(theme.reload(MODERN))
        from capstan_player_ui import layout as L
        L._apply_dock_geometry()

    def tearDown(self):
        from capstan_ui import style, theme
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        style.retheme(theme.reload())
        from capstan_player_ui import layout as L
        L._apply_dock_geometry()

    def test_gaps_left_right_bottom_equal_mini_margin(self):
        from capstan_player_ui import layout as L

        m = L.MINI_MARGIN
        self.assertEqual(m, 8)
        x, y, w, h = L.MINI
        self.assertEqual(x, m)
        self.assertEqual(L.W - (x + w), m)
        self.assertEqual(L.DOCK[1] - (y + h), m)

    def test_reserved_top_gap_is_mini_margin(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.eq import eq_layout
        from capstan_player_ui.soundpage import sound_page_layout

        m = L.MINI_MARGIN
        self.assertEqual(L.MINI_GAP, m)
        self.assertEqual(L.MINI[1] - RL.content_bottom(True), m)
        self.assertEqual(L.mini_gap(24), m)
        self.assertEqual(sound_page_layout({})["content_limit"], L.MINI[1] - m)   # the scroll clip edge
        lay = eq_layout()
        self.assertLessEqual(lay["action"][1] + lay["action"][3], L.MINI[1] - m + 0.5)

    def test_cover_inset_equal_and_concentric(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui import render_library as RL

        ins = RL.mini_inset()
        self.assertEqual(ins, 14.0)
        art = L.MINI[3] - 2 * ins          # left = top = bottom = ins by construction
        self.assertGreater(art, 0)
        self.assertAlmostEqual(RL.mini_radius(), RL.mini_cover_radius() + ins)

    def test_rendered_cover_and_pause_insets(self):
        from capstan_player_ui import render_library as RL

        src = Path(RL.__file__).read_text()
        # pause icon centre is inset + half its 28 px box from the right edge
        self.assertIn("icon_x = x + w - inset - 14.0", src)


class OtherThemesKeepGapTests(unittest.TestCase):
    def test_every_theme_uses_template_mini_margin(self):
        from testsupport.themes import PAD_TOML, load_toml
        from capstan_ui import template
        from capstan_player_ui import layout as L

        with load_toml(PAD_TOML):
            L._apply_dock_geometry()
            self.assertEqual(L.MINI_MARGIN, template.MINI_MARGIN)
            self.assertEqual(L.MINI_GAP, template.MINI_MARGIN)
            self.assertEqual(L.mini_gap(12), template.MINI_MARGIN)
        L._apply_dock_geometry()


if __name__ == "__main__":
    unittest.main()
