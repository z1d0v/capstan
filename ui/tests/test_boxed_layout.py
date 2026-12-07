"""Boxed / toggle-style layout (the family Atlas liner uses; Retro 82 was its
shipped example until 0.8.0), tested on the CC0 fixture
tests/fixtures/themes/boxed-toggle.

- Home: the audio player spans the full width under library stats (the home
  sound tile is gone), drawn as the wide banner with the play circle on the
  right; taps unchanged.
- Sound page: each row's '?' sits right after the control name, as on the
  list skin (modern), not in a column at the left edge.
"""
from __future__ import annotations

import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from capstan_widgets.data import NowPlaying  # noqa: E402
from testsupport.paths import BOXED_TOGGLE, FIXTURES  # noqa: E402
from testsupport.template import theme_skin  # noqa: E402

LONG = "An extremely long album title that has to wrap or shorten in the banner"


@contextmanager
def boxed():
    from capstan_ui import style, theme

    root = FIXTURES / BOXED_TOGGLE
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")
    old = {k: os.environ.get(k) for k in keys}
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    os.environ["CAPSTAN_THEMES_DIR"] = str(FIXTURES)   # inherits the fixture tokyo-night
    os.environ["CAPSTAN_THEME_CACHE"] = "off"
    try:
        th = theme.reload(root)
        theme.register_fonts(th)
        style.retheme(th)
        yield th
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())


def _np(**kw):
    base = dict(playing=True, status="Playing", title="So What", artist="Miles Davis", album="Kind of Blue",
                position_s=151.0, duration_s=252.0, sample_rate=96000, bit_depth=24, format="FLAC")
    base.update(kw)
    return NowPlaying(**base)


class FixtureTests(unittest.TestCase):
    def test_fixture_is_a_boxed_toggle_theme(self):
        from capstan_ui.controls import uses_pads
        from capstan_ui import look

        with boxed() as th:
            self.assertEqual(th.control_style, "toggle")
            self.assertFalse(uses_pads())
            self.assertFalse(th.has_home())
            self.assertTrue(look.home_full())   # the 0.8.0 layout template: the round 6 home in every theme
            self.assertEqual(th.id, BOXED_TOGGLE)


class BoxedSoundHelpTests(unittest.TestCase):
    @theme_skin   # the theme's own settings skin
    def test_help_right_after_each_control_name(self):
        from capstan_player_ui import layout as L
        from capstan_player_ui.case import ui
        from capstan_player_ui.soundpage import HELP_AFTER_LABEL, sound_page_hits, sound_page_layout
        from capstan_ui.text import text_width
        from capstan_ui.typography import T

        state = {"mode": "direct", "eq": "warm", "dcpl": "on", "normalizer": "off", "leveling": "off",
                 "remaster_available": True}
        with boxed():
            lay = sound_page_layout(state)
            self.assertNotIn(lay.get("style"), ("pads", "list"))
            hits = sound_page_hits(lay)
            xs = set()
            for r in lay["rows"]:
                with self.subTest(row=r["id"]):
                    on = r["on"] and r["available"]
                    lw = text_width(ui(r["label"]), T.body, weight=600 if on else 400)
                    hx, hy, hw, hh = r["help"]
                    self.assertAlmostEqual(hx, L.LEFT + lw + HELP_AFTER_LABEL, places=3)
                    xs.add(round(hx))
                    if "toggle" in r:
                        self.assertLess(hx + hw + 8, r["toggle"][0])
                    if r["available"]:
                        cx, cy = hx + hw / 2, r["rect"][1] + r["rect"][3] / 2
                        hit = next(i for i, (x, y, w, h) in hits if x <= cx < x + w and y <= cy < y + h)
                        self.assertEqual(hit, f"help:{r['id']}")
                        # The label itself still opens / flips, not help.
                        lx = L.LEFT + 4
                        hit = next(i for i, (x, y, w, h) in hits if x <= lx < x + w and y <= cy < y + h)
                        self.assertNotEqual(hit, f"help:{r['id']}")
            self.assertGreater(len(xs), 1)   # follows each label, no shared column
            # Audio status: its '?' already sat after the text; unchanged.
            self.assertGreater(lay["badge_help"][0], L.LEFT + text_width("audio status", T.body))


if __name__ == "__main__":
    unittest.main()
