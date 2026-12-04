"""20261115g: search screen, empty states, album grid sort (capstan-player-ui)."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from capstan_library.browser import sort_albums, sort_letter, sort_name
from capstan_player import libraryops, mpris
from capstan_ui import __version__, osk
from capstan_player_ui import empty as E, prefs
from capstan_player_ui.gestures import Controller
from capstan_player_ui.library import first_index
from capstan_player_ui.model import UIState
from capstan_player_ui.pages import KNOWN_VIEWS, SCREEN_ALBUM, SCREEN_ARTIST, SCREEN_LIBRARY, SCREEN_SEARCH, route_view
from capstan_player_ui.search import SECTION_LIMIT, fold, highlight, match, run, visible

from testsupport.libctl import center, draw, make_index
from testsupport.search import TRACKS, SearchApi, ARTISTS, ALBUMS, Env  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "capstan-widgets" / "capstan_player_ui"
OSK_PY = ROOT / "capstan-ui" / "capstan_ui" / "osk.py"


class MatchTests(unittest.TestCase):
    def test_case_and_accent_insensitive(self):
        self.assertIsNotNone(match("EVALIANA", "Evalíana Torvine"))
        self.assertIsNotNone(match("cancao", "Canção sem chave"))
        self.assertIsNotNone(match("luina", "Luína Sorval"))
        self.assertEqual(fold("Ação’s"), "acao's")

    def test_tiers(self):
        self.assertEqual(match("so wa", "So Warm")[0], 0)
        self.assertEqual(match("belfries", "The Belfries")[0], 0)    # leading "The " ignored
        self.assertEqual(match("blue", "Kiln Of Blue")[0], 1)       # word start
        self.assertEqual(match("lues", "Ash Blues")[0], 2)          # inside a word
        self.assertEqual(match("mirel blue", "Kiln Of Blue", ("Mirel Davanzo",))[0], 3)
        self.assertIsNone(match("ue", "Kiln Of Blue"))              # short words only at a word start
        self.assertIsNone(match("quokka", "Kiln Of Blue", ("Mirel Davanzo",)))

    def test_highlight_maps_back_to_original_characters(self):
        text = "Evalíana Torvine"
        self.assertEqual(highlight("evaliana", text), [(0, 8)])
        self.assertEqual(highlight("tor eval", text), [(0, 4), (9, 12)])
        self.assertEqual(highlight("", text), [])

    def test_grouped_ranked_and_limited(self):
        res = run("blue", ARTISTS, ALBUMS, TRACKS)
        self.assertEqual([h["label"] for h in res["albums"]], ["Blue & Wistful", "Kiln Of Blue"])
        self.assertEqual(res["artists"], [])
        self.assertEqual(res["tracks"][0]["label"], "Blue in Grey")
        groups = visible(res)
        self.assertEqual([g[0] for g in groups], ["albums", "tracks"])  # empty sections left out
        tracks = dict((g[0], g) for g in groups)["tracks"]
        self.assertEqual(len(tracks[1]), SECTION_LIMIT)
        self.assertGreater(tracks[2], SECTION_LIMIT)
        full = visible(res, "tracks")
        self.assertEqual(len(full), 1)
        self.assertEqual(len(full[0][1]), full[0][2])

    def test_secondary_fields(self):
        res = run("torvine", ARTISTS, ALBUMS, TRACKS)
        self.assertEqual([h["label"] for h in res["artists"]], ["Evalíana Torvine"])
        self.assertEqual([h["label"] for h in res["albums"]], ["Miss Clover"])
        self.assertEqual([h["label"] for h in res["tracks"]], ["Black Whistle"])


class SortTests(unittest.TestCase):
    def test_sort_name_ignores_leading_the(self):
        self.assertEqual(sort_name("The Belfries"), "belfries")
        self.assertEqual(sort_name("THE Belfries"), "belfries")
        self.assertEqual(sort_name("the glen in the outer ring"), "glen in the outer ring")
        self.assertEqual(sort_name("The"), "the")  # only "The" keeps it
        self.assertEqual(sort_name("Theater"), "theater")  # not a leading "The "
        self.assertEqual(sort_letter("The Glen In The Outer Ring"), "G")
        self.assertEqual(sort_letter("The Belfries"), "B")
        self.assertEqual(sort_letter("Émilie"), "E")
        self.assertEqual(sort_letter("7 de Junho"), "#")
        self.assertEqual(sort_letter("99 Lanterns"), "#")

    def test_artist_then_year_then_title(self):
        out = sort_albums(ALBUMS, "artist")
        self.assertEqual([a["title"] for a in out][:6], [
            "7 de Junho",                                 # A colina não
            "The Belfries 1962 – 1966 (2023 Edition)",     # Belfries under B; both 1973, then title
            "The Belfries 1967 – 1970 (2023 Edition)",
            "The Glen In The Outer Ring",                 # Dalia Krenn
            "Miss Clover",                                # Evalíana Torvine
            "Blue & Wistful",                         # Ira Quenby
        ])
        mor = [a["title"] for a in out if a["artist"] == "Morvella"]
        self.assertEqual(mor, ["Big Cove", "Charvelo"])   # 1998 before 2002
        self.assertEqual([a["letter"] for a in out][:2], ["A", "B"])

    def test_title_sort_and_rail_follow(self):
        out = sort_albums(ALBUMS, "title")
        titles = [a["title"] for a in out]
        self.assertEqual(titles[0], "The Belfries 1962 – 1966 (2023 Edition)")  # B, "The " ignored
        self.assertEqual(titles[-1], "7 de Junho")                              # "#" after Z
        self.assertEqual(out[-1]["letter"], "#")
        g = first_index(out, "G")
        self.assertEqual(out[g]["title"], "The Glen In The Outer Ring")
        self.assertEqual(out[first_index(out, "K")]["title"], "Kiln Of Blue")


    def test_title_sort_is_title_then_artist_and_hash_after_z(self):
        # Same folded title: artist breaks the tie; digits stay after Z.
        tied = [
            {"artist": "Zebra Band", "title": "Atlas", "year": "2001"},
            {"artist": "Alpha", "title": "Atlas", "year": "1990"},
            {"artist": "Numeral", "title": "12 Bars", "year": "2010"},
        ]
        out = sort_albums(tied, "title")
        self.assertEqual([(a["artist"], a["title"]) for a in out], [
            ("Alpha", "Atlas"),
            ("Zebra Band", "Atlas"),
            ("Numeral", "12 Bars"),
        ])
        self.assertEqual([a["letter"] for a in out], ["A", "A", "#"])


class PrefsTests(Env, unittest.TestCase):
    def test_album_sort_persists_under_state_dir(self):
        self.assertEqual(prefs.load_album_sort(), "title")  # default
        prefs.save_album_sort("artist")
        self.assertEqual(prefs.load_album_sort(), "artist")  # an existing preference wins
        f = Path(os.environ["CAPSTAN_STATE_DIR"]) / prefs.LIBRARY_FILE
        self.assertEqual(json.loads(f.read_text())["album_sort"], "artist")
        prefs.save_album_sort("title")
        self.assertEqual(prefs.load_album_sort(), "title")
        with self.assertRaises(ValueError):
            prefs.save_album_sort("year")

    def test_default_location_is_local_state_capstan(self):
        os.environ.pop("CAPSTAN_STATE_DIR")
        os.environ.pop("XDG_STATE_HOME", None)
        self.assertEqual(prefs.state_dir(), Path.home() / ".local" / "state" / "capstan")

    def test_recent_keeps_five_newest_first_deduped(self):
        r = []
        for q in ("pixies", "kiln of blue", "Pinxes", "a", "b", "c", "d"):
            r = prefs.push_recent(r, q)
        self.assertEqual(r, ["d", "c", "b", "a", "Pinxes"])
        self.assertEqual(prefs.push_recent(r, "   "), r)
        prefs.save_recent(r)
        self.assertEqual(prefs.load_recent(), r)


class OskTests(Env, unittest.TestCase):
    def test_show_then_hide(self):
        self.assertTrue(osk.show())
        self.assertTrue(osk.hide())
        self.assertEqual(self.osk_calls(2), ["show", "hide"])

    def test_hide_without_show_does_nothing_and_missing_is_fine(self):
        self.assertFalse(osk.hide())
        os.environ["CAPSTAN_OSK"] = ""
        self.assertFalse(osk.show())
        os.environ["CAPSTAN_OSK"] = str(Path(self.td.name) / "missing")
        self.assertFalse(osk.show())
        self.assertEqual(self.osk_calls(), [])

    def test_never_started_hidden_or_autostarted(self):
        src = OSK_PY.read_text(encoding="utf-8")
        self.assertNotIn('"start"', src)
        self.assertNotIn('"toggle"', src)


class ControllerSearchTests(Env, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.st = UIState()
        self.api = SearchApi()
        self.toasts = []
        self.ctl = Controller(self.st, self.api, on_close=lambda: None, toast=self.toasts.append)
        self.st.nav.open_view("library")
        self.ctl.load_library(force=True)

    def tap(self, rid):
        draw(self.st)
        x, y = center(self.st, rid)
        self.ctl.press(x, y)
        return self.ctl.release(x, y)

    def type(self, text):
        for ch in text:
            self.ctl.key("space" if ch == " " else ch)

    def no_playback(self):
        bad = [c for c in self.api.calls if c[0] in ("play_album", "play_playlist", "play_pause")]
        self.assertEqual(bad, [])


    def test_open_search_sets_focus_and_shows_osk(self):
        """Focus is set on open; capstan-osk show is called even if already focused."""
        calls = []
        import capstan_ui.osk as osk
        orig = osk.show
        osk.show = lambda: calls.append("show") or True
        try:
            self.st.search.focused = False
            self.ctl.open_search()
            self.assertTrue(self.st.search.focused)
            self.assertGreaterEqual(calls.count("show"), 1)
            n = len(calls)
            self.ctl.search_focus(True)  # already focused: still re-shows
            self.assertGreater(len(calls), n)
        finally:
            osk.show = orig

    def test_header_icon_opens_search_with_keyboard(self):
        self.assertEqual(self.tap("search"), "search")
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertTrue(self.st.search.focused)
        self.assertEqual(self.osk_calls(1), ["show"])
        self.assertIn(("library_tracks",), self.api.calls)
        self.assertEqual(self.tap("title"), "search-blur")  # first back hides the keyboard
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertFalse(self.st.search.focused)
        self.assertEqual(self.osk_calls(2), ["show", "hide"])
        self.assertEqual(self.tap("title"), "screen")  # second back leaves search
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)

    def test_open_view_search_backs_to_library(self):
        self.assertEqual(route_view("search"), SCREEN_SEARCH)
        self.assertIn("search", KNOWN_VIEWS)
        self.assertIn("search", mpris.OPEN_VIEWS)
        self.assertIn("search", mpris.IMPLEMENTED_VIEWS)
        self.assertTrue(self.st.nav.open_view("search"))
        self.ctl.open_search(push=False)
        self.assertTrue(self.st.search.focused)
        self.assertEqual(self.ctl.lib_back(), "search-blur")
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertFalse(self.st.search.focused)
        self.assertEqual(self.st.search.query, "")
        self.ctl.lib_back()
        self.assertEqual(self.st.nav.screen, SCREEN_LIBRARY)

    def test_typing_space_never_plays(self):
        self.tap("search")
        self.type("so warm")
        self.assertEqual(self.st.search.query, "so warm")
        self.ctl.key("BackSpace")
        self.assertEqual(self.st.search.query, "so war")
        self.type("t")
        self.no_playback()

    def test_track_hit_opens_album_highlighted_without_playing(self):
        self.tap("search")
        self.type("blue in")
        draw(self.st)
        rid = next(r for r, _ in self.st.lib.hits if r.startswith("s-track:"))
        self.assertEqual(self.tap(rid), "album")
        self.assertEqual(self.st.nav.screen, SCREEN_ALBUM)
        self.assertEqual(self.st.lib.album["title"], "Kiln Of Blue")
        self.assertEqual(self.st.lib.album["highlight"], "/m/Mirel Davanzo/Kiln Of Blue/03 - Blue in Grey.flac")
        draw(self.st)  # highlighted row drawn, scroll request consumed
        self.assertNotIn("scroll_to_highlight", self.st.lib.album)
        self.no_playback()
        self.assertEqual(prefs.load_recent(), ["blue in"])  # a picked result keeps the query
        self.assertFalse(self.st.search.focused)
        self.ctl.lib_back()
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertFalse(self.st.search.focused)  # coming back does not pop the keyboard

    def test_artist_and_album_hits(self):
        self.tap("search")
        self.type("morve")
        draw(self.st)
        rid = next(r for r, _ in self.st.lib.hits if r.startswith("s-artist:"))
        self.assertEqual(self.tap(rid), "artist")
        self.assertEqual(self.st.nav.screen, SCREEN_ARTIST)
        self.assertEqual(self.api.calls[-1], ("artist", "Morvella"))
        self.ctl.lib_back()
        rid = next(r for r, _ in self.st.lib.hits if r.startswith("s-album:"))
        self.assertEqual(self.tap(rid), "album")
        self.no_playback()

    def test_show_all_then_back_collapses(self):
        self.tap("search")
        self.type("blue")
        self.ctl.key("Return")  # keyboard away: the whole result list is in view
        self.assertEqual(self.tap("show-all:tracks"), "show-all")
        self.assertEqual(self.st.search.expanded, "tracks")
        draw(self.st)
        n = sum(1 for r, _ in self.st.lib.hits if r.startswith("s-track:"))
        self.assertGreater(n, SECTION_LIMIT)
        self.assertEqual(self.ctl.lib_back(), "search")
        self.assertEqual(self.st.search.expanded, "")
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)

    def test_recent_rows(self):
        prefs.save_recent(["pixies", "fast car"])
        self.tap("search")
        self.assertEqual(self.tap("recent:1"), "recent")
        self.assertEqual(self.st.search.query, "fast car")
        self.tap("search-clear")
        self.assertEqual(self.st.search.query, "")
        self.assertEqual(self.tap("recent-clear"), "recent-clear")
        self.assertEqual(prefs.load_recent(), [])

    def test_return_commits_and_hides_keyboard(self):
        self.tap("search")
        self.type("kind")
        self.ctl.key("Return")
        self.assertFalse(self.st.search.focused)
        self.assertEqual(prefs.load_recent(), ["kind"])
        self.assertEqual(self.osk_calls(2), ["show", "hide"])

    def test_escape_and_right_swipe_blur_before_leaving(self):
        """Escape / back / right-swipe hide the keyboard first, keep the query."""
        self.tap("search")
        self.type("blue")
        self.assertTrue(self.st.search.focused)
        self.assertEqual(self.ctl.key("Escape"), "search-blur")
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertFalse(self.st.search.focused)
        self.assertEqual(self.st.search.query, "blue")
        self.assertEqual(self.osk_calls(2), ["show", "hide"])
        self.ctl.search_focus(True)
        self.assertEqual(self.ctl.lib_swipe("right"), "search-blur")
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)
        self.assertEqual(self.st.search.query, "blue")
        left = self.ctl.lib_back()
        self.assertNotEqual(left, "search-blur")
        self.assertNotEqual(self.st.nav.screen, SCREEN_SEARCH)

    def test_search_clear_keeps_keyboard(self):
        self.tap("search")
        self.type("blue")
        self.assertEqual(self.tap("search-clear"), "search-clear")
        self.assertEqual(self.st.search.query, "")
        self.assertTrue(self.st.search.focused)
        self.assertEqual(self.st.nav.screen, SCREEN_SEARCH)

    def test_sort_control_persists_and_rail_follows(self):
        self.assertEqual(self.st.lib.sort, "title")  # default
        self.assertEqual(self.st.lib.albums[0]["title"], "The Belfries 1962 – 1966 (2023 Edition)")
        self.assertIn("G", self.st.lib.letters_present())
        self.assertEqual(self.tap("sort:artist"), "sort")
        self.assertEqual(prefs.load_album_sort(), "artist")
        self.assertEqual(self.st.lib.albums[0]["artist"], "A colina não")
        st2 = UIState()
        ctl2 = Controller(st2, SearchApi())
        ctl2.load_library()
        self.assertEqual(st2.lib.sort, "artist")  # a saved preference survives a restart
        self.tap("sort:title")
        self.assertEqual(self.st.lib.albums[0]["title"], "The Belfries 1962 – 1966 (2023 Edition)")

    def test_artists_tab_ignores_leading_the(self):
        names = [a["name"] for a in self.st.lib.artists]
        self.assertLess(names.index("The Belfries"), names.index("Dalia Krenn"))


class RenderTests(Env, unittest.TestCase):
    def setUp(self):
        super().setUp()
        os.environ["CAPSTAN_OSK"] = ""

    def state(self, query="", focused=False, expanded=""):
        st = UIState()
        ctl = Controller(st, SearchApi())
        st.nav.open_view("search")
        ctl.load_library()
        ctl.load_search()
        st.search.query, st.search.focused, st.search.expanded = query, focused, expanded
        return st

    def test_search_screens_render(self):
        for args in (("",), ("", True), ("blue",), ("blue", False, "tracks"), ("quokka",), ("so", True)):
            st = self.state(*args)
            draw(st)
            rids = [r for r, _ in st.lib.hits]
            self.assertIn("search-field", rids)
            if args[0] == "quokka":
                self.assertFalse([r for r in rids if r.startswith("s-")])
            if len(args) > 1 and args[1]:
                self.assertNotIn("mini", rids)  # keyboard covers the mini player
                from capstan_player_ui import layout as L
                bottom = max(y + h for r, (x, y, w, h) in st.lib.hits if r.startswith("s-")) if args[0] else 0
                self.assertLessEqual(bottom, L.H - L.osk_design_h() + 1)

    def test_highlight_markup_is_gold_without_underline(self):
        import cairo
        from unittest import mock

        from gi.repository import Pango

        from capstan_player_ui import render_search as RS
        lays = []
        real = RS._layout

        def spy(*a, **kw):
            lays.append(real(*a, **kw))
            return lays[-1]

        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 60))
        with mock.patch.object(RS, "_layout", spy):
            RS.marked(cr, 0, 0, "Kiln Of Blue", "blue", 24, (1.0, 1.0, 1.0))
        attrs = {a.klass.type: a for a in lays[0].get_attributes().get_attributes()}
        fg = attrs[Pango.AttrType.FOREGROUND]
        self.assertEqual((fg.start_index, fg.end_index), (8, 12))   # just "Blue"
        c = fg.as_color().color
        self.assertEqual("#%02x%02x%02x" % (c.red >> 8, c.green >> 8, c.blue >> 8), RS.to_hex(RS.GOLD_TEXT))
        self.assertEqual(attrs[Pango.AttrType.UNDERLINE].as_int().value, int(Pango.Underline.NONE))

    def test_sort_control_and_titles(self):
        from capstan_player_ui.pages import SCREEN_TITLES
        self.assertEqual(SCREEN_TITLES[SCREEN_SEARCH], "search")
        self.assertEqual(SCREEN_TITLES[SCREEN_LIBRARY], "library")
        st = self.state()
        st.nav.screen = SCREEN_LIBRARY
        draw(st)
        rids = [r for r, _ in st.lib.hits]
        self.assertIn("sort:artist", rids)
        self.assertIn("sort:title", rids)
        self.assertIn("search", rids)
        st.lib.tab = "artists"
        draw(st)
        self.assertNotIn("sort:artist", [r for r, _ in st.lib.hits])  # albums tab only

    def test_empty_states_render(self):
        from capstan_player_ui.pages import SCREEN_PLAYLIST, SCREEN_QUEUE
        st = UIState()
        st.nav.open_view("library")
        st.lib.loaded, st.lib.available = True, False
        draw(st)
        st.lib.available = True
        for tab in ("albums", "artists", "playlists"):
            st.lib.tab = tab
            draw(st)
        st.nav.screen = SCREEN_PLAYLIST
        st.lib.playlist = {"name": "Road Trip", "tracks": []}
        draw(st)
        st.nav.screen = SCREEN_QUEUE
        draw(st)
        st = UIState()
        for page in ("cover", "bio", "album", "tracks"):
            st.nav.page = page
            draw(st)
        st.np.title, st.file = "Out of an Acorn Cup", "x.flac"
        st.nav.page = "cover"
        draw(st)  # no cover art: themed placeholder, no text


class PrefWinsTests(Env, unittest.TestCase):
    def test_existing_library_ui_pref_wins_over_default(self):
        prefs.save_album_sort("artist")
        st = UIState()
        Controller(st, SearchApi()).load_library()
        self.assertEqual(st.lib.sort, "artist")
        self.assertEqual(st.lib.albums[0]["artist"], "A colina não")


class PlaceholderTests(unittest.TestCase):
    """Missing covers use the theme icon, or the quiet outline if none."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "HOME")}
        os.environ["HOME"] = self.td.name

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        from capstan_ui import theme
        from capstan_player_ui import render_library as rl
        theme.reload()
        rl._ICON_CACHE.clear()
        self.td.cleanup()

    def _theme(self, with_icon: bool, color=(0.85, 0.15, 0.1, 1.0)):
        import shutil
        import cairo
        dest = Path(self.td.name) / ("with-icon" if with_icon else "no-icon")
        shutil.copytree(ROOT / "tests" / "fixtures" / "themes" / "midnight-gold", dest)
        if with_icon:
            icons = dest / "icons"
            icons.mkdir()
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
            cr = cairo.Context(surf)
            cr.set_source_rgba(*color)
            cr.rectangle(8, 8, 48, 48)
            cr.fill()
            surf.write_to_png(str(icons / "album.png"))
            surf.write_to_png(str(icons / "artist.png"))
        os.environ["CAPSTAN_THEME_DIR"] = str(dest)
        os.environ["CAPSTAN_THEMES_DIR"] = str(dest.parent)
        from capstan_ui import theme
        from capstan_player_ui import render_library as rl
        from capstan_ui import style, icons
        theme.reload()
        style.retheme()
        icons.clear_cache()
        rl._ICON_CACHE.clear()
        return dest

    def _paint(self, kind="album", size=160, fn=None):
        import cairo
        from capstan_player_ui.render_library import placeholder, draw_glyph, DIM
        from capstan_ui.style import set_source, FULL_BG
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surf)
        if fn == "glyph":
            set_source(cr, FULL_BG)
            cr.rectangle(0, 0, size, size)
            cr.fill()
            draw_glyph(cr, kind, size / 2, size / 2, max(14.0, size * 0.34), DIM)
        else:
            placeholder(cr, 0, 0, size, kind)
        return surf

    def test_uses_theme_icon_when_present(self):
        from capstan_player_ui.render_library import theme_icon
        from capstan_ui.style import MUTED, rgb
        self._theme(True)
        self.assertTrue(theme_icon("album").endswith("album.png"))
        self.assertTrue(theme_icon("artist").endswith("artist.png"))
        icon = self._paint("album")
        # Recoloured to the muted token, not the baked red fill of the fixture PNG.
        # Sample the centre; the icon is drawn at 42% of the tile.
        buf = memoryview(icon.get_data())
        stride, size = icon.get_stride(), icon.get_width()
        cx = cy = size // 2
        # cairo ARGB32 on little-endian is BGRA in memory
        b, g, r, a = buf[cy * stride + cx * 4: cy * stride + cx * 4 + 4]
        self.assertGreater(a, 200)
        dr, dg, db = rgb(MUTED)
        self.assertLess(abs(r - int(round(dr * 255))), 20)
        self.assertLess(abs(g - int(round(dg * 255))), 20)
        self.assertLess(abs(b - int(round(db * 255))), 20)
        self.assertFalse(r > 150 and g < 80, "baked red must not leak through the mask")

    def test_falls_back_to_quiet_outline_when_theme_has_no_icon(self):
        import cairo
        self._theme(False)
        # import after _theme: DIM and FULL_BG are rebound by retheme
        from capstan_player_ui.render_library import theme_icon, DIM
        from capstan_ui import icons as theme_icons
        from capstan_ui.style import set_source
        self.assertEqual(theme_icon("album"), "")
        self.assertEqual(theme_icon("artist"), "")
        size = 160
        from capstan_ui import look
        for kind in ("album", "artist"):
            # every theme is frameless (0.8.0 layout template): a softly filled tile
            exp = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
            cr = cairo.Context(exp)
            set_source(cr, look.group_fill())
            cr.rectangle(0, 0, size, size)
            cr.fill()
            theme_icons.draw_fallback(cr, kind, size / 2, size / 2, max(16.0, size * 0.26), DIM)
            self.assertEqual(bytes(self._paint(kind, size).get_data()), bytes(exp.get_data()), kind)


