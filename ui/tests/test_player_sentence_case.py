"""Player app copy is sentence case in every theme.

Modern uses sentence case, so the player app follows it the way
capstan-settings already does: the dock labels, page titles, library tabs and
sort control, search labels, sheets, buttons, empty states and toasts. Since
0.8.0, every theme defaults to sentence case. Track metadata, playlist names
and user input are never re-cased."""
from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest import mock

import cairo

from testsupport.themes import LIST, PAD_TOML, TOGGLE_TOML, MODERN, load_toml, theme_dir, theme_dirs
from testsupport.template import theme_skin  # noqa: E402

DRAWING = ("render", "render_library", "render_search", "render_help", "render_eq", "dock")


@contextmanager
def captured():
    """Every string the player renderers hand to _text, in draw order."""
    import importlib

    from capstan_player_ui import render

    real = render._text
    seen: list[str] = []

    def spy(cr, x, y, text, *a, **k):
        seen.append(text)
        return real(cr, x, y, text, *a, **k)

    with mock.patch.multiple(render, _text=spy):
        patches = [mock.patch.object(importlib.import_module(f"capstan_player_ui.{m}"), "_text", spy)
                   for m in DRAWING if m != "render"]
        for p in patches:
            p.start()
        try:
            yield seen
        finally:
            for p in patches:
                p.stop()


def _draw(st) -> None:
    from capstan_player_ui import dock, layout as L
    from capstan_player_ui.render import draw_screen

    dock._retheme()            # the dock surface is cached per theme id
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
    draw_screen(cairo.Context(surf), st)


def _library(tab="albums"):
    from capstan_widgets.data import NowPlaying
    from capstan_player_ui.model import UIState
    from capstan_player_ui.pages import SCREEN_LIBRARY

    st = UIState(np=NowPlaying(playing=True, status="Playing", title="so what (lowercase tag)",
                               artist="miles davis", album="kind of blue", position_s=10, duration_s=500))
    st.file = "x.flac"
    st.nav.screen = SCREEN_LIBRARY
    st.lib.tab = tab
    st.lib.loaded = True
    st.lib.albums = [{"title": "kind of blue", "artist": "miles davis", "letter": "K", "art": ""}]
    st.lib.artists = [{"name": "miles davis", "albums": [{}], "letter": "M"}]
    st.lib.playlists = [{"name": "late night", "count": 3, "arts": []}]
    return st


def _strings(st) -> list[str]:
    with captured() as seen:
        _draw(st)
    return seen


LOWER_LIB = ["library", "albums", "artists", "playlists", "artist", "title", "player", "sound", "search"]
SENTENCE_LIB = ["Library", "Albums", "Artists", "Playlists", "Artist", "Title", "Player", "Sound", "Search"]


class CaseHelperTests(unittest.TestCase):
    def test_sentence_keeps_acronyms_and_the_rest(self):
        from capstan_player_ui.case import sentence

        self.assertEqual(sentence("dc phase linearizer"), "DC Phase Linearizer")
        self.assertEqual(sentence("remaster DSD"), "Remaster DSD")
        self.assertEqual(sentence("DSEE ultimate"), "DSEE Ultimate")
        self.assertEqual(sentence("added to Favorites"), "Added to Favorites")
        self.assertEqual(sentence("no matches for \u201czappa\u201d"), "No matches for \u201czappa\u201d")
        self.assertEqual(sentence("usb DAC"), "USB DAC")
        self.assertEqual(sentence(""), "")

    def test_ui_is_sentence_case_in_every_theme(self):
        from capstan_player_ui.case import ui

        for toml in (LIST, PAD_TOML, TOGGLE_TOML):
            with load_toml(toml):
                self.assertEqual(ui("up next"), "Up next")


