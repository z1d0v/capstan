"""DSF ID3 tags and track/disc numbers in the library index; stable album order.

Synthetic files only (invented names). Clinch!-style DSFs ("01 - Title.dsf"
with an ID3 tag but a header-only prober) used to index with no title and
no number, so the album page showed file-name titles in tie order."""
from __future__ import annotations

import io
import sqlite3
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_library import probe  # noqa: E402
from capstan_library.index import LibraryIndex  # noqa: E402


def _ss(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def id3(frames: dict[str, str], ver: int = 3) -> bytes:
    body = b""
    for fid, text in frames.items():
        payload = b"\x03" + text.encode("utf-8")
        size = _ss(len(payload)) if ver >= 4 else struct.pack(">I", len(payload))
        body += fid.encode() + size + b"\x00\x00" + payload
    return b"ID3" + bytes([ver, 0, 0]) + _ss(len(body)) + body


def dsf(tag: bytes | None, *, bad_ptr: int | None = None, rate=2822400, samples=2822400 * 3) -> bytes:
    fmt = b"fmt " + struct.pack("<Q", 52) + struct.pack("<I", 1) + struct.pack("<I", 0) + struct.pack("<I", 2) \
        + struct.pack("<I", 2) + struct.pack("<I", rate) + struct.pack("<I", 1) + struct.pack("<Q", samples) \
        + struct.pack("<I", 4096) + b"\x00" * 4
    data = b"data" + struct.pack("<Q", 12 + 16) + b"\x00" * 16
    audio_end = 28 + len(fmt) + len(data)
    ptr = (audio_end if tag else 0) if bad_ptr is None else bad_ptr
    total = audio_end + (len(tag) if tag else 0)
    head = b"DSD " + struct.pack("<Q", 28) + struct.pack("<Q", total) + struct.pack("<Q", ptr)
    return head + fmt + data + (tag or b"")


class ProbeTests(unittest.TestCase):
    def test_dsf_id3_title_numbers_artist_album(self):
        tag = id3({"TIT2": "Harbour Lights", "TRCK": "07/12", "TPOS": "1/2", "TPE1": "Invented Singer",
                   "TALB": "Invented Album", "TPE2": "Invented Band"})
        rec = probe.parse_dsf(io.BytesIO(dsf(tag)))
        self.assertTrue(rec["dsd"])
        self.assertAlmostEqual(rec["duration_s"], 3.0, places=3)
        self.assertEqual(rec["title"], "Harbour Lights")
        self.assertEqual(rec["track_no"], 7)
        self.assertEqual(rec["disc_no"], 1)
        self.assertEqual(rec["artist"], "Invented Singer")
        self.assertEqual(rec["albumartist"], "Invented Band")
        self.assertEqual(rec["album"], "Invented Album")

    def test_id3v24(self):
        rec = probe.parse_dsf(io.BytesIO(dsf(id3({"TIT2": "Low Tide", "TRCK": "3"}, ver=4))))
        self.assertEqual((rec["title"], rec["track_no"]), ("Low Tide", 3))

    def test_missing_or_invalid_tags_keep_header_facts(self):
        cases = {
            "no tag": dsf(None),
            "pointer past end": dsf(None, bad_ptr=10 ** 9),
            "pointer into header": dsf(None, bad_ptr=12),
            "garbage at pointer": dsf(b"NOTANID3TAGATALL"),
            "truncated tag": dsf(id3({"TIT2": "Cut Off Title"})[:16]),
            "oversized frame": dsf(b"ID3\x03\x00\x00" + _ss(20) + b"TIT2\x7f\xff\xff\xff\x00\x00\x03abc"),
            "bad number": dsf(id3({"TIT2": "Ok", "TRCK": "side A"})),
        }
        for name, blob in cases.items():
            with self.subTest(name):
                rec = probe.parse_dsf(io.BytesIO(blob))
                self.assertIsNotNone(rec)
                self.assertTrue(rec["dsd"])
                self.assertAlmostEqual(rec["duration_s"], 3.0, places=3)
                self.assertNotIn("track_no", rec)

    def test_vorbis_and_leading_int(self):
        self.assertEqual(probe._tags({"TRACKNUMBER": "04", "DISCNUMBER": "2/3"}), {"track_no": 4, "disc_no": 2})
        for v, want in (("7", 7), ("07/12", 7), (" 3 of 9", 3), ("", 0), ("x", 0), ("0", 0), (None, 0)):
            self.assertEqual(probe._leading_int(v), want, v)


class IndexOrderTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.music = d / "Music"
        self.album = self.music / "Invented Band" / "Invented Album"
        self.album.mkdir(parents=True)
        self.kw = dict(db_path=str(d / "library.db"), stats_path=str(d / "stats.json"), art_cache=str(d / "art"),
                       roots=[str(self.music)])

    def tearDown(self):
        self.td.cleanup()

    def _titles(self):
        with LibraryIndex(**self.kw) as idx:
            idx.scan()
            return [(t["track_no"], t["title"]) for t in idx.list_tracks(album="Invented Album")]

    def test_dsf_album_in_track_order_with_tag_titles(self):
        names = ["Gull Song", "Northport", "Ferry Office", "Crane Weather", "Last Ferry", "Low Tide"]
        order = [4, 6, 2, 3, 5, 1]   # written out of order on purpose
        for name, n in zip(names, order):
            tag = id3({"TIT2": name, "TRCK": str(n), "TALB": "Invented Album", "TPE1": "Invented Band"})
            (self.album / f"{n:02d} - {name}.dsf").write_bytes(dsf(tag))
        got = self._titles()
        self.assertEqual([n for n, _ in got], [1, 2, 3, 4, 5, 6])
        self.assertEqual(got[0][1], "Low Tide")
        self.assertFalse([t for _, t in got if t[:2].isdigit()])

    def test_untagged_ties_fall_back_to_path_order(self):
        for n in (6, 7, 4, 1, 3, 2, 5):
            (self.album / f"{n:02d} - Untagged {n}.dsf").write_bytes(dsf(None))
        with LibraryIndex(**self.kw) as idx:
            idx.scan()
            paths = [Path(t["path"]).name for t in idx.list_tracks(artist=None, album=None)]
        self.assertEqual(paths, sorted(paths))

    def test_old_index_without_numbers_is_reprobed_once(self):
        tag = id3({"TIT2": "Low Tide", "TRCK": "2", "TALB": "Invented Album"})
        (self.album / "02 - Low Tide.dsf").write_bytes(dsf(tag))
        with LibraryIndex(**self.kw) as idx:
            idx.scan()
        # simulate an index written by probe v3: no numbers, no title, old version
        conn = sqlite3.connect(self.kw["db_path"])
        conn.execute("UPDATE tracks SET track_no = NULL, title = ''")
        conn.execute("UPDATE meta SET value = '3' WHERE key = 'probe_version'")
        conn.commit()
        conn.close()
        self.assertEqual(self._titles(), [(2, "Low Tide")])


if __name__ == "__main__":
    unittest.main()
