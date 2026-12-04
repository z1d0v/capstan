"""Queue, playlists, favorites, album tracks and lyrics through PlayerRuntime (fake MPD)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "capstan-player"))
sys.path.insert(0, str(HERE))

from capstan_player import queueops  # noqa: E402
from capstan_player.service import PlayerRuntime, spawn_ui, ui_command  # noqa: E402
from testsupport.mpd import FakeMPD  # noqa: E402

KOB = [("So Warm", "547.983"), ("Freddo Freewheeler", "588.411"), ("Blue in Grey", "335.939")]


def song(i, title, dur, ext="flac", album="Kiln Of Blue"):
    return {"file": f"Mirel Davanzo/{album}/{i + 1:02d} - {title}.{ext}", "Title": title, "Artist": "Mirel Davanzo",
            "AlbumArtist": "Mirel Davanzo", "Album": album, "Track": str(i + 1), "duration": dur}


class QueueOpsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.td.name, "mpd.sock")
        self.mpd = FakeMPD(self.sock).start()
        self.songs = [song(i, t, d) for i, (t, d) in enumerate(KOB)]
        self.mpd.library = list(self.songs) + [song(0, "Other", "100", album="Studies")]
        self.mpd.load_queue(self.songs, current=1)
        self.rt = PlayerRuntime(socket_path=self.sock, music_dir=self.td.name, scan_on_start=False)

    def tearDown(self):
        self.mpd.stop()
        self.td.cleanup()

    def test_queue_has_current_and_items(self):
        q = self.rt.get_queue()
        self.assertEqual(q["current"], 1)
        self.assertEqual([t["title"] for t in q["tracks"]], [t for t, _ in KOB])
        self.assertEqual(q["tracks"][2]["pos"], 2)
        self.assertTrue(all(t["playable"] for t in q["tracks"]))

    def test_play_position(self):
        self.rt.play_position(0)
        self.assertEqual(self.mpd.status["song"], "0")

    def test_enqueue_next_goes_after_current(self):
        uri = self.songs[0]["file"]
        self.assertEqual(self.rt.enqueue(uri, "next"), "ok")
        files = [t["file"] for t in self.rt.get_queue()["tracks"]]
        self.assertEqual(files[2], uri)
        self.assertEqual(self.rt.enqueue(uri, "end"), "ok")
        self.assertEqual(self.rt.get_queue()["tracks"][-1]["file"], uri)

    def test_enqueue_empty_uri_uses_current(self):
        self.rt.enqueue("", "end")
        self.assertEqual(self.rt.get_queue()["tracks"][-1]["file"], self.songs[1]["file"])

    def test_unsupported_is_never_sent(self):
        bad = "Tessa Chalmers/Gentlest Hits/01 - Fast Cab.m4a"
        before = len(self.mpd.commands)
        for fn in (lambda: self.rt.enqueue(bad, "end"), lambda: self.rt.add_to_playlist("X", bad, True),
                   lambda: self.rt.toggle_favorite(bad)):
            with self.assertRaises(queueops.OpError):
                fn()
        sent = " ".join(self.mpd.commands[before:])
        self.assertNotIn("Fast Cab", sent)

    def test_unsupported_queue_row_is_not_played(self):
        self.mpd.load_queue(self.songs + [dict(self.songs[0], file="x/y.m4a")], current=0)
        q = self.rt.get_queue()
        self.assertFalse(q["tracks"][3]["playable"])
        with self.assertRaises(queueops.OpError):
            self.rt.play_position(3)

    def test_playlists(self):
        self.assertEqual(self.rt.list_playlists(), [])
        self.assertEqual(self.rt.add_to_playlist("Late Night", "", True), "ok")
        with self.assertRaises(queueops.OpError):
            self.rt.add_to_playlist("Late Night", "", True)  # already exists
        with self.assertRaises(queueops.OpError):
            self.rt.add_to_playlist("Nope", "", False)
        self.mpd.playlists["Blue Hour"] = []
        self.rt.toggle_favorite("")
        self.assertEqual(self.rt.list_playlists(), ["Favorites", "Blue Hour", "Late Night"])
        self.assertEqual(self.rt.add_to_playlist("Blue Hour", "", False), "ok")
        self.assertEqual(self.mpd.playlists["Blue Hour"], [self.songs[1]["file"]])

    def test_playlist_name_rules(self):
        for bad in ("", "   ", "a/b", ".hidden", "x" * 65):
            with self.assertRaises(queueops.OpError):
                queueops.valid_playlist_name(bad)
        self.assertEqual(queueops.valid_playlist_name("  Late   Night "), "Late Night")

    def test_favorites_toggle_uses_the_favorites_playlist(self):
        uri = self.songs[1]["file"]
        self.assertFalse(self.rt.is_favorite(uri))
        self.assertTrue(self.rt.toggle_favorite(uri))
        self.assertEqual(self.mpd.playlists["Favorites"], [uri])
        self.assertTrue(self.rt.is_favorite(""))
        self.assertFalse(self.rt.toggle_favorite(uri))
        self.assertEqual(self.mpd.playlists["Favorites"], [])

    def test_album_tracks_in_order(self):
        data = self.rt.album_tracks()
        self.assertEqual(data["album"], "Kiln Of Blue")
        self.assertEqual([t["track_no"] for t in data["tracks"]], [1, 2, 3])
        self.assertEqual(data["current"], self.songs[1]["file"])

    def test_lyrics_sidecar_lrc(self):
        path = Path(self.td.name) / self.songs[1]["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".lrc").write_text("[ar:x]\n[00:01.50]first\n[00:10.00]second\n", encoding="utf-8")
        ly = self.rt.lyrics()
        self.assertTrue(ly["synced"])
        self.assertEqual([l["text"] for l in ly["lines"]], ["first", "second"])
        self.assertAlmostEqual(ly["lines"][0]["t"], 1.5)

    def test_lyrics_missing_is_empty(self):
        ly = self.rt.lyrics()
        self.assertEqual(ly["lines"], [])

    def test_lyrics_tag_wins(self):
        self.mpd.comments[self.songs[1]["file"]] = {"LYRICS": "plain line"}
        ly = self.rt.lyrics()
        self.assertEqual(ly["source"], "tag")
        self.assertFalse(ly["synced"])


    def test_missing_favorites_does_not_call_listplaylist(self):
        """A missing Favorites playlist must not make MPD log 'No such playlist'."""
        self.assertNotIn("Favorites", self.mpd.playlists)
        before = list(self.mpd.commands)
        self.assertFalse(self.rt.is_favorite(self.songs[2]["file"]))  # Blue in Grey
        sent = self.mpd.commands[len(before):]
        self.assertTrue(any(c.split()[0].lower() == "listplaylists" for c in sent), sent)
        self.assertFalse(any(c.split()[0].lower() in ("listplaylist", "listplaylistinfo", "load") for c in sent), sent)

    def test_is_favorite_on_existing_playlist_reads_files(self):
        uri = self.songs[2]["file"]
        self.mpd.playlists["Favorites"] = [uri]
        self.assertTrue(self.rt.is_favorite(uri))
        self.assertFalse(self.rt.is_favorite(self.songs[0]["file"]))

    def test_toggle_favorite_still_creates_missing_favorites(self):
        uri = self.songs[2]["file"]
        self.assertTrue(self.rt.toggle_favorite(uri))
        self.assertEqual(self.mpd.playlists["Favorites"], [uri])
        self.assertTrue(self.rt.is_favorite(uri))


class ParseLyricsTests(unittest.TestCase):
    def test_plain_text_trims_blank_edges(self):
        out = queueops.parse_lyrics("\n\none\n\ntwo\n\n")
        self.assertFalse(out["synced"])
        self.assertEqual([l["text"] for l in out["lines"]], ["one", "", "two"])

    def test_multi_stamp_lines(self):
        out = queueops.parse_lyrics("[00:02]b\n[00:01][00:03]a")
        self.assertEqual([(l["t"], l["text"]) for l in out["lines"]], [(1, "a"), (2, "b"), (3, "a")])


class SpawnUiTests(unittest.TestCase):
    def test_exec_override(self):
        calls = []
        old = os.environ.get("CAPSTAN_UI_EXEC")
        os.environ["CAPSTAN_UI_EXEC"] = "/tmp/ui-stub --flag"
        try:
            self.assertEqual(ui_command("player"), ["/tmp/ui-stub", "--flag", "player"])
            how = spawn_ui("player", popen=lambda argv, **kw: calls.append(argv),
                           run=lambda *a, **k: self.fail("systemctl must not run with CAPSTAN_UI_EXEC"))
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_UI_EXEC", None)
            else:
                os.environ["CAPSTAN_UI_EXEC"] = old
        self.assertEqual(how, "exec")
        self.assertEqual(calls, [["/tmp/ui-stub", "--flag", "player"]])

    def test_prefers_the_user_unit(self):
        class Res:
            returncode = 0

        old = os.environ.pop("CAPSTAN_UI_EXEC", None)
        try:
            ran = []
            calls = []
            emitted = []
            how = spawn_ui(
                "player",
                popen=lambda argv, **k: calls.append(argv),
                run=lambda argv, **kw: ran.append(argv) or Res(),
                has_owner=lambda: False,
                wait_name=lambda: True,
                emit=emitted.append,
            )
        finally:
            if old is not None:
                os.environ["CAPSTAN_UI_EXEC"] = old
        self.assertEqual(how, "unit")
        self.assertIn("capstan-player-ui.service", ran[0])
        # The unit stays the primary instance; the view is re-emitted, no race exec.
        self.assertEqual(calls, [])
        self.assertEqual(emitted, ["player"])

    def test_exec_when_name_never_appears(self):
        class Res:
            returncode = 0

        old = os.environ.pop("CAPSTAN_UI_EXEC", None)
        try:
            ran = []
            calls = []
            how = spawn_ui(
                "library",
                popen=lambda argv, **k: calls.append(argv),
                run=lambda argv, **kw: ran.append(argv) or Res(),
                has_owner=lambda: False,
                wait_name=lambda: False,
                emit=lambda *_: self.fail("must not emit when the name never appears"),
            )
        finally:
            if old is not None:
                os.environ["CAPSTAN_UI_EXEC"] = old
        self.assertEqual(how, "exec")
        self.assertEqual(len(calls), 1)
        self.assertIn("library", calls[0])

    def test_already_running_reemits_without_exec(self):
        old = os.environ.pop("CAPSTAN_UI_EXEC", None)
        try:
            ran = []
            calls = []
            emitted = []
            how = spawn_ui(
                "eq",
                popen=lambda argv, **k: calls.append(argv),
                run=lambda argv, **kw: ran.append(argv) or type("R", (), {"returncode": 0})(),
                has_owner=lambda: True,
                emit=emitted.append,
            )
        finally:
            if old is not None:
                os.environ["CAPSTAN_UI_EXEC"] = old
        self.assertEqual(how, "running")
        self.assertEqual(ran, [])
        self.assertEqual(calls, [])
        self.assertEqual(emitted, ["eq"])

if __name__ == "__main__":
    unittest.main()
