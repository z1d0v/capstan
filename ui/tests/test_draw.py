#!/usr/bin/env python3
"""Headless Cairo previews and the no-ellipsis / thin-bar layout rules."""
from __future__ import annotations

import os
from contextlib import contextmanager
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))
sys.path.insert(0, str(ROOT / "tests"))

from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_widgets.draw import (  # noqa: E402
    SOUND_ROW_LABELS,
    library_format,
    library_rows,
    home_tile_top,
    nowplaying_rows,
    render_home_png,
    render_tile_png,
)
from capstan_ui.style import contains_ellipsis  # noqa: E402
from testsupport.widgets import SAMPLE  # noqa: E402


@contextmanager
def preview_dir():
    """Write preview PNGs to $CAPSTAN_PREVIEW_DIR or a temporary directory."""
    env = os.environ.get("CAPSTAN_PREVIEW_DIR")
    if env:
        path = Path(env)
        path.mkdir(parents=True, exist_ok=True)
        yield path
        return
    with tempfile.TemporaryDirectory() as td:
        yield Path(td)


class DrawTests(unittest.TestCase):
    def test_rows_have_no_ellipsis(self):
        for key, val in library_rows(SAMPLE) + nowplaying_rows(NowPlaying(title="So Warm", artist="Mirel Davanzo")):
            self.assertFalse(contains_ellipsis(key))
            self.assertFalse(contains_ellipsis(val))
        self.assertEqual(library_format(SAMPLE), "FLAC 89%")

    def test_nowplaying_row_order_uses_track(self):
        rows = nowplaying_rows(
            NowPlaying(
                title="So Warm",
                artist="Mirel Davanzo",
                album="Kiln of Blue",
                format="FLAC",
                sample_rate=96000,
                bit_depth=24,
            )
        )
        self.assertEqual(
            [k for k, _ in rows],
            ["artist", "album", "track", "quality", "format", "time"],
        )
        values = dict(rows)
        self.assertEqual(values["track"], "So Warm")
        self.assertEqual(values["artist"], "Mirel Davanzo")
        self.assertEqual(values["album"], "Kiln of Blue")
        self.assertNotIn("song", values)
        for key, val in rows:
            self.assertFalse(contains_ellipsis(key))
            self.assertFalse(contains_ellipsis(val))

    def test_thin_bar_height(self):
        from capstan_ui import style, theme

        th = theme.current()
        bar_h = style.BAR_H  # read now: the import-time value is stale after a retheme
        self.assertEqual(bar_h, int(th.metric("bar")))
        dp = th.layout("progress_height")
        if dp is not None:  # theme length is in dp: a thin line of that physical size
            self.assertEqual(bar_h, th.design_px(float(dp)))
        self.assertLessEqual(bar_h, 12)

    def _sample_np(self, **kwargs):
        data = dict(
            playing=True,
            status="Playing",
            title="So Warm",
            artist="Mirel Davanzo",
            album="Kiln of Blue",
            position_s=151,
            duration_s=252,
            bit_perfect=True,
            sample_rate=96000,
            bit_depth=24,
            format="FLAC",
            output_path="hw:0,0 4.4mm",
        )
        data.update(kwargs)
        return NowPlaying(**data)

    def _preview_sound(self, **kwargs):
        state = {
            "mode": "direct",
            "eq": "off",
            "dcpl": "off",
            "normalizer": "off",
            "user_presets": {"warm": {"name": "warm"}},
            "remaster_available": True,
        }
        state.update(kwargs)
        return state

    def test_render_pngs(self):
        with preview_dir() as preview:
            np = self._sample_np()
            sound = self._preview_sound()
            lib = render_tile_png("library", preview / "library-stats.png", stats=SAMPLE)
            play = render_tile_png("nowplaying", preview / "now-playing.png", np=np)
            home = render_home_png(preview / "home.png", stats=SAMPLE, np=np, sound=sound)
            for p in (lib, play, home):
                self.assertTrue(p.is_file(), p)
                self.assertGreater(p.stat().st_size, 1000)

    def test_long_title_does_not_ellipsis(self):
        np = NowPlaying(
            title="A Very Long Song Title That Will Not Fit A Compact Tile Column In One Go",
            artist="An Equally Long Collaborator Name Featuring Someone Else",
            album="The Extended Edition Of An Already Long Album Title",
            format="FLAC",
            sample_rate=192000,
            bit_depth=24,
        )
        rows = nowplaying_rows(np)
        for _, val in rows:
            self.assertFalse(contains_ellipsis(val))
        with tempfile.TemporaryDirectory() as td:
            path = render_tile_png("nowplaying", Path(td) / "long.png", np=np)
            self.assertTrue(path.is_file())

    def test_single_theme_accent(self):
        from capstan_ui import style, theme

        # one accent, from the active theme (read now: import-time values go
        # stale after a retheme)
        self.assertEqual(style.ACCENT, style.GOLD)
        self.assertEqual(style.ACCENT, theme.current().color("accent"))

    def test_progress_bar_stays_gold_at_end_of_track(self):
        from capstan_ui.style import ACCENT, GOLD, progress_fill_color

        self.assertEqual(ACCENT, GOLD)
        self.assertEqual(progress_fill_color(0.5), ACCENT)
        self.assertEqual(progress_fill_color(0.9), ACCENT)
        self.assertEqual(progress_fill_color(1.0), ACCENT)
        self.assertEqual(progress_fill_color(0.95, fill=GOLD), GOLD)


    def test_rendered_pngs_have_no_peach_and_no_ellipsis_labels(self):
        from PIL import Image

        peach = (0xFA, 0xA9, 0x68)
        np = self._sample_np()
        sound = self._preview_sound(eq="warm")
        with preview_dir() as preview:
            paths = [
                render_tile_png("library", preview / "library-stats.png", stats=SAMPLE),
                render_tile_png("nowplaying", preview / "now-playing.png", np=np),
                render_home_png(preview / "home.png", stats=SAMPLE, np=np, sound=sound),
            ]
            for path in paths:
                im = Image.open(path).convert("RGB")
                self.assertFalse(
                    any(px == peach for px in im.getdata()),
                    f"peach #FAA968 found in {path}",
                )
        for label in list(SOUND_ROW_LABELS.values()) + ["audio status", "bit-perfect", "DSP on", "remaster DSD", "equalizer · warm"]:
            self.assertFalse(contains_ellipsis(label), label)
            self.assertNotIn("direct", label.lower())

    def test_nowplaying_has_no_hw_status_line(self):
        """The bit-perfect / hardware-output line is gone; bottoms stay identical."""
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            a = render_tile_png(
                "nowplaying",
                Path(td) / "a.png",
                np=self._sample_np(bit_perfect=True, output_path="hw:0,0 4.4mm"),
            )
            b = render_tile_png(
                "nowplaying",
                Path(td) / "b.png",
                np=self._sample_np(bit_perfect=False, output_path="processed path"),
            )
            im_a = Image.open(a).convert("RGB")
            im_b = Image.open(b).convert("RGB")
            # Everything below the time row should be empty tile chrome.
            band_y = im_a.height - 70
            band_a = im_a.crop((10, band_y, im_a.width - 10, im_a.height - 8))
            band_b = im_b.crop((10, band_y, im_b.width - 10, im_b.height - 8))
            self.assertEqual(list(band_a.getdata()), list(band_b.getdata()))

    def test_no_sound_tile_anymore(self):
        """0.8.0: the home sound tile is gone (render_tile_png refuses it)."""
        from capstan_widgets.draw import home_tiles

        self.assertNotIn("sound", home_tiles())
        with tempfile.TemporaryDirectory() as td, self.assertRaises(ValueError):
            render_tile_png("sound", Path(td) / "x.png")

    def test_time_row_is_remaining_only(self):
        np = self._sample_np(position_s=151, duration_s=252)
        self.assertEqual(dict(nowplaying_rows(np))["time"], "-1:41")
        paused = self._sample_np(playing=False, status="Paused", position_s=509, duration_s=548)
        self.assertEqual(dict(nowplaying_rows(paused))["time"], "-0:39")
        self.assertAlmostEqual(paused.progress, 509 / 548)

    def test_nowplaying_paints_cover_when_art_is_present(self):
        from PIL import Image
        from capstan_widgets.draw import ART_SIZE, LIB_HEADER_H
        from capstan_ui.style import NOWPLAYING_PAD, TILE_BORDER

        with tempfile.TemporaryDirectory() as td:
            art = Path(td) / "cover.png"
            Image.new("RGB", (128, 128), (255, 0, 128)).save(art)
            with_art = render_tile_png(
                "nowplaying", Path(td) / "with-art.png", np=self._sample_np(art_url=str(art))
            )
            without = render_tile_png(
                "nowplaying", Path(td) / "no-art.png", np=self._sample_np()
            )
            im_a = Image.open(with_art).convert("RGB")
            im_b = Image.open(without).convert("RGB")
            x = int(TILE_BORDER + NOWPLAYING_PAD) + ART_SIZE // 2
            y = int(TILE_BORDER + NOWPLAYING_PAD + LIB_HEADER_H + 12) + ART_SIZE // 2
            # The thumbnail occupies that square only when art_url points to a file.
            self.assertNotEqual(im_a.getpixel((x, y)), im_b.getpixel((x, y)))
            r, g, b = im_a.getpixel((x, y))
            self.assertGreater(r, 200)
            self.assertLess(g, 40)
            self.assertGreater(b, 80)