class CopyAndRulesTests(unittest.TestCase):
    def test_copy_is_short_lowercase_and_calm(self):
        for text in E.ALL_COPY:
            self.assertNotIn("...", text)
            self.assertNotIn("…", text)
            self.assertNotRegex(text.lower(), r"\bsongs?\b")
            self.assertNotRegex(text, r"[!]")
            stripped = text.replace("Music/Library", "")
            self.assertEqual(stripped, stripped.lower(), text)
            self.assertLessEqual(len(text), 60, text)
        self.assertEqual(E.no_matches("  mirel   x "), "no matches for \u201cmirel x\u201d")

    def test_version(self):
        self.assertEqual(__version__, "0.7.0")

    def test_new_code_never_plays_or_touches_audio(self):
        """Code (not docstrings) in the new modules: no playback, volume, mixer,
        audio-route or capstan-sys calls."""
        import ast

        bad = re.compile(r"play_pause|play_album|play_playlist|^play$|^pause$|^stop$|setvol|amixer|"
                         r"capstan-audio-route|capstan-sys|/proc/|alsa|mixer|volume", re.IGNORECASE)
        for name in ("search.py", "render_search.py", "prefs.py", "osk.py", "empty.py"):
            path = OSK_PY if name == "osk.py" else (UI / name)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docs = {id(n.body[0].value) for n in ast.walk(tree)
                    if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                    and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                    if name == "osk.py" and node.value == "stop":
                        continue   # `capstan-osk stop` ends wvkbd (palette restart), not playback
                    self.assertIsNone(bad.search(node.value), f"{name}: {node.value!r}")
                elif isinstance(node, ast.Attribute):
                    self.assertIsNone(bad.search(node.attr), f"{name}: .{node.attr}")
                elif isinstance(node, ast.Name):
                    self.assertIsNone(bad.search(node.id), f"{name}: {node.id}")


class LibraryOpsZTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.idx = make_index(Path(self.td.name))

    def tearDown(self):
        self.idx.close()
        self.td.cleanup()

    def test_library_tracks_for_search(self):
        rows = libraryops.library_tracks(self.idx, "/music")["tracks"]
        so = next(t for t in rows if t["title"] == "So Warm")
        self.assertEqual(so["album_artist"], "Mirel Davanzo")
        self.assertEqual(so["file"], "Mirel Davanzo/Kiln Of Blue/01 - So Warm.flac")
        self.assertEqual(len(rows), 6)

    def test_service_exports_get_library_tracks(self):
        self.assertTrue(hasattr(mpris, "OPEN_VIEWS"))
        self.assertTrue(callable(getattr(mpris.CapstanInterface, "GetLibraryTracks", None)))


if __name__ == "__main__":
    unittest.main()
