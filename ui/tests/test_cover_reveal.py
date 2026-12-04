"""The cover's scan-line reveal plays only when the picture changes
(covermatch.cover_key): the next track of the same album, or a track of
another album with the same picture, shows the cover at once. All themes,
cover match on or off."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cairo


def _png(path: Path, rgb) -> Path:  # noqa: ANN001
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 64, 64)
    cr = cairo.Context(surf)
    cr.set_source_rgb(*rgb)
    cr.paint()
    surf.write_to_png(str(path))
    return path


class FakeDA:
    def __init__(self) -> None:
        self.full = 0

    def queue_draw(self) -> None:
        self.full += 1


class CoverRevealTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = Path(tempfile.mkdtemp(prefix="cover-reveal-"))
        self.addCleanup(shutil.rmtree, self.td, True)
        self.red = str(_png(self.td / "00112233445566aa-256.png", (0.8, 0.1, 0.1)))
        self.blue = str(_png(self.td / "8899aabbccddeeff-256.png", (0.1, 0.2, 0.8)))
        self.loose1 = str(_png(self.td / "disc1-folder.png", (0.2, 0.6, 0.3)))
        self.loose2 = str(self.td / "disc2-folder.png")
        shutil.copy(self.loose1, self.loose2)

    def _window(self, cover_match: bool):  # noqa: ANN001
        from capstan_player_ui.app import PlayerWindow
        from capstan_player_ui.model import UIState
        from capstan_widgets.data import NowPlaying

        win = PlayerWindow.__new__(PlayerWindow)
        win.st = UIState()
        win.st.nav.visible = True
        win.da = FakeDA()
        win._last_file = None
        win._last_album_key = None
        win._reveal_key = None
        win.reveals = 0

        def start_fade() -> None:
            win.reveals += 1

        win._start_fade = start_fade
        win._update_tick = lambda: None
        win._cover_update = lambda animate=True: None
        win.client = SimpleNamespace(np=NowPlaying(), file="", live_position=lambda a: 0.0,
                                     is_favorite=lambda f: False, get_queue=lambda: {"current": 0, "tracks": []},
                                     album_tracks=lambda: {"tracks": [], "current": ""})
        win.st.cover_match = cover_match
        return win

    def _play(self, win, file, art, album="X", title="t"):  # noqa: ANN001
        from capstan_widgets.data import NowPlaying

        win.client.file = file
        win.client.np = NowPlaying(status="Playing", playing=True, title=title, artist="A", album=album,
                                   art_url=art)
        with mock.patch("capstan_player.audio_status.read", return_value=win.st.audio), \
                mock.patch("capstan_player_ui.notes.load_bio", return_value={}), \
                mock.patch("capstan_player_ui.notes.load_album", return_value={}):
            win._sync()

    def test_same_album_next_track_no_reveal(self):
        for cm in (False, True):
            win = self._window(cm)
            self._play(win, "a/01.flac", self.red, title="one")      # start-up: shown as before
            self._play(win, "a/02.flac", self.blue, title="two")     # a different cover: reveal
            self.assertEqual(win.reveals, 1, cm)
            for i in range(3, 7):                                      # rest of the album
                self._play(win, f"a/0{i}.flac", self.blue, title=str(i))
            self.assertEqual(win.reveals, 1, cm)
            self.assertEqual(win.st.fade, 1.0)                         # cover shown at once

    def test_same_picture_other_album_no_reveal(self):
        win = self._window(False)
        self._play(win, "x/01.flac", self.red)
        self._play(win, "d1/01.flac", self.loose1, album="Box (disc 1)")
        self.assertEqual(win.reveals, 1)
        self._play(win, "d2/01.flac", self.loose2, album="Box (disc 2)")   # other file, same picture
        self.assertEqual(win.reveals, 1)

    def test_different_cover_reveals(self):
        win = self._window(True)
        self._play(win, "a/01.flac", self.red)
        self._play(win, "b/01.flac", self.blue, album="Y")
        self._play(win, "c/01.flac", self.red, album="Z")
        self.assertEqual(win.reveals, 2)

    def test_picture_arriving_after_the_track_reveals_once(self):
        win = self._window(False)
        self._play(win, "a/01.flac", self.red)
        self._play(win, "b/01.flac", "", album="Y")                 # metadata first, no art yet
        n = win.reveals
        self.assertEqual(n, 0)                                        # start-up, then nothing to reveal yet
        win.client.np.art_url = self.blue
        with mock.patch("capstan_player.audio_status.read", return_value=win.st.audio):
            win._sync(full=True)
            win._sync(full=True)
        self.assertEqual(win.reveals, n + 1)

    def test_hidden_player_never_reveals(self):
        win = self._window(False)
        win.st.nav.visible = False
        win.frames = SimpleNamespace(valid=lambda k: True)
        self._play(win, "a/01.flac", self.red)
        self._play(win, "b/01.flac", self.blue, album="Y")
        self.assertEqual(win.reveals, 0)


if __name__ == "__main__":
    unittest.main()