class TokenAndPhraseTests(unittest.TestCase):
    """case.TOKENS (acronyms, units, names) and case.PHRASES (sound feature
    names with brand capitals, 2026-11-29)."""

    def test_feature_names_keep_brand_capitals(self):
        from capstan_player_ui.case import PHRASES, sentence

        want = {
            "parametric eq": "Parametric EQ",
            "DSEE ultimate": "DSEE Ultimate",
            "dsee ultimate": "DSEE Ultimate",
            "phase linearizer": "Phase Linearizer",
            "dc phase linearizer": "DC Phase Linearizer",
            "vinyl processor": "Vinyl Processor",
            "dynamic normalizer": "Dynamic Normalizer",
        }
        for raw, canon in want.items():
            with self.subTest(raw=raw):
                self.assertEqual(sentence(raw), canon)
                self.assertEqual(sentence(canon), canon)              # idempotent
                self.assertEqual(sentence(raw.upper()), canon)        # any case in
        self.assertEqual({c for _, c in PHRASES}, set(want.values()))

    def test_phrases_inside_copy(self):
        from capstan_player_ui.case import brand, sentence

        self.assertEqual(sentence("DSEE ultimate on"), "DSEE Ultimate on")
        self.assertEqual(brand("The vinyl processor adds faint echo"), "The Vinyl Processor adds faint echo")
        self.assertEqual(brand("The dynamic normalizer is a live leveller"),
                         "The Dynamic Normalizer is a live leveller")
        self.assertEqual(brand("inspired by sony's dc phase linearizer"), "inspired by Sony's DC Phase Linearizer")

    def test_tokens_anywhere_with_word_boundaries(self):
        from capstan_player_ui.case import TOKENS, sentence

        cases = {
            "usb dac": "USB DAC", "eq on": "EQ on", "peq profile": "PEQ profile", "dsp on": "DSP on",
            "bt headphones": "BT headphones", "wi-fi off": "Wi-Fi off", "tidal and qobuz": "TIDAL and Qobuz",
            "mqa file": "MQA file", "flac, dsd and pcm": "FLAC, DSD and PCM", "khz": "kHz",
            "44.1 khz": "44.1 kHz", "±10 db": "±10 dB", "31 hz": "31 Hz", "bluetooth": "Bluetooth",
        }
        for raw, canon in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(sentence(raw), canon)
        # Whole words only: no token inside another word.
        for raw, canon in (("equalizer", "Equalizer"), ("debt", "Debt"), ("dcpl", "Dcpl"),
                           ("bit-perfect", "Bit-perfect"), ("subtidal", "Subtidal")):
            self.assertEqual(sentence(raw), canon)
        self.assertEqual(TOKENS["khz"], "kHz")   # a leading unit is never "KHz"

    def test_user_data_inside_copy_is_kept(self):
        from capstan_player_ui.case import sentence

        self.assertEqual(sentence("no matches for \u201ceq flac\u201d"), "No matches for \u201ceq flac\u201d")
        self.assertEqual(sentence("added to tidal eq mix"), "Added to tidal eq mix")   # a playlist name

    def test_other_themes_use_the_tables_too(self):
        from capstan_player_ui.case import ui, ui_body

        want = {"parametric eq": "Parametric EQ", "DSEE ultimate": "DSEE Ultimate",
                "vinyl processor": "Vinyl Processor", "usb dac": "USB DAC",
                "dc phase linearizer": "DC Phase Linearizer"}
        for raw, canon in want.items():
            for toml in (PAD_TOML, TOGGLE_TOML):
                with self.subTest(raw=raw), load_toml(toml):
                    self.assertEqual(ui(raw), canon)
                    self.assertEqual(ui_body("the " + raw), "the " + canon)
        with load_toml(LIST):
            self.assertEqual(ui("parametric eq"), "Parametric EQ")
            self.assertEqual(ui_body("The vinyl processor adds"), "The Vinyl Processor adds")

    def test_sound_list_rows_use_the_tables(self):
        """Every Sound-page row label in modern goes through case.sentence, so
        rows added later (PEQ, crossfeed, streaming) follow the same rules."""
        from capstan_widgets import sound
        from capstan_player_ui.soundpage import sound_page_layout

        raw = {**sound.DEFAULT_STATE, "eq": "smooth", "vinyl_available": True, "vinyl": 1, "vinyl_last": 1,
               "dsp_capabilities": list(getattr(sound, "DEFAULT_CAPABILITIES", ())) + ["vinyl"]}
        state = sound._normalize(raw)
        state["vinyl_available"] = True
        with load_toml(LIST):
            labels = {r["id"]: r["label"] for r in sound_page_layout(state)["rows"]}
        self.assertEqual(labels.get("dsee"), "DSEE Ultimate")
        self.assertEqual(labels.get("dcpl"), "Phase Linearizer")
        self.assertEqual(labels.get("vinyl"), "Vinyl Processor")
        self.assertEqual(labels.get("normalizer"), "Dynamic Normalizer")
        self.assertEqual(labels.get("eq"), "Equalizer")

    def test_phase_page_title_and_help(self):
        from capstan_player_ui import listpage
        from capstan_player_ui.phase import PHASE_DESC, PHASE_TITLE

        with load_toml(LIST):
            geo = listpage.header_geometry(PHASE_TITLE, PHASE_DESC)
        self.assertEqual(geo["title"], "DC Phase Linearizer")
        self.assertEqual(" ".join(geo["desc_lines"]), "Corrects the phase response of the DC filter")

    def test_help_sheet_title_and_body(self):
        from capstan_player_ui.pages import SCREEN_SOUND

        st = _library()
        st.nav.screen = SCREEN_SOUND
        st.help_topic = "dsee"
        with load_toml(LIST):
            seen = " | ".join(_strings(st))
        self.assertIn("DSEE Ultimate", seen)
        self.assertNotIn("DSEE ultimate", seen)
        with load_toml(PAD_TOML):
            seen = " | ".join(_strings(st))
        self.assertIn("DSEE Ultimate", seen)       # every theme: the brand capitals
        self.assertNotIn("DSEE ultimate", seen)


