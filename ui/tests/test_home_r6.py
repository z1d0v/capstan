"""Capstan home screen and the status-bar quality rule.

The home is Now playing at the top (no heading, no quality label, elapsed and
remaining only), then a full-width Library row; content ends at y 432 of 1280
over a theme-coloured backdrop fade. The same home in every theme.
No device I/O: no capstan-sys calls, no power / brightness / timeout writes.
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import cairo
from capstan_widgets import draw as D
from capstan_widgets import sources as S
from capstan_widgets.data import NowPlaying
from capstan_widgets.launch import route_tile_tap
from testsupport.paths import shipped_theme
from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml

STATS = {"artists": 28, "albums": 32, "tracks": 451}
FULL_TOML = PAD_TOML + '\n[look]\nhome_style = "full"\n'
SHIPPED = ("modern", "midnight-gold", "tokyo-night", "sage-bureau", "washi", "atlas-liner")


def _np(playing: bool = True, **kw) -> NowPlaying:
    base = dict(playing=playing, status="Playing" if playing else "Paused", title="Linus and Lucy",
                artist="Vince Guaraldi Trio", album="A Charlie Brown Christmas", position_s=62.0,
                duration_s=184.0, sample_rate=96000, bit_depth=24, format="FLAC")
    base.update(kw)
    return NowPlaying(**base)


def _texts(fn) -> list[str]:
    seen: list[str] = []
    real = D.show_text

    def spy(cr, x, y, text, *a, **k):  # noqa: ANN001
        seen.append(text)
        return real(cr, x, y, text, *a, **k)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, D.SCREEN_W, D.SCREEN_H)
    with mock.patch.object(D, "show_text", spy):
        fn(cairo.Context(surf))
    return seen


def _home(np, src, **kw) -> list[str]:
    return _texts(lambda cr: D.draw_home(cr, STATS, np, src=src, **kw))


class HomeStateTests(unittest.TestCase):
    def test_playing_local(self):
        np, src = S.home_state(_np())
        self.assertEqual((src.active, src.row_kinds()), ("library", ("library",)))
        seen = _home(np, src)
        self.assertEqual(seen.count("Linus and Lucy"), 2)            # Now playing and the Library row
        self.assertIn("Library", seen)
        self.assertIn("1:02", seen)
        self.assertIn("-2:02", seen)
        for gone in ("Now playing", "Library stats", "Open player", "FLAC", "FLAC 24/96", "96k/24"):
            self.assertNotIn(gone, seen)

    def test_paused_shows_library_counts(self):
        np, src = S.home_state(_np(playing=False))
        self.assertEqual((src.active, src.row_kinds()), (None, ("library",)))
        seen = _home(np, src)
        full = "28 artists  \u00b7  32 albums  \u00b7  451 tracks"
        counts = [t for t in seen if t.startswith("28 artists")]
        self.assertEqual(len(counts), 1, seen)
        self.assertTrue(full.startswith(counts[0]) and full[len(counts[0]):][:5] in ("", "  \u00b7  "), counts)

    def test_nothing_playing(self):
        np, src = S.home_state(NowPlaying())
        self.assertEqual(src.active, None)
        seen = _home(np, src)
        self.assertIn("\u2014", seen)                                 # placeholders, no play circle
        self.assertFalse(D.play_button_visible(np))
        lay = D.play_layout(D.home_geometry())
        self.assertEqual(route_tile_tap("nowplaying", lay["cx"], lay["cy"], np=np), ("open", "player"))


class GeometryTests(unittest.TestCase):
    def test_content_ends_at_432_with_32px_gaps(self):
        g = D.home_geometry()
        self.assertEqual(D.HOME_BAR_H + g["end_y"], 432)
        self.assertEqual(g["cover_y"] - g["np_y"], D.FULL_LAUNCHER_GAP)    # above Now playing
        self.assertEqual(g["rows_y"] - g["np_end"], D.FULL_LAUNCHER_GAP)   # below it
        self.assertLess(D.HOME_BAR_H + g["fade_end"], D.SCREEN_H / 2)      # the wallpaper has the bottom half

    def test_same_home_in_every_style_and_shipped_theme(self):
        ref = D.home_windows()
        for toml in (PAD_TOML, TOGGLE_TOML, FULL_TOML):
            with self.subTest(toml=toml.split('"')[1]), load_toml(toml):
                self.assertEqual(D.home_windows(), ref)
        for name in SHIPPED:
            td = shipped_theme(name)
            if td is None:
                continue
            with self.subTest(theme=name), mock.patch.dict(os.environ, {"CAPSTAN_THEME_DIR": str(td)}):
                from capstan_ui import style, theme

                style.retheme(theme.reload(td))
                try:
                    self.assertEqual(D.home_windows(), ref)
                    _home(_np(), S.SourceState(active="library", title="Linus and Lucy"))
                finally:
                    os.environ.pop("CAPSTAN_THEME_DIR", None)
                    style.retheme(theme.reload())

    def test_windows_tile_the_band_without_gaps(self):
        for vis in (("nowplaying",), ()):
            from capstan_widgets.homelayout import home_placement

            kinds = ("library",)
            p = home_placement(vis, kinds)
            g = D.home_geometry("nowplaying" in vis, kinds)
            if vis:
                self.assertEqual(p["sources"][1], p["nowplaying"][3])
            self.assertGreaterEqual(p["sources"][1] + p["sources"][3], g["fade_end"])
            self.assertEqual(p["sources"][0], 0)
            self.assertEqual(p["sources"][2], D.SCREEN_W)

    def test_taps(self):
        top = D.home_windows()["sources"][1]
        g = D.home_geometry()
        src = S.SourceState()
        lib_y = g["rows_y"] + D.SOURCE_ROW_H / 2 - top
        self.assertEqual(route_tile_tap("sources", 300, lib_y, top=top, src=src), ("open", "player"))
        self.assertIsNone(route_tile_tap("sources", 300, g["end_y"] + 20 - top, top=top, src=src))   # the fade
        lay = D.play_layout(g)
        self.assertGreaterEqual(lay["diameter"], D.HOME_MIN_TOUCH)
        self.assertEqual(route_tile_tap("nowplaying", lay["cx"], lay["cy"], np=_np()), ("play_pause", "toggle"))
        self.assertEqual(route_tile_tap("nowplaying", 100, 100, np=_np()), ("open", "player"))

    def test_press_wash_is_the_row_not_the_window(self):
        top = D.home_windows()["sources"][1]
        g = D.home_geometry()
        src = S.SourceState()
        y = g["rows_y"] + D.SOURCE_ROW_H * 0.5 - top
        rect = D.press_rect("sources", 300, y, top=top, src=src)
        self.assertEqual(rect[1], g["rows_y"] - top)
        self.assertEqual(rect[3], D.SOURCE_ROW_H)
        self.assertIsNone(D.press_rect("sources", 300, g["end_y"] + 20 - top, top=top, src=src))


class BackdropTests(unittest.TestCase):
    def _px(self, surf, x, y):
        surf.flush()
        data = surf.get_data()
        i = y * surf.get_stride() + x * 4
        b, g, r, a = data[i], data[i + 1], data[i + 2], data[i + 3]
        return r, g, b, a

    def test_fades_to_the_theme_background(self):
        for name in ("washi", "midnight-gold"):
            td = shipped_theme(name)
            if td is None:
                continue
            with self.subTest(theme=name), mock.patch.dict(os.environ, {"CAPSTAN_THEME_DIR": str(td)}):
                from capstan_ui import style, theme

                style.retheme(theme.reload(td))
                try:
                    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, D.SCREEN_W, D.SCREEN_H)
                    g = D.home_geometry()
                    D.draw_home_backdrop(cairo.Context(surf), g)
                    want = tuple(round(c * 255) for c in style.rgb(style.FULL_BG))
                    self.assertEqual(self._px(surf, 5, int(g["end_y"]))[:3], want)
                    self.assertEqual(self._px(surf, 5, int(g["end_y"]))[3], 255)
                    mid = self._px(surf, 5, int((g["solid_end"] + g["fade_end"]) / 2))[3]
                    self.assertTrue(40 < mid < 220, mid)                       # soft, not a hard edge
                    self.assertEqual(self._px(surf, 5, int(g["fade_end"]) + 2)[3], 0)   # wallpaper below
                finally:
                    os.environ.pop("CAPSTAN_THEME_DIR", None)
                    style.retheme(theme.reload())


class FitSegmentsTests(unittest.TestCase):
    def test_drops_whole_segments(self):
        from capstan_widgets.draw import fit_segments

        w = len   # one unit per character
        line = "28 artists  \u00b7  32 albums  \u00b7  451 tracks"
        self.assertEqual(fit_segments(line, w, 100), line)
        self.assertEqual(fit_segments(line, w, 30), "28 artists  \u00b7  32 albums")
        self.assertEqual(fit_segments(line, w, 12), "28 artists")


class StatusBarQualityRuleTests(unittest.TestCase):
    def test_no_format_label_except_usb_dac(self):
        from capstan_shell.statusbar import bar_state_from, pack_status_bar

        for kw in ({"playing": True, "file_format": "FLAC", "bit_depth": 24, "sample_rate": 96000},
                   {"playing": True, "dsd": "DSD64"}, {"playing": True, "mpd_audio": "192000:24:2"},
                   {"playing": False}):
            st = bar_state_from(audio={"route": "se", "volume": 40}, **kw)
            self.assertIsNone(st.format, kw)
            self.assertIsNone(pack_status_bar(st)[0], kw)
        gadget = bar_state_from(playing=True, file_format="FLAC", bit_depth=24, sample_rate=96000,
                                audio={"route": "usb_gadget", "usb_dac": {"mode": "gadget", "streaming": True,
                                                                          "rate": 96000, "bits": 24,
                                                                          "format": "pcm"}})
        self.assertTrue(gadget.format.startswith("USB DAC"), gadget.format)
        self.assertIn("96", gadget.format)                                    # the incoming sample rate
        idle = bar_state_from(audio={"usb_dac": {"mode": "gadget"}})
        self.assertEqual(idle.format, "USB DAC")
        host = bar_state_from(playing=True, file_format="FLAC", bit_depth=16, sample_rate=44100,
                              audio={"route": "usb", "usb_dac": {"mode": "host"}})
        self.assertIsNone(host.format)       # no track-format fallback in host mode any more

    def test_drawn_bar_has_no_format(self):
        from capstan_shell import statusbar as SB

        st = SB.bar_state_from(playing=True, file_format="FLAC", bit_depth=24, sample_rate=96000,
                               audio={"route": "se", "volume": 40})
        seen = []
        real = SB._show

        def spy(cr, x, y, text, *a, **k):  # noqa: ANN001
            seen.append(text)
            return real(cr, x, y, text, *a, **k)

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, D.SCREEN_W, SB.BAR_H)
        with mock.patch.object(SB, "_show", spy):
            SB.draw_status_bar(cairo.Context(surf), st)
        self.assertFalse([t for t in seen if "FLAC" in t or "24/96" in t], seen)


if __name__ == "__main__":
    unittest.main()
