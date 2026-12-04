"""Home widgets: sentence case with the player app's names, in every theme.

Sound feature names and acronyms keep their canonical forms
(capstan_player_ui.case PHRASES and TOKENS: "DSEE Ultimate", "Phase
Linearizer", "Dynamic Normalizer", "EQ"). Since 0.8.0, sentence case is on by
default for every theme, home widget tiles included ("Library stats", "Audio
player"). Track metadata is never re-cased. The home sound adjustments tile
was removed in 0.8.0; the player's Sound page keeps its names
(sound_row_label)."""
from __future__ import annotations

import unittest
from unittest import mock

import cairo

from testsupport.themes import LIST, MODERN, PAD_TOML, TOGGLE_TOML, load_toml, theme_dir


def _home_strings(playing: bool = True) -> list[str]:
    """Every string the home painters hand to show_text, plus the pad labels."""
    from capstan_ui import controls
    from capstan_widgets import draw as D
    from capstan_widgets.data import NowPlaying

    seen: list[str] = []
    real_show, real_pad = D.show_text, controls.draw_named_pad

    def show(cr, x, y, text, *a, **k):
        seen.append(text)
        return real_show(cr, x, y, text, *a, **k)

    def pad(cr, rect, label, *a, **k):
        seen.append(label)
        return real_pad(cr, rect, label, *a, **k)

    np = NowPlaying(playing=playing, status="Playing" if playing else "Paused", title="eq test tone", artist="dsee lab", album="tidal",
                    position_s=10, duration_s=100, format="FLAC")
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, D.SCREEN_W, D.SCREEN_H)
    with mock.patch.object(D, "show_text", show), mock.patch.object(controls, "draw_named_pad", pad):
        D.draw_home(cairo.Context(surf), {"albums": 1, "tracks": 2, "artists": 1}, np)
    return seen


class HomeCopyTests(unittest.TestCase):
    def test_tables_are_the_player_apps(self):
        from capstan_player_ui import case
        from capstan_widgets.draw import home_copy

        with load_toml(LIST):
            for raw, canon in case.PHRASES:
                self.assertEqual(home_copy(raw), canon)
            for raw, canon in case.TOKENS.items():
                self.assertEqual(home_copy(raw), canon)

    def test_sentence_case_and_brand_names(self):
        from capstan_widgets.draw import home_copy

        for toml in (LIST, PAD_TOML, TOGGLE_TOML):
            with self.subTest(theme=toml.split()[3]), load_toml(toml):
                self.assertEqual(home_copy("library stats"), "Library stats")
                self.assertEqual(home_copy("audio player"), "Audio player")
                self.assertEqual(home_copy("open player"), "Open player")
                self.assertEqual(home_copy("parametric eq"), "Parametric EQ")
                self.assertEqual(home_copy("usb dac connected"), "USB DAC connected")
                self.assertEqual(home_copy("DSEE ultimate"), "DSEE Ultimate")

    def test_sound_page_labels_unchanged_by_the_widget_rule(self):
        """The Sound page reads sound_row_label: its own rule (sentence case +
        tables) applies there."""
        from capstan_widgets.draw import sound_row_label

        with load_toml(LIST):
            self.assertEqual(sound_row_label("dsee"), "DSEE ultimate")
            self.assertEqual(sound_row_label("dcpl", short=True), "phase linearizer")

    def test_home_screen_draws_brand_names_and_keeps_metadata(self):
        for toml in (LIST, PAD_TOML, TOGGLE_TOML):
            with load_toml(toml):
                seen = _home_strings()
            # no tile titles, a Library row (the playing track on it) and no stats widget.
            for s in ("Library",):
                self.assertIn(s, seen)
            for s in ("Library stats", "Audio player", "Now playing", "library stats", "audio player", "FLAC"):
                self.assertNotIn(s, seen)
            with load_toml(toml):
                idle = _home_strings(playing=False)
            self.assertIn("1 artist  \u00b7  1 album  \u00b7  2 tracks", idle)
            # 0.8.0: no sound adjustments tile on the home screen
            for s in ("Sound adjustments", "Audio status", "DSEE Ultimate", "Phase Linearizer", "Equalizer"):
                self.assertNotIn(s, seen)
            for s in ("eq test tone", "dsee lab", "tidal"):          # track metadata as tagged
                self.assertIn(s, seen)

    def test_real_modern_theme(self):
        if not (MODERN / "theme.toml").is_file():
            self.skipTest("modern theme not on this box")
        from capstan_widgets.draw import home_copy

        with theme_dir(MODERN):
            self.assertEqual(home_copy("library stats"), "Library stats")

