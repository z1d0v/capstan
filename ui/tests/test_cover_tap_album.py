"""Player cover tap opens the playing track's album page (tap only, never a swipe)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_widgets.data import NowPlaying  # noqa: E402
from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui.dock import tab_for_screen  # noqa: E402
from capstan_player_ui.gestures import TAP_SLOP, Controller  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402
from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_PLAYER  # noqa: E402

ALBUM = {"artist": "Invented Quartet", "title": "Glass Harbour",
         "tracks": [{"file": "iq/gh/01.flac", "title": "Low Tide"}]}


class Api:
    def __init__(self, known=(("Invented Quartet", "Glass Harbour"),)):
        self.known = set(known)
        self.calls = []
        self.queue = {"current": 0, "tracks": [
            {"file": "iq/gh/01.flac", "title": "Low Tide", "pos": 0,
             "artist": "Guest Singer", "album_artist": "Invented Quartet"}]}

    def album(self, artist, title):
        self.calls.append(("album", artist, title))
        return dict(ALBUM) if (artist, title) in self.known else {}

    def get_queue(self):
        return self.queue

    def __getattr__(self, name):
        def call(*a):
            self.calls.append((name,) + a)
            return "ok"
        return call


def playing(album="Glass Harbour", artist="Guest Singer"):
    st = UIState(np=NowPlaying(status="Playing", playing=True, title="Low Tide",
                               artist=artist, album=album, duration_s=200, position_s=10))
    st.file = "iq/gh/01.flac"
    return st


def cover_centre():
    x, y, w, h = L.BOX
    return x + w / 2, y + h / 2


class CoverTapTests(unittest.TestCase):
    def setUp(self):
        self.api = Api()

    def ctl(self, st):
        st.queue = self.api.queue
        return Controller(st, self.api)

    def gesture(self, ctl, dx, dy):
        x, y = cover_centre()
        ctl.press(x, y)
        return ctl.release(x + dx, y + dy)

    def test_cover_is_the_box_hit_region(self):
        st = playing()
        self.assertEqual(L.hit(st, *cover_centre()), "box")

    def test_tap_opens_album_with_library_tab_and_back_returns(self):
        st = playing()
        ctl = self.ctl(st)
        self.assertEqual(self.gesture(ctl, 3, -2), "album")
        self.assertEqual(st.nav.screen, SCREEN_ALBUM)
        self.assertEqual(st.lib.album["title"], "Glass Harbour")
        self.assertEqual(tab_for_screen(st.nav.screen), "library")
        # album artist from the queue entry wins over the track artist
        self.assertEqual(self.api.calls[0], ("album", "Invented Quartet", "Glass Harbour"))
        self.assertNotIn("play_pause", [c[0] for c in self.api.calls])
        self.assertEqual(ctl.key("Escape"), "screen")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        self.assertEqual(st.nav.page, "cover")

    def test_falls_back_to_track_artist(self):
        self.api = Api(known={("Guest Singer", "Glass Harbour")})
        self.api.queue["tracks"][0].pop("album_artist")
        st = playing()
        self.assertEqual(self.ctl(st).tap(*cover_centre()), "album")

    def test_horizontal_swipe_still_changes_page(self):
        st = playing()
        ctl = self.ctl(st)
        self.assertEqual(self.gesture(ctl, -200, 0), "page")
        self.assertEqual(st.nav.page, "bio")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        self.assertFalse([c for c in self.api.calls if c[0] == "album"])

    def test_small_drag_beyond_slop_is_not_a_tap(self):
        st = playing()
        ctl = self.ctl(st)
        self.assertNotEqual(self.gesture(ctl, TAP_SLOP + 10, 0), "album")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)

    def test_nothing_playing_does_nothing(self):
        st = UIState()
        ctl = self.ctl(st)
        self.assertEqual(ctl.tap(*cover_centre()), "")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)
        self.assertEqual(self.api.calls, [])

    def test_unknown_album_does_nothing_and_no_toast(self):
        for st in (playing(album=""), playing(album="Not In Library")):
            self.api.calls = []
            ctl = self.ctl(st)
            self.assertEqual(ctl.tap(*cover_centre()), "")
            self.assertEqual(st.nav.screen, SCREEN_PLAYER)
            self.assertFalse(getattr(st, "toast", ""))

    def test_other_pages_box_tap_unchanged(self):
        st = playing()
        st.nav.page = "bio"
        self.assertEqual(self.ctl(st).tap(*cover_centre()), "")
        self.assertEqual(st.nav.screen, SCREEN_PLAYER)


if __name__ == "__main__":
    unittest.main()
