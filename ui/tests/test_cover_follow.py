"""Cover match follows the cover, not the track: the next track of the same
album (or any album that shares the same picture) starts no cross-fade and
leaves the background untouched; a different cover cross-fades. The colour
is keyed on the cover identity (covermatch.cover_key)."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cairo

from capstan_ui import covercolor as CC


def _png(path: Path, rgb) -> Path:  # noqa: ANN001
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 96, 96)
    cr = cairo.Context(surf)
    cr.set_source_rgb(*rgb)
    cr.paint()
    cr.set_source_rgb(0.95, 0.9, 0.8)
    cr.rectangle(0, 60, 96, 36)
    cr.fill()
    surf.write_to_png(str(path))
    return path


class FakeDA:
    def __init__(self) -> None:
        self.full = 0

    def queue_draw(self) -> None:
        self.full += 1


class CoverFollowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.mkdtemp(prefix="cover-follow-")
        self.addCleanup(shutil.rmtree, self.td, True)
        env = mock.patch.dict(os.environ, {"CAPSTAN_CACHE_DIR": self.td})
        env.start()
        self.addCleanup(env.stop)
        CC._CACHE = None
        self.addCleanup(setattr, CC, "_CACHE", None)
        art = Path(self.td) / "art"
        art.mkdir()
        # library thumbnails are named by a hash of the picture
        self.red = str(_png(art / "00112233445566aa-96.png", (0.75, 0.12, 0.1)))
        self.blue = str(_png(art / "8899aabbccddeeff-96.png", (0.1, 0.2, 0.7)))
        # the same picture as a loose file twice (folder.jpg copied per album)
        self.loose1 = str(_png(Path(self.td) / "a-cover.png", (0.1, 0.55, 0.3)))
        self.loose2 = str(Path(self.td) / "b-cover.png")
        shutil.copy(self.loose1, self.loose2)

    def _window(self, applied: list):  # noqa: ANN001
        from capstan_player_ui.app import PlayerWindow
        from capstan_player_ui.covermatch import CoverFollower
        from capstan_player_ui.model import UIState
        from capstan_widgets.data import NowPlaying

        win = PlayerWindow.__new__(PlayerWindow)
        win.st = UIState(np=NowPlaying(status="Playing", playing=True, title="One", artist="A", album="X"))
        win.st.nav.visible = True
        win.da = FakeDA()
        win._cover = CoverFollower()
        win._cover_gap_id = 0
        win._cover_anim_id = 0
        requests: list = []
        win._cover_worker = SimpleNamespace(
            lookup=lambda p: (CC.default_cache().get(CC.cache_key(p)) if CC.cache_key(p) else (True, None)),
            request=requests.append)
        win._requests = requests
        real_apply = PlayerWindow._cover_apply

        def apply(color, animate):  # noqa: ANN001
            applied.append(color)
            real_apply(win, color, animate)

        win._cover_apply = apply
        return win

    def _track(self, win, art, title, album):  # noqa: ANN001
        win.st.np.title, win.st.np.album = title, album
        win.st.art_path = art
        win._cover_update(animate=True)

    def _go(self, fn):  # noqa: ANN001
        with mock.patch("capstan_ui.playerprefs.cover_match_active", return_value=True), \
                mock.patch.object(CC, "TONE", "v3-dark"), \
                mock.patch("gi.repository.GLib.timeout_add", return_value=7), \
                mock.patch("gi.repository.GLib.idle_add", return_value=8):
            for p in (self.red, self.blue, self.loose1, self.loose2):
                CC.cover_color(p)   # the worker already ran for these covers
            fn()

    def test_same_album_next_track_no_crossfade_background_unchanged(self):
        from capstan_player_ui import covermatch, render

        def run():
            applied: list = []
            win = self._window(applied)
            self._track(win, self.red, "One", "X")
            first = win.st.cover_fade.dst
            self.assertIsNotNone(first)
            time.sleep(CC.FADE_S + 0.05)
            pal = covermatch.palette(win.st)
            token = covermatch.frame_token(win.st)
            start, draws, n = win.st.cover_fade.start, win.da.full, len(applied)
            for i, t in enumerate(("Two", "Three", "Four")):
                self._track(win, self.red, t, "X")
                self.assertFalse(win.st.cover_fade.running(time.monotonic()), t)
                self.assertEqual(win.st.cover_fade.start, start)
                self.assertEqual(win.st.cover_fade.dst, first)
                self.assertEqual(covermatch.palette(win.st), pal)
                self.assertEqual(covermatch.frame_token(win.st), token)
            self.assertEqual(len(applied), n)          # nothing applied: no fade, no recompute
            self.assertEqual(win.da.full, draws)       # the background is not redrawn for it
            self.assertEqual(win._requests, [])
            # the background pixels of two tracks of the album are identical
            px = []
            for t in ("Two", "Five"):
                win.st.np.title = t
                surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
                with render._CoverPalette(render.cover_palette_for(win.st)):
                    render._paint_full_bg(cairo.Context(surf))
                surf.flush()
                px.append(bytes(surf.get_data()))
            self.assertEqual(px[0], px[1])
        self._go(run)

    def test_other_album_sharing_the_cover_file_does_not_fade(self):
        def run():
            applied: list = []
            win = self._window(applied)
            self._track(win, self.loose1, "One", "X")
            time.sleep(CC.FADE_S + 0.05)
            start = win.st.cover_fade.start
            self._track(win, self.loose2, "Other", "Y (deluxe)")   # same picture, other file
            self.assertEqual(win.st.cover_fade.start, start)
            self.assertFalse(win.st.cover_fade.running(time.monotonic()))
            self.assertEqual(len(applied), 1)
        self._go(run)

    def test_different_album_crossfades(self):
        def run():
            applied: list = []
            win = self._window(applied)
            self._track(win, self.red, "One", "X")
            red = win.st.cover_fade.dst
            time.sleep(CC.FADE_S + 0.05)
            self._track(win, self.blue, "Blue One", "Z")
            self.assertTrue(win.st.cover_fade.running(time.monotonic()))
            src, dst, _t = win.st.cover_fade.at(time.monotonic())
            self.assertEqual(src, red)
            self.assertNotEqual(dst, red)
            self.assertIsNotNone(dst)       # straight to the new colour, never via the theme
            self.assertNotIn(None, applied)
        self._go(run)

    def test_uncached_cover_keeps_current_colour_no_theme_interim(self):
        def run():
            applied: list = []
            win = self._window(applied)
            self._track(win, self.red, "One", "X")
            red = win.st.cover_fade.dst
            fresh = str(_png(Path(self.td) / "art" / "ffeeddccbbaa9988-96.png", (0.2, 0.6, 0.2)))
            self._track(win, fresh, "New", "W")
            self.assertEqual(win._requests, [fresh])      # computed on the worker
            self.assertEqual(win.st.cover_fade.dst, red)  # current colour stays meanwhile
            self.assertNotIn(None, applied)
            win._on_cover_color(fresh, CC.cover_color(fresh))
            self.assertNotEqual(win.st.cover_fade.dst, red)
        self._go(run)

    def test_gap_without_a_track_holds_the_colour(self):
        def run():
            applied: list = []
            win = self._window(applied)
            self._track(win, self.red, "One", "X")
            red = win.st.cover_fade.dst
            win.st.np.title = win.st.np.artist = win.st.np.album = ""
            win._cover_update(animate=True)              # queue being replaced: no track for a moment
            self.assertEqual(win.st.cover_fade.dst, red)
            self.assertNotEqual(win._cover_gap_id, 0)    # asks again after GAP_S
            win.st.np.title, win.st.np.artist, win.st.np.album = "One", "A", "X"
            win._cover_update(animate=True)              # same album back: nothing happens
            self.assertEqual(win.st.cover_fade.dst, red)
            self.assertEqual(len(applied), 1)
        self._go(run)

    def test_cover_key_is_the_picture(self):
        from capstan_player_ui.covermatch import cover_key

        self.assertEqual(cover_key(self.red), "art:00112233445566aa")
        self.assertEqual(cover_key(self.red.replace("-96", "-256")), "art:00112233445566aa")
        self.assertEqual(cover_key(self.loose1), cover_key(self.loose2))
        self.assertNotEqual(cover_key(self.red), cover_key(self.blue))
        self.assertEqual(cover_key(""), "")

    def test_same_colour_from_another_cover_starts_no_fade(self):
        fade = CC.BgFade()
        fade.set((0.5, 0.2, 0.1), 0.0, animate=False)
        self.assertFalse(fade.set((0.5 + 1e-6, 0.2, 0.1), 10.0))   # same 8-bit colour
        self.assertTrue(fade.set((0.1, 0.2, 0.5), 10.0))


if __name__ == "__main__":
    unittest.main()
