"""Player page: the stage player in every theme (no info rows, no DSP line),
and the bottom "up next" line is gone (swipe up / Up still open the queue)."""
from __future__ import annotations

import unittest

import cairo

from capstan_player_ui import layout as L
from capstan_player_ui.model import UIState
from capstan_widgets.data import NowPlaying

from testsupport.themes import PAD_TOML, TOGGLE_TOML, load_toml


def _state() -> UIState:
    np = NowPlaying(playing=True, status="Playing", title="so warm", artist="mirel davanzo",
                    album="kiln of blue", position_s=151, duration_s=252, bit_perfect=False,
                    sample_rate=44100, bit_depth=16, format="FLAC")
    st = UIState(np=np)
    st.sound = {"eq": "warm"}
    return st


class StagePlayerTests(unittest.TestCase):
    """0.8.0 layout template: every theme has Modern's stage player (cover,
    then the centred title / artist / album), never the label/value table."""

    def _check(self):
        from capstan_ui import look

        L._retheme()
        self.assertTrue(look.stage_player())
        self.assertGreater(L.BOX[3], 400, "cover still a usable square")
        self.assertLess(L.BOX[1] + L.BOX[3], L.DOTS_Y)

    def test_toggle_theme(self):
        with load_toml(TOGGLE_TOML):
            self._check()
        L._retheme()

    def test_pad_theme(self):
        with load_toml(PAD_TOML):
            self._check()
        L._retheme()


class NoDspRowTests(unittest.TestCase):
    """DSP state is not shown on the player page (any theme, any DSP state)."""

    def _texts(self, st):
        from capstan_player_ui import render

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
        cr = cairo.Context(surf)
        drawn = []
        orig = render._text
        render._text = lambda cr, x, y, t, *a, **k: (drawn.append(t), orig(cr, x, y, t, *a, **k))
        try:
            render.draw_player(cr, st)
        finally:
            render._text = orig
        return drawn

    def test_no_dsp_row_with_dsp_on_or_remaster(self):
        for toml in (TOGGLE_TOML, PAD_TOML):
            with load_toml(toml):
                L._retheme()
                for snd in ({"eq": "warm"}, {"mode": "remaster", "remaster_available": True},
                            {"mode": "direct", "dcpl": "type-a"}):
                    st = _state()
                    st.sound = snd
                    texts = self._texts(st)
                    for label in ("Artist", "Album", "Track", "Format", "Quality"):
                        self.assertNotIn(label, texts)   # no label/value table (stage player)
                    for value in ("so warm", "mirel davanzo", "kiln of blue"):
                        self.assertIn(value, texts)
                    for bad in ("DSP on", "remaster DSD", "Remaster DSD", "bit-perfect", "Bit-perfect"):
                        self.assertNotIn(bad, texts, (toml.split()[3], snd))
            L._retheme()

    def test_no_dsp_hit_target(self):
        ids = [rid for rid, _ in L.hit_regions(_state())]
        self.assertFalse([i for i in ids if "dsp" in i.lower()])
        self.assertEqual(L.INFO_LINES, 5)


class NoUpNextLineTests(unittest.TestCase):
    def test_no_upnext_tap_target(self):
        ids = [rid for rid, _ in L.hit_regions(_state())]
        self.assertNotIn("upnext", ids)

    def test_bottom_strip_draws_nothing_without_toast(self):
        from capstan_player_ui import render

        st = _state()
        st.toast = ""
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
        cr = cairo.Context(surf)
        drawn = []
        orig = render._text
        render._text = lambda cr, x, y, t, *a, **k: (drawn.append(t), orig(cr, x, y, t, *a, **k))
        try:
            render._bottom_line(cr, st)
        finally:
            render._text = orig
        self.assertEqual(drawn, [])
        st.toast = "added to Favorites"
        # The toast is the shared HUD now (overlay-20261123): spy hud.paint_text.
        from capstan_ui import hud

        orig_hud = hud.paint_text
        hud.paint_text = lambda cr, t, *a, **k: (drawn.append(t), orig_hud(cr, t, *a, **k))[1]
        try:
            render._bottom_line(cr, st)
        finally:
            hud.paint_text = orig_hud
        self.assertEqual(drawn, ["Added to Favorites"])


if __name__ == "__main__":
    unittest.main()


class NoLyricsPageTests(unittest.TestCase):
    def test_no_lyrics_page_dot_or_hit(self):
        from capstan_player_ui import render
        from capstan_player_ui.pages import PAGE_LABELS, PAGES, Nav
        from capstan_player_ui import spectrum
        spectrum.set_available(True)
        self.addCleanup(spectrum.set_available, None)

        self.assertNotIn("lyrics", PAGES)
        self.assertNotIn("lyrics", PAGE_LABELS)
        self.assertNotIn("lyrics", render.PAGE_DRAW)
        self.assertEqual(len(L.dot_centers()), 4)
        ids = [rid for rid, _ in L.hit_regions(_state())]
        self.assertFalse([i for i in ids if "lyric" in i])
        nav = Nav()
        seen = [nav.next_page() for _ in range(6)]
        self.assertNotIn("lyrics", seen)
        self.assertEqual(seen, ["bio", "album", "spectrum", "cover", "bio", "album"])
        nav.page = "lyrics"  # stale state from an older build
        self.assertEqual(nav.next_page(), "bio")

    def test_ui_state_has_no_lyrics(self):
        st = _state()
        self.assertFalse(hasattr(st, "lyrics"))
        self.assertFalse(hasattr(st, "lyric_index"))
