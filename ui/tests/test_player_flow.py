"""Full-screen player flow ([layout] player_navbar = false, set by 'modern').

The now-playing view hides the dock and uses the full height; a swipe down
(not from the quick-settings pull zone) or the chevron opens the playing
album's page with the dock and mini bar; the mini bar (tap or swipe up)
and the dock's player tab bring the full player back. Themes without the
key keep the dock on the player. [capstan] mini_margin widens the mini bar.
"""
from __future__ import annotations

import os
import tempfile
import textwrap
import unittest
from pathlib import Path

import cairo
from capstan_player_ui import layout as L
from capstan_ui import style, theme
from capstan_player_ui.gestures import Controller
from capstan_player_ui.model import UIState
from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_EQ, SCREEN_LIBRARY, SCREEN_PLAYER, SCREEN_SOUND
from testsupport.paths import dev_themes_dir  # noqa: E402

THEMES = dev_themes_dir()

MANIFEST = textwrap.dedent('''
    [theme]
    id = "flowtest"
    name = "Flow Test"

    [layout]
    home = false
    player_navbar = false

    [capstan]
    mini_margin = 8

    [look]
    frames = false
    player = "stage"
''')
COLORS = 'background = "#000000"\nforeground = "#f2f2f2"\naccent = "#c39f64"\n'


class FakeApi:
    def __init__(self, album=True):
        self.calls: list[tuple] = []
        self._album = album

    def album(self, artist, title):
        self.calls.append(("album", artist, title))
        if not self._album:
            return None
        return {"artist": artist, "title": title, "art": "", "notes": {},
                "tracks_list": [{"title": "So Warm", "file": "a.flac", "path": "/m/a.flac",
                                 "playable": True, "duration_s": 1}]}

    def library_albums(self):
        return {"sort": "artist", "albums": [{"artist": "Mirel Davanzo", "title": "Kiln Of Blue", "letter": "M", "art": ""}]}

    def library_artists(self):
        return {"artists": []}

    def playlists(self):
        return []

    def get_queue(self):
        return {"current": 0, "tracks": []}

    def play_pause(self):
        self.calls.append(("play_pause",))


def draw(st):
    from capstan_player_ui.render import draw_screen

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
    draw_screen(cairo.Context(surf), st)
    return surf


def lit_in(surf, rect, threshold=60) -> int:
    surf.flush()
    w, stride = surf.get_width(), surf.get_stride()
    data = bytes(surf.get_data())
    x0, y0, rw, rh = (int(v) for v in rect)
    n = 0
    for y in range(max(0, y0), min(surf.get_height(), y0 + rh)):
        row = data[y * stride:(y + 1) * stride]
        for x in range(max(0, x0), min(w, x0 + rw)):
            if max(row[4 * x:4 * x + 3]) > threshold:
                n += 1
    return n


class _Env(unittest.TestCase):
    manifest = MANIFEST

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        tdir = base / "flowtest"
        tdir.mkdir()
        (tdir / "theme.toml").write_text(self.manifest, encoding="utf-8")
        (tdir / "colors.toml").write_text(COLORS, encoding="utf-8")
        keys = ("HOME", "CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEME_CACHE",
                "CAPSTAN_AUDIO_STATUS", "CAPSTAN_SOUND")
        self._old = {k: os.environ.get(k) for k in keys}
        (base / "home").mkdir()
        os.environ["HOME"] = str(base / "home")
        os.environ["CAPSTAN_THEME_DIR"] = str(tdir)
        os.environ["CAPSTAN_THEME_CACHE"] = "off"
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(base / "audio.json")
        os.environ["CAPSTAN_SOUND"] = str(base / "sound.json")
        os.environ.pop("CAPSTAN_THEME_MODE", None)
        style.retheme(theme.reload())
        self.st = UIState()
        self.st.np.title, self.st.np.artist, self.st.np.album = "So Warm", "Mirel Davanzo", "Kiln Of Blue"
        self.st.np.status = "Playing"
        self.st.file = "a.flac"
        self.api = FakeApi()
        self.closed = []
        self.ctl = Controller(self.st, self.api, on_close=lambda: self.closed.append(1),
                              toast=lambda m: None)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()
        style.retheme(theme.reload())

    def swipe(self, x0, y0, x1, y1):
        """A real-time swipe: 5 moves 16 ms apart, then the sheet settles."""
        now = [0.0]
        self.ctl.clock = lambda: now[0]
        self.ctl.press(x0, y0)
        for i in range(1, 6):
            now[0] += 0.016
            self.ctl.move(x0 + (x1 - x0) * i / 5, y0 + (y1 - y0) * i / 5)
        result = self.ctl.release(x1, y1)
        if result == "sheet":
            for _ in range(40):
                now[0] += 0.016
                self.ctl.advance(now[0])
            result = self.ctl.pop_sheet_done() or result
        return result


