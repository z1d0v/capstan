"""Display-only stripping of filename-style leading track numbers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / pkg))

from capstan_ui.display_trim import strip_track_number, strip_track_numbers, track_titles  # noqa: E402


def _album(titles, album="Invented Album", ext=".dsf"):
    return [{"title": t, "artist": "Nobody", "album": album, "path": f"/m/Nobody/{album}/{t}{ext}"}
            for t in titles]


class TrackNumberPrefixTests(unittest.TestCase):
    def test_all_match_is_stripped(self):
        titles = ["06 - The In Cloud", "07 - Shall We Wander", "04 - Samba", "08 - Straight No Follower"]
        self.assertEqual(strip_track_numbers(titles), ["The In Cloud", "Shall We Wander", "Samba", "Straight No Follower"])
        self.assertEqual(track_titles(_album(titles))[:2], ["The In Cloud", "Shall We Wander"])

    def test_dash_dot_and_other_separators(self):
        for title, want in (("01 - Intro", "Intro"), ("01. Intro", "Intro"), ("1 – Intro", "Intro"),
                            ("12 — Intro", "Intro"), ("003 _ Intro", "Intro"), ("7.  Intro", "Intro")):
            with self.subTest(title=title):
                self.assertEqual(strip_track_number(title), want)

    def test_partial_match_left_alone(self):
        titles = ["01 - Intro", "Second Song", "03 - Outro"]
        self.assertEqual(strip_track_numbers(titles), titles)
        # tagged rows whose path is not the title stay as they are too
        tracks = [{"title": t, "artist": "A", "album": "B", "path": f"/m/A/B/{i:02d} x.flac"} for i, t in enumerate(titles)]
        self.assertEqual(track_titles(tracks), titles)

    def test_numbers_that_are_part_of_the_name(self):
        for t in ("7 Rings", "99 Luftballons", "1999", "2 + 2 = 5", "4:44", "21st Century Schizoid Man",
                  "1999 - Remaster", "01-Intro", "3.14"):
            with self.subTest(title=t):
                self.assertIsNone(strip_track_number(t))
        titles = ["7 Rings", "99 Luftballons"]
        self.assertEqual(strip_track_numbers(titles), titles)

    def test_never_empty(self):
        self.assertIsNone(strip_track_number("01 - "))
        self.assertIsNone(strip_track_number("01 -  "))
        titles = ["01 - Intro", "02 - "]
        self.assertEqual(strip_track_numbers(titles), titles)

    def test_single_track_only_when_title_is_its_filename(self):
        self.assertEqual(track_titles(_album(["05 - I Could Have Walked All Night"])),
                         ["I Could Have Walked All Night"])
        tagged = [{"title": "05 - Live Intro", "artist": "A", "album": "B", "path": "/m/A/B/track5.flac"}]
        self.assertEqual(track_titles(tagged), ["05 - Live Intro"])

    def test_groups_are_per_album(self):
        tracks = _album(["01 - A", "02 - B"], album="One") + [
            {"title": "Real Title", "artist": "Nobody", "album": "Two", "path": "/m/x/Two/01.flac"},
            {"title": "1 - Kept?", "artist": "Nobody", "album": "Two", "path": "/m/x/Two/02.flac"}]
        self.assertEqual(track_titles(tracks), ["A", "B", "Real Title", "1 - Kept?"])

    def test_search_shows_stripped_and_matches_original(self):
        from capstan_player_ui import search as S

        tracks = _album(["06 - The In Cloud", "07 - Shall We Wander"])
        res = S.run("cloud", [], [], tracks)
        self.assertEqual([r["label"] for r in res["tracks"]], ["The In Cloud"])
        res = S.run("06", [], [], tracks)             # the original text still matches
        self.assertEqual([r["label"] for r in res["tracks"]], ["The In Cloud"])
        self.assertEqual(tracks[0]["title"], "06 - The In Cloud")   # data untouched

if __name__ == "__main__":
    unittest.main()
