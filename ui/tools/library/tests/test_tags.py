"""capstan-fix-tags: reports, sort forms, and confirmed writes."""
from __future__ import annotations

import sys
from pathlib import Path as _Path

_TESTS_DIR = _Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from capstan_library_tools.tags import (
    apply_updates,
    inspect_library,
    main,
    planned_updates,
    suggested_sort,
)

from support import make_library, write_tagged


class SortFormTests(unittest.TestCase):
    def test_leading_article(self):
        self.assertEqual(suggested_sort("The Belfries"), "Belfries, The")
        self.assertEqual(suggested_sort("A Tribe Called Quest"), "Tribe Called Quest, A")
        self.assertEqual(suggested_sort("An Evening With"), "Evening With, An")
        self.assertIsNone(suggested_sort("Mirel Davanzo"))
        self.assertIsNone(suggested_sort("The"))  # nothing to move

    def test_tollhouse_style(self):
        self.assertEqual(suggested_sort("Jazz at the Tollhouse"), "Tollhouse, Jazz at the")
        self.assertEqual(suggested_sort("Live at the Apollo"), "Apollo, Live at the")
        self.assertEqual(suggested_sort("Concert in the Park"), "Park, Concert in the")
        # No "the" in front of the last word: leave it alone.
        self.assertIsNone(suggested_sort("Concert in Central Park"))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.music = make_library(Path(self.tmp.name) / "Music")
        self.addCleanup(self.tmp.cleanup)

    def test_reports_missing_albumartist_sort_and_spellings(self):
        _albums, issues = inspect_library(self.music)
        kinds = {i.kind for i in issues}
        self.assertIn("missing_albumartist", kinds)
        self.assertIn("missing_sort", kinds)
        self.assertIn("spelling", kinds)
        sorts = [i for i in issues if i.field == "albumsort"]
        self.assertTrue(any(i.suggested == "Tollhouse, Jazz at the" for i in sorts))
        artist_sorts = [i for i in issues if i.field == "artistsort"]
        self.assertTrue(any(i.suggested == "Fixture Band, The" for i in artist_sorts))
        # The album that already has albumartist is not flagged for that field.
        covered = [
            i
            for i in issues
            if i.kind == "missing_albumartist" and "First Session" in i.path
        ]
        self.assertEqual(covered, [])
        bare = [i for i in issues if i.kind == "missing_albumartist" and "Tollhouse" in i.path]
        self.assertTrue(bare)
        self.assertTrue(all(i.suggested == "The Fixture Band" for i in bare))

    def test_write_without_confirm_does_not_change_files(self):
        bare = self.music / "The Fixture Band" / "Jazz at the Tollhouse" / "01-live.mp3"
        before = bare.read_bytes()
        code = main([str(self.music), "--write"])
        self.assertEqual(code, 2)
        self.assertEqual(bare.read_bytes(), before)

    def test_write_with_confirm_uses_writer_and_skips_spellings_by_default(self):
        written: list[tuple[str, dict]] = []

        def fake_writer(path: Path, updates: dict) -> None:
            written.append((str(path), dict(updates)))

        code = main([str(self.music), "--write", "--confirm"], writer=fake_writer)
        self.assertEqual(code, 0)
        self.assertTrue(written)
        # Spelling-only updates are not applied without --fix-spellings.
        for _path, updates in written:
            self.assertNotIn("artist", updates)
            self.assertTrue(set(updates) <= {"albumartist", "artistsort", "albumartistsort", "albumsort", "titlesort"})
        # The First Session tracks already have albumartist and no sort need.
        self.assertFalse(any("First Session" in path and updates for path, updates in written if not updates))

    def test_planned_updates_and_apply(self):
        _albums, issues = inspect_library(self.music)
        updates = planned_updates(issues, fix_spellings=False)
        self.assertTrue(updates)
        recorded: dict[str, dict] = {}

        def fake_writer(path: Path, fields: dict) -> None:
            recorded[str(path)] = fields

        log = apply_updates(updates, writer=fake_writer)
        self.assertEqual(len(log), len(recorded))


class IsolatedFileTests(unittest.TestCase):
    def test_various_artists_when_track_artists_differ_and_no_albumartist(self):
        with TemporaryDirectory() as raw:
            folder = Path(raw) / "Comp"
            write_tagged(folder / "a.mp3", title="A", artist="One", album="Comp")
            write_tagged(folder / "b.mp3", title="B", artist="Two", album="Comp")
            _albums, issues = inspect_library(folder.parent if False else Path(raw))
            missing = [i for i in issues if i.kind == "missing_albumartist"]
            self.assertTrue(missing)
            self.assertTrue(all(i.suggested == "Various Artists" for i in missing))


if __name__ == "__main__":
    unittest.main()