class LibraryScreenTests(unittest.TestCase):
    def test_list_theme_sentence_case(self):
        with load_toml(LIST):
            seen = _strings(_library())
        for s in SENTENCE_LIB:
            self.assertIn(s, seen)
        for s in LOWER_LIB:
            self.assertNotIn(s, seen)

    def test_metadata_never_recased(self):
        with load_toml(LIST):
            seen = _strings(_library())
        self.assertIn("so what (lowercase tag)", seen)   # mini player title, as tagged
        self.assertNotIn("So what (lowercase tag)", seen)
        with load_toml(LIST):
            seen = _strings(_library("playlists"))
        self.assertIn("late night", seen)                  # a playlist name is user data
        self.assertIn("3 tracks", seen)                    # counts start with the number

    def test_other_themes_sentence_case(self):
        for toml in (PAD_TOML, TOGGLE_TOML):
            with load_toml(toml):
                seen = _strings(_library())
            for s in SENTENCE_LIB:
                self.assertIn(s, seen)
            for s in LOWER_LIB:
                self.assertNotIn(s, seen)
            self.assertIn("kind of blue", seen)   # metadata as tagged

    @theme_skin   # the theme's own settings skin
    def test_shipped_themes_sentence_case(self):
        """Tokyo Night, Midnight Gold and the boxed-toggle fixture (whichever are on this box)
        draw the copy in sentence case too, keeping their own layout."""
        dirs = [d for d in theme_dirs() if (d / "theme.toml").is_file()]
        if not dirs:
            self.skipTest("no shipped themes on this box")
        for d in dirs:
            with self.subTest(theme=d.name), theme_dir(d):
                from capstan_ui import theme

                self.assertFalse(theme.list_settings())   # case no longer depends on the list skin
                seen = _strings(_library())
                for s in ("Library", "Albums", "Player", "Search"):
                    self.assertIn(s, seen)
                for s in LOWER_LIB:
                    self.assertNotIn(s, seen)

    def test_real_modern_theme(self):
        if not (MODERN / "theme.toml").is_file():
            self.skipTest("modern theme not on this box")
        with theme_dir(MODERN):
            seen = _strings(_library())
        for s in SENTENCE_LIB:
            self.assertIn(s, seen)


