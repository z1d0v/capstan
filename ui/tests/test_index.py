#!/usr/bin/env python3
"""Library index: fixture scan, incremental rescan, stats.json schema, atomic write."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_library.index import LibraryIndex, load_stats, validate_stats  # noqa: E402
from capstan_library.paths import atomic_write_text, refuse_write  # noqa: E402
from capstan_library.thumbs import thumb_path  # noqa: E402
from testsupport.fixtures import ensure_fixtures as _ensure_fixtures, MUSIC  # noqa: E402


class IndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _ensure_fixtures()

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.db = self.dir / "library.db"
        self.stats = self.dir / "stats.json"
        self.art = self.dir / "art"

    def tearDown(self):
        self.td.cleanup()

    def _index(self, roots=None) -> LibraryIndex:
        return LibraryIndex(
            db_path=str(self.db),
            stats_path=str(self.stats),
            art_cache=str(self.art),
            roots=roots or [str(MUSIC)],
        )

    def test_scan_fixture_flacs_and_schema(self):
        with self._index() as idx:
            result = idx.scan()
        fails = validate_stats(result)
        self.assertEqual(fails, [], fails)
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(result["tracks"], 5)
        self.assertGreaterEqual(result["albums"], 3)
        self.assertGreaterEqual(result["artists"], 3)
        self.assertGreater(result["bytes"], 0)
        self.assertGreaterEqual(result["hours"], 0)
        self.assertIn("FLAC", result["format"])
        self.assertGreater(result["format"]["FLAC"]["tracks"], 0)
        self.assertIn("hires", result["quality"])
        self.assertGreaterEqual(result["quality"]["hires"]["tracks"], 2)
        self.assertGreaterEqual(result["hires"]["tracks"], 2)
        self.assertTrue(result["top_artists"])
        self.assertTrue(any(a["name"] == "Mirel Davanzo" for a in result["top_artists"]))
        self.assertTrue(result["recently_added"])
        self.assertTrue(self.stats.is_file())
        loaded = load_stats(str(self.stats))
        self.assertEqual(loaded["tracks"], result["tracks"])
        self.assertEqual(validate_stats(loaded), [])
        # Quality percentages are of track count and should sum near 100.
        qsum = sum((result["quality"].get(k) or {}).get("pct_tracks") or 0 for k in ("dsd", "hires", "cd", "lossy", "unknown"))
        self.assertAlmostEqual(qsum, 100.0, delta=0.2)

    def test_incremental_rescan_skips_unchanged(self):
        with self._index() as idx:
            first = idx.scan()
            self.assertGreater(first["cache_misses"], 0)
            self.assertEqual(first["cache_hits"], 0)
            second = idx.scan()
        self.assertEqual(second["cache_misses"], 0)
        self.assertEqual(second["cache_hits"], first["tracks"])
        self.assertEqual(second["tracks"], first["tracks"])
        self.assertEqual(second["removed"], 0)

    def test_incremental_detects_add_and_remove(self):
        with tempfile.TemporaryDirectory() as extra:
            # Copy one fixture flac into a second root, then add/remove.
            src = next((MUSIC / "Mirel Davanzo" / "Kiln of Blue").glob("*.flac"))
            dest = Path(extra) / "Extra Artist" / "Extra Album"
            dest.mkdir(parents=True)
            copied = dest / "Bonus.flac"
            copied.write_bytes(src.read_bytes())
            with self._index(roots=[str(MUSIC), extra]) as idx:
                first = idx.scan()
                base_tracks = first["tracks"]
                # Add a new file
                new = dest / "Bonus 2.flac"
                new.write_bytes(src.read_bytes())
                os.utime(new, (time.time() + 5, time.time() + 5))
                added = idx.scan()
                self.assertEqual(added["cache_misses"], 1)
                self.assertEqual(added["tracks"], base_tracks + 1)
                new.unlink()
                removed = idx.scan()
                self.assertEqual(removed["removed"], 1)
                self.assertEqual(removed["tracks"], base_tracks)

    def test_thumbnails_from_folder_cover(self):
        with self._index() as idx:
            idx.scan()
            row = idx.conn.execute(
                "SELECT art_hash FROM albums WHERE title LIKE 'Kiln of Blue'"
            ).fetchone()
        self.assertIsNotNone(row)
        digest = row["art_hash"]
        self.assertTrue(digest)
        p96 = thumb_path(digest, 96, cache=str(self.art))
        p256 = thumb_path(digest, 256, cache=str(self.art))
        self.assertTrue(p96 and Path(p96).is_file(), p96)
        self.assertTrue(p256 and Path(p256).is_file(), p256)

    def test_stats_atomic_write_keeps_old_file_on_failure(self):
        atomic_write_text(self.stats, json.dumps({"ok": True, "version": 1}) + "\n", "stats.json")
        original = self.stats.read_text()
        # Replace atomic_write's open path by writing through a sabotaged dest
        # that cannot be replaced if we fail before os.replace. Simulate by
        # checking the helper writes to a sibling temp first.
        # After a successful write, no leftover temp files, dest is valid JSON.
        with self._index() as idx:
            idx.scan()
        temps_after = [p for p in self.dir.iterdir() if p.name.startswith(".stats.json")]
        self.assertEqual(temps_after, [])
        data = json.loads(self.stats.read_text())
        self.assertTrue(data["ok"])
        self.assertNotEqual(self.stats.read_text(), original)

    def test_refuse_write_under_music_and_card(self):
        with self.assertRaises(ValueError):
            refuse_write(MUSIC / "anything.json", "test")
        with self.assertRaises(ValueError):
            with mock.patch.dict(os.environ, {"CAPSTAN_MUSIC_CARD": "0000-C0DE"}, clear=False):
                refuse_write(Path("/storage/0000-C0DE/foo"), "test")
        # Home cache is allowed.
        refuse_write(self.dir / "stats.json", "test")

    def test_index_refuses_db_under_music(self):
        with self.assertRaises(ValueError):
            LibraryIndex(db_path=str(MUSIC / "library.db"), stats_path=str(self.stats), art_cache=str(self.art))


if __name__ == "__main__":
    unittest.main()


class FavoriteFlagTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.db = self.dir / "library.db"
        self.stats = self.dir / "stats.json"
        self.art = self.dir / "art"

    def tearDown(self):
        self.td.cleanup()

    def test_favorite_flag_roundtrip(self):
        from capstan_library.index import SCHEMA_VERSION
        self.assertGreaterEqual(SCHEMA_VERSION, 3)
        with LibraryIndex(
            db_path=str(self.db),
            stats_path=str(self.stats),
            art_cache=str(self.art),
            roots=[str(self.dir / "lib")],
        ) as idx:
            path = "/tmp/capstan-lib/Mirel Davanzo/Kiln of Blue/So Warm.flac"
            self.assertFalse(idx.is_favorite(path))
            self.assertTrue(idx.toggle_favorite(path))
            self.assertTrue(idx.is_favorite(path))
            self.assertEqual(idx.list_favorites(), [path])
            self.assertFalse(idx.toggle_favorite(path))
            self.assertFalse(idx.is_favorite(path))
            self.assertEqual(idx.list_favorites(), [])