class FullScreenPlayerTests(_Env):
    def test_geometry_follows_the_theme(self):
        self.assertFalse(L.PLAYER_NAVBAR)
        # The stack runs below the dock's top edge, above the home indicator.
        self.assertGreater(L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3], L.DOCK[1])
        self.assertLessEqual(L.PLAYER_BOTTOM, L.H - L.EDGE_BAND)
        self.assertGreater(L.TRANSPORT_Y, L.DOCK[1] - 120)
        # Mini bar: 8 px from each edge.
        x, _y, w, _h = L.MINI
        self.assertEqual(x, 8.0)
        self.assertEqual(x + w, L.W - 8.0)

    def test_navbar_hidden_on_player_only(self):
        st = self.st
        st.nav.screen = SCREEN_PLAYER
        self.assertFalse(L.dock_visible(st))
        ids = [rid for rid, _r in L.hit_regions(st)]
        self.assertFalse(any(r.startswith("dock:") for r in ids))
        self.assertIn("player-down", ids)
        for screen in (SCREEN_ALBUM, SCREEN_LIBRARY, SCREEN_SOUND, SCREEN_EQ):
            st.nav.screen = screen
            self.assertTrue(L.dock_visible(st), screen)

    def test_player_frame_has_no_dock_pixels(self):
        st = self.st
        st.nav.screen = SCREEN_PLAYER
        surf = draw(st)
        top, bottom = L.dock_ink_band()
        top = max(top, L.TRANSPORT_Y + L.PLAY_R + 4)
        self.assertEqual(lit_in(surf, (0, top, L.W, bottom - top)), 0)
        self.assertEqual(lit_in(surf, (0, L.DOCK[1] - 1, 30, 4), 30), 0)  # no divider
        # The chevron is drawn.
        self.assertGreater(lit_in(surf, L.PLAYER_DOWN), 0)
        st.nav.screen = SCREEN_LIBRARY
        surf = draw(st)
        self.assertGreater(lit_in(surf, (0, L.DOCK[1], L.W, L.DOCK[3])), 0)

    def test_dock_press_on_player_is_not_a_tab(self):
        self.st.nav.screen = SCREEN_PLAYER
        tx, ty, tw, th = dict(L.dock_tab_rects())["sound"]
        self.ctl.press(tx + tw / 2, ty + th / 2)
        self.assertNotEqual(self.ctl.release(tx + tw / 2, ty + th / 2), "dock")
        self.assertEqual(self.st.nav.screen, SCREEN_PLAYER)

    def test_swipe_down_opens_album_page(self):
        st = self.st
        st.nav.open_view("player")
        self.assertEqual(self.swipe(360, 500, 360, 800), "album")
        self.assertEqual(st.nav.screen, SCREEN_ALBUM)
        self.assertEqual(st.nav.stack, [SCREEN_LIBRARY])
        self.assertEqual(st.lib.album["title"], "Kiln Of Blue")
        self.assertIn(("album", "Mirel Davanzo", "Kiln Of Blue"), self.api.calls)
        self.assertTrue(L.dock_visible(st))
        self.assertEqual(self.closed, [])
        # The album page draws the mini bar above the dock.
        draw(st)
        self.assertIn("mini", [rid for rid, _r in st.lib.hits])
        # Back goes to the (loaded) library.
        self.assertEqual(self.ctl.key("Escape"), "screen")
        self.assertEqual(st.nav.screen, SCREEN_LIBRARY)
        self.assertTrue(st.lib.loaded)

    def test_chevron_tap_opens_album_page(self):
        st = self.st
        st.nav.open_view("player")
        x, y, w, h = L.PLAYER_DOWN
        self.ctl.press(x + w / 2, y + h / 2)
        self.assertEqual(self.ctl.release(x + w / 2, y + h / 2), "album")
        self.assertEqual(st.nav.screen, SCREEN_ALBUM)

    def test_quick_settings_zone_is_excluded(self):
        st = self.st
        st.nav.open_view("player")
        for y0 in (5.0, 27.0, L.PLAYER_PULL_TOP - 1):
            self.assertEqual(self.swipe(360, y0, 360, y0 + 400), "", y0)
            self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        self.assertGreaterEqual(L.PLAYER_PULL_TOP, L.EDGE_BAND)
        self.assertEqual(self.swipe(360, L.PLAYER_PULL_TOP + 1, 360, L.PLAYER_PULL_TOP + 400), "album")

    def test_horizontal_swipes_still_change_pages(self):
        st = self.st
        st.nav.open_view("player")
        self.assertEqual(self.swipe(500, 500, 200, 500), "page")
        self.assertEqual(st.nav.page, "bio")
        self.assertEqual(self.swipe(200, 500, 500, 500), "page")
        self.assertEqual(st.nav.page, "cover")
        self.assertEqual(self.swipe(200, 500, 500, 500), "page")  # wraps to the last page
        self.assertNotEqual(st.nav.page, "cover")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)

    def test_mini_bar_tap_and_swipe_up_return_to_player(self):
        st = self.st
        st.nav.open_view("player")
        self.swipe(360, 500, 360, 800)
        draw(st)
        mx, my, mw, mh = dict(st.lib.hits)["mini"]
        cx, cy = mx + mw / 3, my + mh / 2
        self.ctl.press(cx, cy)
        self.assertEqual(self.ctl.release(cx, cy), "player")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        # Down again lands on the same album page (the stack does not grow).
        self.assertEqual(self.swipe(360, 500, 360, 800), "album")
        self.assertEqual(st.nav.screen, SCREEN_ALBUM)
        self.assertEqual(st.nav.stack, [SCREEN_LIBRARY])
        draw(st)
        self.assertEqual(self.swipe(cx, cy, cx, cy - 300), "player")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        self.assertEqual(st.nav.stack, [SCREEN_LIBRARY, SCREEN_ALBUM])

    def test_dock_player_tab_opens_full_player(self):
        st = self.st
        st.nav.open_view("player")
        self.swipe(360, 500, 360, 800)
        tx, ty, tw, th = dict(L.dock_tab_rects())["player"]
        self.ctl.press(tx + tw / 2, ty + th / 2)
        self.assertEqual(self.ctl.release(tx + tw / 2, ty + th / 2), "dock")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        self.assertFalse(L.dock_visible(st))

    def test_no_album_lands_on_library(self):
        self.ctl.api = FakeApi(album=False)
        st = self.st
        st.nav.open_view("player")
        self.assertEqual(self.swipe(360, 500, 360, 800), "library")
        self.assertEqual(st.nav.screen, SCREEN_LIBRARY)

    def test_sound_tab_on_subpage_still_pops_to_hub(self):
        st = self.st
        st.nav.screen = SCREEN_EQ
        st.nav.stack = [SCREEN_SOUND]
        tx, ty, tw, th = dict(L.dock_tab_rects())["sound"]
        self.ctl.press(tx + tw / 2, ty + th / 2)
        self.assertEqual(self.ctl.release(tx + tw / 2, ty + th / 2), "dock")
        self.assertEqual(st.nav.screen, SCREEN_SOUND)


