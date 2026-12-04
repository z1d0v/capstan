"""Wide now-playing banner: degrade instead of raising when the facts overflow.

On the AM2 resume (20:55, 16 Nov) the home tile was drawn at buffer scale 1
and draw_wide_nowplaying raised `now-playing facts overflow the tile: block
170 in 136 px` from the GTK draw handler. Drawing must never raise.
"""
from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("capstan-ui", "capstan-widgets", "tests"):
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)

import cairo  # noqa: E402

from capstan_widgets import draw  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402
from testsupport.themes import PAD_TOML, load_toml  # noqa: E402

LONG = NowPlaying(
    playing=True, status="Playing",
    title="A Very Long Song Title That Will Not Fit A Compact Tile Column In One Go",
    artist="An Equally Long Collaborator Name Featuring Someone Else",
    album="The Extended Edition Of An Already Long Album Title",
    position_s=10, duration_s=300, format="FLAC", sample_rate=96000, bit_depth=24,
)
NORMAL = NowPlaying(
    playing=True, status="Playing", title="So Warm", artist="Mirel Davanzo", album="Kiln of Blue",
    position_s=151, duration_s=252, format="FLAC", sample_rate=96000, bit_depth=24,
)


def _draw(np, w, h):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    draw.draw_wide_nowplaying(cairo.Context(surf), np, w, h)


class WideNowPlayingOverflowTests(unittest.TestCase):
    def setUp(self):
        draw._np_overflow_logged = False

    def test_normal_layout_fits_the_pad_tile(self):
        """The approved layout must fit as is: asserted here, never raised at runtime."""
        with load_toml(PAD_TOML):
            w, h = draw.home_tiles()["nowplaying"]
            g = draw.wide_nowplaying_geometry(w, h)
            fit = draw.wide_nowplaying_fit(NORMAL, g["value_w"], g["avail"])
            self.assertTrue(fit["fits"], fit)
            self.assertIsNone(fit["degraded"])
            self.assertEqual([k for k, _ in fit["rows"]], ["artist", "album", "track", "time"])
            self.assertLessEqual(max(draw.ART_SIZE, fit["text_h"]), g["avail"] + 0.5)

    def test_overflow_degrades_without_raising_and_logs_once(self):
        with load_toml(PAD_TOML):
            w, h = draw.home_tiles()["nowplaying"]
            g = draw.wide_nowplaying_geometry(w, h)
            fit = draw.wide_nowplaying_fit(LONG, g["value_w"], g["avail"])
            self.assertFalse(fit["fits"])
            self.assertGreater(fit["need_h"], g["avail"])
            self.assertLessEqual(fit["text_h"], g["avail"] + 0.5)
            keys = [k for k, _ in fit["rows"]]
            self.assertIn("track", keys, "the track is the last fact to go")
            for _k, ls in fit["rows"]:
                self.assertEqual(len(ls), 1)
            buf = io.StringIO()
            with redirect_stderr(buf):
                _draw(LONG, w, h)
                _draw(LONG, w, h)
            out = buf.getvalue().splitlines()
            self.assertEqual(len(out), 1, out)
            self.assertIn("now-playing facts overflow the tile", out[0])
            self.assertIn("degraded: one line per fact", out[0])

    def test_tiny_tile_drops_facts_in_priority_order_and_never_raises(self):
        with load_toml(PAD_TOML):
            line = draw.np_line()
            for avail, expect in ((line * 3, ["artist", "track", "time"]), (line * 2, ["artist", "track"]),
                                  (line, ["track"]), (line / 2, [])):
                fit = draw.wide_nowplaying_fit(LONG, 200, avail)
                self.assertEqual([k for k, _ in fit["rows"]], expect, avail)
            with redirect_stderr(io.StringIO()):
                for h in (200, 120, 60, 10):
                    _draw(LONG, 696, h)  # must not raise

    def test_overlong_single_word_is_shortened_not_raised(self):
        np = NowPlaying(title="Supercalifragilisticexpialidocious" * 4, artist="x", album="y")
        with load_toml(PAD_TOML), redirect_stderr(io.StringIO()):
            fit = draw.wide_nowplaying_fit(np, 120, 1000)
            self.assertEqual(len(dict(fit["rows"])["track"]), 1)
            _draw(np, 696, 236)


class TileDrawHandlerTests(unittest.TestCase):
    def test_on_draw_never_raises_and_logs_once(self):
        from capstan_widgets.app import Tile

        class Boom:
            kind = "nowplaying"

            def _draw(self, cr):
                raise ValueError("now-playing facts overflow the tile: block 170 in 136 px")

        t = Boom()
        buf = io.StringIO()
        with redirect_stderr(buf):
            self.assertFalse(Tile._on_draw(t, None, None))
            self.assertFalse(Tile._on_draw(t, None, None))
        self.assertEqual(buf.getvalue().count("tile draw failed"), 1)


if __name__ == "__main__":
    unittest.main()
