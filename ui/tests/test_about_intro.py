"""About: the hub's logo row and the About page's single group, in every theme (dark/bright)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sib in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player", "capstan-settings"):
    sys.path.insert(0, str(ROOT / sib))

import cairo  # noqa: E402

from capstan_settings import layout as L  # noqa: E402
from capstan_settings import model as M  # noqa: E402
from capstan_settings import render as SR  # noqa: E402
from capstan_settings.state import SettingsState  # noqa: E402
from testsupport.paths import FIXTURES, dev_themes_dir  # noqa: E402

# The full theme collection when it sits beside the tree, else the colour and
# layout fixtures that ship with the tests.
THEMES = dev_themes_dir() if dev_themes_dir().is_dir() else FIXTURES
GB = 1_000_000_000
ABOUT = {"model": "NW-WM1AM2", "capstan": "0.1.0", "kernel": "5.4", "packages": [("capstan-ui", "0.1.0-15")],
         "licences": [{"package": "capstan-ui", "id": "MIT", "text": "MIT"}]}
STORAGE = {"internal": None, "microsd": {"total": 238 * GB, "free": 141 * GB, "used": 97 * GB}}


class AboutPageTests(unittest.TestCase):
    def test_rows(self):
        rows = M.about_rows(ABOUT, STORAGE, {"battery_health": "Good"})
        self.assertEqual([r.id for r in rows], ["model", "capstan", "kernel", "storage", "health", "licences"])
        self.assertEqual(rows[-1].target, "about/licences")
        self.assertNotIn("intro", [r.kind for r in rows])

    def test_hub_row_is_tappable_and_last(self):
        rows = M.hub_rows({}, about=ABOUT)
        boxes = L.row_boxes(rows)
        gap, about = boxes[-2], boxes[-1]
        self.assertEqual((gap[0].kind, about[0].kind), ("gap", "brand"))
        self.assertGreaterEqual(about[1][3], 100.0)
        x, y, w, h = about[1]
        hit = L.hit_at([], x + w / 2, y + h / 2, page="hub", rows=rows, back=False, scroll=0.0)
        self.assertEqual(hit, "open:about")
        gx, gy, gw, gh = gap[1]
        self.assertNotEqual(L.hit_at([], gx + gw / 2, gy + gh / 2, page="hub", rows=rows, back=False, scroll=0.0),
                            "open:about")

    def test_logo_is_the_themes_own_mark_never_tinted(self):
        from unittest import mock
        rows = M.hub_rows({}, about=ABOUT)
        brand, rect = L.row_boxes(rows)[-1]
        calls = []
        real = SR.draw_capstan_mark
        with mock.patch.object(SR, "draw_capstan_mark", side_effect=lambda *a, **k: (calls.append((a, k)), real(*a, **k))[1]):
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            SR._draw_row(cairo.Context(surf), brand, rect, [])
        self.assertTrue(calls)
        # the real mark: (cr, x, y, size), no fill / colour argument at all
        self.assertTrue(all(len(a) == 4 and not k for a, k in calls), calls)

    def test_renders_in_every_theme_and_mode_and_size(self):
        from capstan_ui import style, theme
        tids = sorted(p.name for p in THEMES.iterdir() if (p / "theme.toml").is_file()) if THEMES.is_dir() else []
        if not tids:
            self.skipTest("no theme trees available")
        for tid in tids:
            root = THEMES / tid
            modes = ("dark", "bright") if tid == "modern" else (None,)
            for mode in modes:
                with self.subTest(theme=tid, mode=mode):
                    if mode:
                        os.environ["CAPSTAN_THEME_MODE"] = mode
                    else:
                        os.environ.pop("CAPSTAN_THEME_MODE", None)
                    os.environ["CAPSTAN_THEME_DIR"] = str(root)
                    os.environ["CAPSTAN_THEMES_DIR"] = str(THEMES)
                    th = theme.reload(root)
                    style.retheme(th)
                    SR._retheme()
                    for page in ("hub", "about"):
                        st = SettingsState(display_available=True, spawn=lambda fn: None)
                        st.about = ABOUT
                        st.storage = STORAGE
                        st.apply_system({"ok": True, "battery_pct": 80, "battery_health": "Good"})
                        st.open_view(page)
                        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                        SR.draw_settings(cairo.Context(surf), st)  # no ellipsis assertion, no exception
        os.environ.pop("CAPSTAN_THEME_DIR", None)
        os.environ.pop("CAPSTAN_THEME_MODE", None)
        os.environ.pop("CAPSTAN_THEMES_DIR", None)


class AboutDescriptionTests(unittest.TestCase):
    def test_description_uses_the_fixed_breaks(self):
        from capstan_settings import layout as L
        from capstan_settings.pages import ABOUT_INTRO

        self.assertFalse(ABOUT_INTRO.endswith("."))
        from unittest import mock

        # the mono test face at the 0.8.0 template text is wider than any shipped
        # face (Inter, Plex, Josefin, Zen Kaku all keep these breaks at 26 px):
        # give it the room a shipped face would leave
        with mock.patch.object(L, "INNER0", 720):
            lines = L.about_intro_lines()
        self.assertEqual(lines, [
            "A lean, music-focused Linux distribution",
        ])

    def test_an_overwide_line_falls_back_to_wrapping(self):
        from unittest import mock

        from capstan_settings import layout as L

        with mock.patch.object(L, "INNER0", 160):
            lines = L.about_intro_lines()
        self.assertGreater(len(lines), 1)
        self.assertEqual(" ".join(lines), "A lean, music-focused Linux distribution")

    def test_non_affiliation_notice_present_and_wraps(self):
        from unittest import mock

        from capstan_settings import layout as L
        from capstan_settings.pages import ABOUT_NOTICE

        self.assertIn("Independent open-source project", ABOUT_NOTICE)
        self.assertIn("Not affiliated with Sony Group Corporation", ABOUT_NOTICE)
        with mock.patch.object(L, "INNER0", 720):
            lines = L.about_notice_lines()
        self.assertEqual(" ".join(lines), ABOUT_NOTICE)
        with mock.patch.object(L, "INNER0", 160):
            wrapped = L.about_notice_lines()
        self.assertGreater(len(wrapped), 2)
        self.assertEqual(" ".join(wrapped), ABOUT_NOTICE)


if __name__ == "__main__":
    unittest.main()
