"""Bio/album overlap rule: the checker, and the bundled data obeys it."""
from __future__ import annotations

import sys
from pathlib import Path as _Path

_T = _Path(__file__).resolve().parent
for _p in (str(_T.parent), str(_T)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import unittest

from capstan_library_tools.overlap import check_dir, is_flagged, pair_score

DATA = _T.parents[2] / "capstan-player" / "data"


class OverlapTests(unittest.TestCase):
    def test_repeated_sentence_is_flagged(self):
        bio = "Parts of it were recorded at home, with arrangements left free to follow each song."
        note = "Parts of the record were made at home, and the arrangements are left free to follow each track."
        self.assertTrue(is_flagged(pair_score(bio, note, "7 de Junho")))

    def test_shared_ngrams_are_flagged(self):
        bio = "Olof Hallvardsen recorded the sides analog for Quietude."
        note = "Olof Hallvardsen recorded the nights analog for Quietude in December 1976."
        self.assertTrue(is_flagged(pair_score(bio, note)))

    def test_clean_pair_passes_and_title_pointer_is_allowed(self):
        bio = "Mirel Davanzo is a central figure in modal jazz. In this library, start with Kiln of Blue."
        note = "Kiln of Blue was built on spare sketches at Lanterna's Pier Street Studio in March 1959."
        self.assertFalse(is_flagged(pair_score(bio, note, "Kiln Of Blue")))

    def test_bundled_data_has_no_overlap(self):
        n, flagged = check_dir(DATA)
        # The public tree ships a small invented sample (tools/sync-assets);
        # the dev tree carries the full set of notes.
        public_sample = (DATA / "bios" / "fixture-trio.json").is_file()
        self.assertGreater(n, 0 if public_sample else 20)
        self.assertEqual(flagged, [], "\n".join(flagged))


if __name__ == "__main__":
    unittest.main()
