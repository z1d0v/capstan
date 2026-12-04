"""perf/boot-tier1 (Tier 1, UI part): player-ui is Type=notify and starts without waiting for MPD or
capstan-player; the shell, widgets, settings and player service come after its first frame; the paused first
frame is cached on disk (keyed by theme, track and paused position) and written off the main loop."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cairo

ROOT = Path(__file__).resolve().parents[1]


def unit(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class PlayerFirstUnits(unittest.TestCase):
    def test_player_ui_is_notify_and_does_not_wait_for_the_player_service(self):
        ui = unit("capstan-widgets/systemd/user/capstan-player-ui.service")
        self.assertIn("Type=notify", ui)
        self.assertIn("NotifyAccess=main", ui)
        self.assertNotIn("capstan-player.service", ui.split("[Service]")[0].replace("Description", "#"))

    def test_session_units_come_after_the_first_frame(self):
        for rel in (
            "capstan-shell/systemd/user/capstan-shell.service",
            "capstan-widgets/systemd/user/capstan-widgets.service",
            "capstan-settings/systemd/user/capstan-settings.service",
            "capstan-player/systemd/user/capstan-player.service",
        ):
            after = [ln for ln in unit(rel).splitlines() if ln.startswith("After=")]
            self.assertTrue(any("capstan-player-ui.service" in ln for ln in after), rel)

    def test_ready_fallback_still_exists(self):
        src = unit("capstan-widgets/capstan_player_ui/app.py")
        self.assertIn("READY_FALLBACK_MS", src)
        self.assertIn('_ready("hidden")', src)


class DiskFirstFrame(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.p = Path(self.td.name) / "player-last.json"
        self.env = mock.patch.dict(os.environ, {"CAPSTAN_LAST_STATE": str(self.p)})
        self.env.start()
        from capstan_player_ui import laststate

        self.ls = laststate
        self.data = {"version": 1, "file": "a.flac", "favorite": True,
                     "np": {"status": "Paused", "title": "Song", "artist": "Artist", "position_s": 4.967}}

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def test_roundtrip_and_invalidation(self):
        t1 = self.ls.frame_tag(self.data, "midnight-gold")
        self.assertNotEqual(t1, self.ls.frame_tag(self.data, "walkman-bright-gold"))
        seek = dict(self.data, np=dict(self.data["np"], position_s=60.2))
        self.assertNotEqual(t1, self.ls.frame_tag(seek, "midnight-gold"))
        same_second = dict(self.data, np=dict(self.data["np"], position_s=4.2))
        self.assertEqual(t1, self.ls.frame_tag(same_second, "midnight-gold"))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 32)
        self.assertTrue(self.ls.save_frame(surf, t1))
        self.assertFalse(self.ls.save_frame(surf, t1))  # same tag: no rewrite
        got = self.ls.load_frame(t1)
        self.assertEqual((got.get_width(), got.get_height()), (32, 32))
        self.assertIsNone(self.ls.load_frame(self.ls.frame_tag(seek, "midnight-gold")))

    def test_async_save_copies_on_the_caller_and_encodes_on_a_worker(self):
        tag = self.ls.frame_tag(self.data, "t")
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 16, 16)
        cr = cairo.Context(surf)
        cr.set_source_rgb(1, 0, 0)
        cr.paint()
        surf.flush()
        main = __import__("threading").get_ident()
        seen = []
        real = self.ls.save_frame

        def spy(s, t, k=""):
            seen.append(__import__("threading").get_ident())
            self.assertIsNot(s, surf)  # a private copy, the live surface may be redrawn meanwhile
            return real(s, t, k)

        with mock.patch.object(self.ls, "save_frame", spy):
            th = self.ls.save_frame_async(surf, tag)
            self.assertIsNotNone(th)
            th.join(5)
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0], main)
        got = self.ls.load_frame(tag)
        got.flush()
        self.assertEqual(bytes(got.get_data())[2], 255)  # red (BGRA)
        self.assertIsNone(self.ls.save_frame_async(surf, tag))  # already saved

    def test_interrupted_write_never_pairs_new_picture_with_old_tag(self):
        old = self.ls.frame_tag(self.data, "t")
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
        self.assertTrue(self.ls.save_frame(surf, old))
        new = self.ls.frame_tag(dict(self.data, file="b.flac"), "t")
        with mock.patch.object(Path, "write_text", side_effect=OSError("disk full")):
            self.assertFalse(self.ls.save_frame(surf, new))
        self.assertIsNone(self.ls.load_frame(old))
        self.assertIsNone(self.ls.load_frame(new))

    def test_save_only_from_the_debounced_saver_and_only_async(self):
        src = unit("capstan-widgets/capstan_player_ui/app.py")
        self.assertNotIn("laststate.save_frame(", src)
        self.assertIn("laststate.save_frame_async(", src)
        # A stale in-memory frame (drawn before the library/cover arrived, the usual case on a cold boot) is redrawn
        # once, and only when the saved frame is out of date; then saved only if it matches the current view.
        body = src.split("def _save_first_frame(self", 1)[1].split("\n    def ", 1)[0]
        saved = body.index("if laststate.frame_saved(tag, theme_key):\n            return")
        self.assertLess(saved, body.index("self.cache_frame()"))
        self.assertLess(body.index("self.cache_frame()"), body.index("laststate.save_frame_async("))


class PrimedUntilATrackArrives(unittest.TestCase):
    """Cold boot: capstan-player starts after the first frame and may own its bus name before it has read MPD
    (device, 30 Nov: the player jumped to the library 2 s after the first frame)."""

    def _win(self, answered: bool, has_track: bool):
        from types import SimpleNamespace

        from capstan_player_ui.app import PlayerWindow

        win = PlayerWindow.__new__(PlayerWindow)
        win._primed = True
        win.client = SimpleNamespace(answered=answered, np=SimpleNamespace(has_track=has_track))
        calls = []
        win._unprime = lambda: calls.append("unprime")
        win._sync = lambda full=False: calls.append(("sync", full))
        return win, calls

    def test_owner_without_a_track_keeps_the_primed_view(self):
        for what in ("owner", "props"):
            win, calls = self._win(answered=True, has_track=False)
            win._on_client(what)
            self.assertEqual(calls, [], what)

    def test_owner_with_a_track_unprimes_and_syncs(self):
        win, calls = self._win(answered=True, has_track=True)
        win._on_client("owner")
        self.assertEqual(calls, ["unprime", ("sync", True)])

    def test_no_owner_snapshot_keeps_the_primed_track(self):
        from capstan_player_ui.client import PlayerClient

        c = PlayerClient(lambda _w: None)
        c._has_owner = lambda: False
        c.np = SimpleNP = type("NP", (), {"has_track": True})()
        c.file = "a.flac"
        c.snapshot()
        self.assertIs(c.np, SimpleNP)
        self.assertEqual(c.file, "a.flac")
        self.assertFalse(c.answered)


class ClientOwnerCheck(unittest.TestCase):
    def test_snapshot_skips_getall_without_a_bus_owner(self):
        from capstan_player_ui.client import PlayerClient

        c = PlayerClient(lambda _w: None)
        calls = []
        c._has_owner = lambda: False
        c._call = lambda *a, **k: calls.append(a)
        c.snapshot()
        self.assertFalse(c.answered)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
