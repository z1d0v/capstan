"""Artist bios and album notes must not refer to the user's own library."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRS = [ROOT / "capstan-player/data/bios", ROOT / "capstan-player/data/albums",
        ROOT / "tools/sync-assets/bios", ROOT / "tools/sync-assets/albums",
        ROOT / "tests/fixtures/notes/bios"]
BAD = re.compile(
    r"\b(librar(y|ies)|collection|you have|you own|you['’]ve|your (library|albums?|collection|copy|edition)"
    r"|(we|i) (have|hold)|(is|are) in (this|the|your) (library|collection)|this (library|collection)"
    r"|personal)\b", re.I)


def texts(d: dict):
    for k in ("bio", "notes", "facts"):
        if isinstance(d.get(k), str):
            yield k, d[k]
    for p in d.get("paragraphs") or []:
        yield "paragraphs", p


class NotesNeutral(unittest.TestCase):
    def test_no_library_phrasing(self):
        bad, n = [], 0
        for folder in DIRS:
            for f in sorted(folder.glob("*.json")):
                if f.name == "index.json":
                    continue
                n += 1
                for k, t in texts(json.loads(f.read_text(encoding="utf-8"))):
                    m = BAD.search(t)
                    if m:
                        bad.append(f"{f.relative_to(ROOT)} [{k}]: …{t[max(0, m.start()-30):m.end()+30]}…")
        self.assertGreater(n, 0)
        self.assertEqual(bad, [], "\n".join(bad))

    def test_detector_catches_examples(self):
        for s in ("In this library, start with X.", "Two of their albums are in this library.",
                  "You have three albums.", "This collection holds it.", "your library"):
            self.assertTrue(BAD.search(s), s)
        self.assertFalse(BAD.search("Start with Lantern, then Here Comes Your Bus."))


if __name__ == "__main__":
    unittest.main()
