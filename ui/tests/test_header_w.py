"""No brand mark in the top-right header of the player-ui full pages or of the
Settings app, and no invisible home tap zone where it was. The Capstan emblem
itself (style.draw_capstan_mark, splash, home tiles, lock) is untouched."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from capstan_player_ui import layout as L
from capstan_ui.header import layout_header_right
from testsupport.paths import dev_themes_dir  # noqa: E402


# --- Player-ui pages -------------------------------------------------------------------------------

THEMES = dev_themes_dir()

ROOT = Path(__file__).resolve().parents[1]


class HeaderPackTests(unittest.TestCase):
    def test_flag_off(self):
        self.assertFalse(L.HEADER_W)

    def test_show_w_false_packs_battery_on_the_right_edge(self):
        p = layout_header_right("audio player", battery="100%", left=L.LEFT, right=L.RIGHT,
                                title_y=L.TITLE_Y, w_size=L.W_SIZE, show_w=False)
        names = [s.name for s in p.slots]
        self.assertNotIn("w", names)
        bat = next(s for s in p.slots if s.name == "battery")
        self.assertAlmostEqual(bat.right, L.RIGHT, delta=1)

    def test_default_still_has_w_for_settings_and_others(self):
        p = layout_header_right("theme", battery="100%", left=L.LEFT, right=L.RIGHT,
                                title_y=L.TITLE_Y, w_size=L.W_SIZE)
        self.assertIn("w", [s.name for s in p.slots])

    def test_search_and_extra_keep_a_token_gap(self):
        from capstan_ui.style import SPACE_M
        p = layout_header_right("library", battery="100%", show_search=True, extra=(42, 22),
                                left=L.LEFT, right=L.RIGHT, title_y=L.TITLE_Y,
                                w_size=L.W_SIZE, show_w=False)
        sl = sorted(p.slots, key=lambda s: s.x)
        for a, b in zip(sl, sl[1:]):
            self.assertGreaterEqual(b.x - a.right, SPACE_M - 0.5, (a.name, b.name))
        self.assertLessEqual(sl[-1].right, L.RIGHT + 0.5)

    def test_capstan_mark_drawer_and_geometry(self):
        # draw_capstan_mark paints the geometric Capstan emblem; legacy W polygon data is gone.
        import cairo
        from capstan_ui import theme
        from capstan_ui.style import draw_capstan_mark
        self.assertFalse(any(k.startswith("W_") and k.endswith(("MARK", "DOT")) for k in vars(theme)))
        self.assertEqual(set(theme.CAPSTAN_MARK), {"line", "shaft", "roller", "axle"})
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
        draw_capstan_mark(cairo.Context(s), 0, 0, 44, (1, 1, 1))
        s.flush()
        self.assertGreater(sum(1 for i in range(3, 64 * 64 * 4, 4) if bytes(s.get_data())[i] == 255), 50)


class AllThemesTests(unittest.TestCase):
    def test_no_w_on_player_pages_every_theme_and_mode(self):
        if not THEMES.is_dir():
            self.skipTest("themes not in the dev tree")
        env = {k: v for k, v in os.environ.items() if k not in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE")}
        n = 0
        for t in sorted(p for p in THEMES.iterdir() if (p / "theme.toml").is_file() or (p / "theme.ini").is_file() or p.is_dir()):
            if not t.is_dir():
                continue
            for mode in ("dark", "bright"):
                with self.subTest(theme=t.name, mode=mode):
                    r = subprocess.run([sys.executable, str((Path(__file__).parent / "testsupport" / "no_header_w_check.py")),
                                        str(t), mode], capture_output=True, text=True, env=env, timeout=300)
                    self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                    res = json.loads(r.stdout.strip().splitlines()[-1])
                    self.assertEqual(res["failures"], [])
                    self.assertGreaterEqual(res["screens"], 6)
                    n += 1
        self.assertGreaterEqual(n, 6)


# --- Settings app ----------------------------------------------------------------------------------


class SettingsNoHeaderW(unittest.TestCase):
    def test_no_w_hit_api(self):
        from capstan_settings import layout as L
        self.assertFalse(hasattr(L, "w_hit"))
        self.assertFalse(hasattr(L, "W_HIT_SIZE"))

    def test_page_hits_never_contain_w(self):
        from capstan_settings import layout as L
        for page in ("hub", "display", "theme"):
            ids = [i for i, _ in L.page_hits(page, [], [], back=False, state=None)] if page != "theme" else []
            self.assertNotIn("w", ids)

    def test_both_chromes_pass_show_w_false(self):
        import cairo
        from unittest import mock

        from capstan_settings import render
        from capstan_ui import header
        real = header.layout_header_right
        for fn in (render._chrome, render._chrome_large):
            calls = []

            def spy(*a, **kw):
                calls.append(kw)
                return real(*a, **kw)

            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 800)
            with mock.patch.object(header, "layout_header_right", spy), \
                    mock.patch.object(render, "draw_capstan_mark", side_effect=AssertionError("mark drawn")) as dw:
                pack = fn(cairo.Context(surf), "display", battery="80%")
            self.assertEqual([kw.get("show_w") for kw in calls], [False], fn.__name__)
            dw.assert_not_called()
            self.assertNotIn("w", [s.name for s in pack.slots], fn.__name__)

    def test_w_tap_is_not_handled(self):
        from testsupport.settings import state
        for page in ("hub", "display", "theme"):
            st = state()
            st.page = page
            nav = list(st.nav)
            self.assertEqual(st.handle_hit("w"), "", page)
            self.assertEqual(st.nav, nav, page)

    def test_header_pack_has_no_w_slot(self):
        from capstan_settings import layout as L
        from capstan_ui.header import layout_header_right
        p = layout_header_right("x", battery="80%", show_search=False, left=L.LEFT, right=L.RIGHT,
                                title_y=L.TITLE_Y, w_size=L.W_SIZE, show_w=False)
        self.assertNotIn("w", [s.name for s in p.slots])


if __name__ == "__main__":
    unittest.main()