class EveryThemeIsFullScreen(_Env):
    """0.8.0 layout template: a theme that says nothing (or player_navbar = true)
    still gets Modern's full-screen player: no dock on it, the down chevron."""
    manifest = '[theme]\nid = "plain"\nname = "Plain"\n[layout]\nplayer_navbar = true\n'

    def test_no_dock_on_the_player_in_any_theme(self):
        from capstan_ui import template

        st = self.st
        self.assertFalse(L.PLAYER_NAVBAR)
        self.assertEqual(L.MINI[0], template.MINI_MARGIN)   # near full-width mini bar in every theme
        self.assertEqual(L.UPNEXT_HIT[1] + L.UPNEXT_HIT[3], L.PLAYER_BOTTOM - 8)
        st.nav.screen = SCREEN_PLAYER
        self.assertFalse(L.dock_visible(st))
        self.assertIn("player-down", [rid for rid, _r in L.hit_regions(st)])
        st.nav.screen = SCREEN_LIBRARY
        self.assertTrue(L.dock_visible(st))


@unittest.skipUnless((THEMES / "modern" / "theme.toml").is_file(), "modern theme tree not present")
class ShippedModern(unittest.TestCase):
    def test_modern_uses_template_and_has_no_bright_mode(self):
        th = theme.load_theme(THEMES / "modern")
        self.assertEqual(th.modes, ())
        self.assertEqual(len(th.wallpaper_options), 1)
        self.assertEqual(th.wallpaper_options[0].name, "Pure black")


if __name__ == "__main__":
    unittest.main()