class EmptyLibraryQualityTests(unittest.TestCase):
    def test_empty_library_quality_shows_dash(self):
        from capstan_widgets.draw import library_quality_header

        self.assertEqual(library_quality_header({}), ("quality", "—"))
        self.assertEqual(library_quality_header(None), ("quality", "—"))
        self.assertEqual(library_quality_header({"quality_tile": [{"label": "cd", "pct_tracks": 100}]}),
                         ("quality:", None))


class HomePlacementTests(unittest.TestCase):
    def test_home_tile_top_below_bar(self):
        from capstan_shell.statusbar import BAR_H
        from capstan_ui.style import MARGIN

        self.assertEqual(home_tile_top(0), 60)
        self.assertEqual(home_tile_top(BAR_H), BAR_H + MARGIN)
        # 12 design px ≈ 8 logical at the AM2's 0.625 scale, matching the side gap.
        self.assertEqual(round(MARGIN * 0.625), 8)


class LibraryYTests(unittest.TestCase):
    def test_default_sits_just_below_the_bar_zone(self):
        from capstan_widgets.app import LIB_Y_BELOW_BAR, library_y_design
        from capstan_ui.style import MARGIN

        self.assertEqual(library_y_design(), MARGIN)
        self.assertEqual(LIB_Y_BELOW_BAR, MARGIN)

    def test_removed_layout_overrides_are_ignored(self):
        from unittest import mock

        from capstan_widgets.homelayout import home_placement, library_y_design

        base = home_placement()
        env = {"CAPSTAN_BAR_ZONE": "0", "CAPSTAN_LIBRARY_Y": "40", "CAPSTAN_LIBRARY_X": "7",
               "CAPSTAN_NOWPLAYING_X": "7", "CAPSTAN_NOWPLAYING_Y": "7",
               "CAPSTAN_SOUND_X": "7", "CAPSTAN_SOUND_Y": "7"}
        with mock.patch.dict(os.environ, env):
            from capstan_ui.style import MARGIN

            self.assertEqual(library_y_design(), MARGIN)
            self.assertEqual(home_placement(), base)


if __name__ == "__main__":
    unittest.main()