class PlayerScreensTests(unittest.TestCase):
    def _player(self):
        from capstan_widgets.data import NowPlaying
        from capstan_player_ui.model import UIState

        st = UIState(np=NowPlaying(playing=True, status="Playing", title="so what", artist="miles davis",
                                   album="kind of blue", position_s=10, duration_s=500, format="FLAC"))
        st.file = "x.flac"
        st.playlists = ["late night"]
        return st

    def test_sheets_queue_and_empty_states(self):
        from capstan_player_ui.model import UIState
        from capstan_player_ui.pages import OVERLAY_NEW_PLAYLIST, OVERLAY_PLAYLISTS, OVERLAY_PLUS, SCREEN_QUEUE

        cases = []
        st = self._player()
        st.nav.overlay = OVERLAY_PLUS
        cases.append((st, ["Track", "Play next", "Add to queue", "Add to playlist", "New playlist"], "so what"))
        st = self._player()
        st.nav.overlay = OVERLAY_PLAYLISTS
        cases.append((st, ["Add to playlist", "New playlist"], "late night"))
        st = self._player()
        st.nav.overlay = OVERLAY_NEW_PLAYLIST
        st.new_name = ""
        cases.append((st, ["New playlist", "Name", "Create", "Cancel"], None))
        st = self._player()
        st.nav.screen, st.queue = SCREEN_QUEUE, {"current": -1, "tracks": []}
        cases.append((st, ["Up next", "The queue is empty"], None))   # the grey line may be fitted by words
        cases.append((UIState(), ["Nothing playing", "Pick a track in the library"], None))
        for st, want, meta in cases:
            with load_toml(LIST):
                seen = _strings(st)
            for s in want:
                self.assertIn(s, seen)
            if meta:
                self.assertIn(meta, seen)
            with load_toml(PAD_TOML):
                seen = _strings(st)
            for s in want:
                self.assertIn(s, seen)
            if meta:
                self.assertIn(meta, seen)

    def test_toast(self):
        """Toasts are painted by the shared HUD (not _text): both painters pass them through ui()."""
        from capstan_player_ui.case import ui

        st = self._player()
        st.toast = "added to Favorites"
        with load_toml(LIST):
            self.assertEqual(ui(st.toast), "Added to Favorites")
        with load_toml(PAD_TOML):
            self.assertEqual(ui(st.toast), "Added to Favorites")


class SearchAndLayoutTests(unittest.TestCase):
    def test_search_hint_and_recent(self):
        from capstan_player_ui.pages import SCREEN_SEARCH

        st = _library()
        st.nav.screen = SCREEN_SEARCH
        st.search.recent = ["kind of blue"]
        with load_toml(LIST):
            seen = _strings(st)
        for s in ("Search", "Artists, albums, tracks", "Recent", "Clear"):
            self.assertIn(s, seen)
        self.assertIn("kind of blue", seen)   # a recent query is user input
        with load_toml(TOGGLE_TOML):
            seen = _strings(st)
        for s in ("Search", "Artists, albums, tracks", "Recent", "Clear"):
            self.assertIn(s, seen)
        self.assertIn("kind of blue", seen)

    def test_sort_hit_rects_match_the_drawn_labels(self):
        from capstan_player_ui import render_library as RL
        from capstan_player_ui.render import SEMI, _width

        with load_toml(LIST):
            rects = dict(RL.sort_control_rects())
            self.assertAlmostEqual(rects["title"][2], _width("Title", RL.T.body, SEMI))
        with load_toml(PAD_TOML):
            rects = dict(RL.sort_control_rects())
            self.assertAlmostEqual(rects["title"][2], _width("Title", RL.T.body, SEMI))


if __name__ == "__main__":
    unittest.main()
