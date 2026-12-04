"""Display-only album and track name trim."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_library.browser import album_sort_key, sort_name  # noqa: E402
from capstan_ui.display_trim import (  # noqa: E402
    ALBUM_STRIP_KINDS,
    KIND_ANNIVERSARY,
    KIND_DELUXE,
    TRACK_STRIP_KINDS,
    display_name,
)
from capstan_player_ui.search import match, run  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402



class PolicyTests(unittest.TestCase):
    def test_albums_keep_deluxe_and_anniversary(self):
        for name in (
            "Catch A Flame (50th Anniversary)",
            "Jazz at the Tollhouse - 30th Anniversary",
            "Some Album (Deluxe Edition)",
            "Some Album (Super Deluxe Edition)",
        ):
            self.assertEqual(display_name(name, kind="album"), name)

    def test_albums_still_strip_quality_remaster_year_mix_reissue_mono(self):
        cases = {
            "Murmur For Nothing (2022 Remaster)": "Murmur For Nothing",
            "Blue Loops (2012 Mix/Master)": "Blue Loops",
            "The Belfries 1962 – 1966 (2023 Edition)": "The Belfries 1962 – 1966",
            "I Never Knew a Town the Way I Know You (Mono)": "I Never Knew a Town the Way I Know You",
            "Death to the Pinxes 1987-1991 (Disc 1)": "Death to the Pinxes 1987-1991",
            "No Need To Hurry (2025 Remastered)": "No Need To Hurry",
        }
        for src, want in cases.items():
            self.assertEqual(display_name(src, kind="album"), want, src)

    def test_tracks_strip_deluxe_anniversary_bonus_and_the_rest(self):
        cases = {
            "Sailors Of Swing (2022 Remaster)": "Sailors Of Swing",
            "Unfinished Symmetry (Hi Res 96/24 / 2012 Mix/Master)": "Unfinished Symmetry",
            "A Day On The Ridge (2017 Remix)": "A Day On The Ridge",
            "Track (Deluxe Edition)": "Track",
            "Track (50th Anniversary)": "Track",
            "Track (Bonus Track)": "Track",
            "Track (Mono)": "Track",
            "Hovering (Live / Remastered 2023)": "Hovering (Live)",
        }
        for src, want in cases.items():
            self.assertEqual(display_name(src, kind="track"), want, src)

    def test_working_mono_version_is_kept(self):
        name = "Stop That Tram (Working Mono Version)"
        self.assertEqual(display_name(name, kind="track"), name)
        self.assertEqual(display_name(name, kind="album"), name)

    def test_deluxe_and_anniversary_are_not_in_album_strip_set(self):
        self.assertNotIn(KIND_DELUXE, ALBUM_STRIP_KINDS)
        self.assertNotIn(KIND_ANNIVERSARY, ALBUM_STRIP_KINDS)
        self.assertIn(KIND_DELUXE, TRACK_STRIP_KINDS)
        self.assertIn(KIND_ANNIVERSARY, TRACK_STRIP_KINDS)

    def test_never_writes_tags_or_files(self):
        src = (ROOT / "capstan-ui/capstan_ui/display_trim.py").read_text()
        tree = ast.parse(src)
        writes = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {"write_text", "write_bytes", "write"}:
                    writes.append(node.func.attr)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and "w" in str(kw.value.value):
                        writes.append("open")
        self.assertEqual(writes, [])


class WiringTests(unittest.TestCase):
    def test_nowplaying_keeps_raw_and_exposes_display(self):
        np = NowPlaying(title="Sailors Of Swing (2022 Remaster)",
                        album="Murmur For Nothing (2022 Remaster)")
        self.assertEqual(np.title, "Sailors Of Swing (2022 Remaster)")
        self.assertEqual(np.album, "Murmur For Nothing (2022 Remaster)")
        self.assertEqual(np.display_title, "Sailors Of Swing")
        self.assertEqual(np.display_album, "Murmur For Nothing")

    def test_sort_uses_trimmed_album_and_ignores_the(self):
        a = {"title": "The Belfries 1962 – 1966 (2023 Edition)", "artist": "The Belfries", "year": 2023}
        b = {"title": "Abbot Lane", "artist": "The Belfries", "year": 1969}
        # trimmed "The Belfries 1962..." still ignores leading The; Abbot Lane sorts first by title
        ka = album_sort_key(a, "title")
        kb = album_sort_key(b, "title")
        self.assertLess(kb, ka)
        self.assertTrue(sort_name(display_name(a["title"], kind="album")).startswith("belfries"))

    def test_search_matches_original_internally_and_displays_trimmed(self):
        albums = [{"title": "Murmur For Nothing (2022 Remaster)", "artist": "Dorne Spirals"}]
        tracks = [{"title": "Sailors Of Swing (2022 Remaster)", "artist": "Dorne Spirals",
                   "album": "Murmur For Nothing (2022 Remaster)"}]
        by_trim = run("murmur for nothing", [], albums, tracks)
        self.assertEqual(by_trim["albums"][0]["label"], "Murmur For Nothing")
        by_orig = run("2022 remaster", [], albums, tracks)
        self.assertEqual(len(by_orig["albums"]), 1)
        self.assertEqual(by_orig["albums"][0]["label"], "Murmur For Nothing")
        self.assertEqual(by_orig["tracks"][0]["label"], "Sailors Of Swing")
        self.assertEqual(by_orig["tracks"][0]["album"], "Murmur For Nothing")
        # match() still sees the original as a secondary field
        self.assertIsNotNone(match("remaster", "Murmur For Nothing", ("Dorne Spirals", "Murmur For Nothing (2022 Remaster)")))


if __name__ == "__main__":
    unittest.main()