STATS = {"albums": 12, "tracks": 140, "artists": 9, "length": "9h 12m", "size": "4.1G",
         "quality_tile": [{"label": "96k/24", "tracks": 80, "pct_tracks": 57.1},
                          {"label": "lossy", "tracks": 40, "pct_tracks": 28.6},
                          {"label": "unknown", "tracks": 20, "pct_tracks": 14.3}],
         "format": {"FLAC": {"tracks": 100, "pct_tracks": 71.4}}}


def _strings(paint) -> list[str]:
    """Every string a painter hands to show_text or draw_named_pad (label and subtitle)."""
    from capstan_ui import controls
    from capstan_widgets import draw as D

    seen: list[str] = []
    real_show, real_pad = D.show_text, controls.draw_named_pad

    def show(cr, x, y, text, *a, **k):
        seen.append(text)
        return real_show(cr, x, y, text, *a, **k)

    def pad(cr, rect, label, *a, **k):
        seen.append(label)
        if k.get("subtitle"):
            seen.append(k["subtitle"])
        return real_pad(cr, rect, label, *a, **k)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, D.SCREEN_W, D.SCREEN_H)
    with mock.patch.object(D, "show_text", show), mock.patch.object(controls, "draw_named_pad", pad):
        paint(cairo.Context(surf), D)
    return seen


def _np(**kw):
    from capstan_widgets.data import NowPlaying

    base = dict(playing=True, status="Playing", title="eq test tone", artist="dsee lab", album="tidal",
                position_s=10, duration_s=100, format="FLAC", sample_rate=96000, bit_depth=24)
    base.update(kw)
    return NowPlaying(**base)


class EveryHomeWidgetTests(unittest.TestCase):
    """0.8.0: every home widget label is in sentence case in every theme (no home sound tile any more)."""

    def test_round6_home_rows_and_metadata_as_tagged(self):
        """The round 6 home (every theme, 0.8.0): sentence-case row labels, the
        counts line, and track metadata exactly as tagged."""
        from capstan_widgets.sources import SourceState

        np = _np()
        src = SourceState(None, "", "", ("qobuz",), True)
        for toml in (LIST, PAD_TOML):
            with self.subTest(toml=toml.split('"')[1]), load_toml(toml):
                seen = _strings(lambda cr, D: D.draw_home(cr, STATS, np, src=src))
            for s in ("Library", "Streaming", "Qobuz"):
                self.assertIn(s, seen)
            self.assertTrue(any(t.startswith("9 artists") for t in seen), seen)
            for s in ("eq test tone", "dsee lab"):      # metadata as tagged
                self.assertIn(s, seen)
            for s in ("Eq test tone", "Dsee lab", "Library stats", "Audio player", "Now playing", "library"):
                self.assertNotIn(s, seen)

    def test_launcher_open_player_and_toast(self):
        from capstan_widgets import draw as D

        def paint(cr, D):
            D.draw_player_launcher(cr, 160, 160, variant="w-player")
            D.draw_gold_open_player(cr, 400, 100, D.gold_open_player_spec(1))
            D.draw_tile_toast(cr, "usb dac busy", 600, 400)
            D.draw_tile_toast(cr, "added to tidal eq mix", 600, 400)

        with load_toml(LIST):
            seen = _strings(paint)
        for s in ("Player", "Open player"):
            self.assertIn(s, seen)
        with load_toml(PAD_TOML):
            seen = _strings(paint)
        for s in ("Player", "Open player"):
            self.assertIn(s, seen)
        self.assertTrue(D.home_copy)  # imported

    def test_toast_copy(self):
        from capstan_widgets.draw import home_copy

        with load_toml(LIST):
            self.assertEqual(home_copy("usb dac busy"), "USB DAC busy")
            self.assertEqual(home_copy("added to tidal eq mix"), "Added to tidal eq mix")   # a playlist name
        with load_toml(PAD_TOML):
            self.assertEqual(home_copy("usb dac busy"), "USB DAC busy")


if __name__ == "__main__":
    unittest.main()
