#!/usr/bin/env python3
"""capstan_library browser: sort, A–Z jump, play counts, Top 5 blend."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_library.index import LibraryIndex  # noqa: E402
from capstan_library import browser as br  # noqa: E402

MUSIC = Path(__file__).resolve().parent / "Music"


class LibraryBrowserTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.idx = LibraryIndex(
            db_path=str(d / "library.db"),
            stats_path=str(d / "stats.json"),
            art_cache=str(d / "art"),
            roots=[str(MUSIC)],
        )
        self.idx.scan()
        self.b = br.IndexBrowser(self.idx)

    def tearDown(self):
        self.idx.close()
        self.td.cleanup()

    def test_default_sort_is_title_and_artist_toggle(self):
        self.assertEqual(self.b.sort, br.DEFAULT_SORT)
        self.assertEqual(br.DEFAULT_SORT, br.SORT_TITLE)
        self.assertEqual(br.ALBUM_GRID_SORT, br.SORT_TITLE)
        albums = self.b.albums()
        self.assertTrue(albums)
        titles = [a["title"] for a in albums]
        self.assertEqual(titles, sorted(titles, key=lambda t: (br.sort_letter(t) == "#", br.sort_name(t))))
        self.b.set_sort(br.SORT_ARTIST)
        keys = [br.album_sort_key(a, br.SORT_ARTIST) for a in self.b.albums()]
        self.assertEqual(keys, sorted(keys))

    def test_az_jump_to_first_letter(self):
        self.b.set_sort(br.SORT_ARTIST)
        idx = self.b.jump("M")
        self.assertIsNotNone(idx)
        row = self.b.albums()[idx]
        self.assertTrue(row["artist"].upper().startswith("M") or "Mirel" in row["artist"])
        # A letter with no rows moves to the next one after it, not backwards.
        after = self.b.jump("Z")
        self.assertEqual(after, len(self.b.albums()) - 1)
        self.b.set_sort(br.SORT_TITLE)
        idx = self.b.jump("K")
        self.assertIsNotNone(idx)
        self.assertEqual(br.sort_letter(self.b.albums()[idx]["title"]), "K")

    def test_play_count_threshold_and_top5_ranking(self):
        tracks = self.idx.list_tracks()
        self.assertTrue(tracks)
        a, b = tracks[0], tracks[1] if len(tracks) > 1 else tracks[0]
        self.assertFalse(self.idx.maybe_count_play(a["path"], 10, 100, set()))
        seen: set[str] = set()
        self.assertTrue(self.idx.maybe_count_play(a["path"], 50, 100, seen))
        self.assertEqual(self.idx.play_of(a["path"])["play_count"], 1)
        self.assertFalse(self.idx.maybe_count_play(a["path"], 90, 100, seen))
        self.idx.record_play(a["path"], when=100)
        self.idx.record_play(b["path"], when=200)
        self.idx.record_play(b["path"], when=300)
        # b has more plays; a has 2 (threshold + record)
        _pa, pb = self.idx.play_of(a["path"]), self.idx.play_of(b["path"])
        self.assertGreaterEqual(pb["play_count"], 2)
        top = self.b.top5(b["artist"] or a["artist"])
        self.assertLessEqual(len(top), 5)
        self.assertGreaterEqual(len(top), 1)
        # The most-played track of that artist leads when plays exist.
        if b["artist"] == a["artist"] or True:
            played = [r for r in top if r["why"] == "plays"]
            self.assertTrue(played)
            self.assertEqual(played[0]["plays"], max(r["plays"] for r in played))

    def test_top5_always_fills_from_album_tracks(self):
        # Even with no curated notes and no plays, the list fills from album order.
        mirel = [a for a in self.idx.list_artists() if a["name"] == "Mirel Davanzo"]
        if not mirel:
            self.skipTest("Mirel Davanzo fixture missing")
        top = self.b.top5("Mirel Davanzo")
        self.assertTrue(top)
        self.assertLessEqual(len(top), 5)
        self.assertTrue(all(r["title"] for r in top))
        self.assertNotIn("...", "".join(r["title"] + r["album"] for r in top))
        self.assertNotIn("…", "".join(r["title"] + r["album"] for r in top))


if __name__ == "__main__":
    unittest.main()
