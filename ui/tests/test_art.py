"""Embedded and folder album art: ID3-prefixed FLAC, DSF trailing ID3, folder images."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_library.art import (  # noqa: E402
    embedded_pictures,
    folder_cover,
    pick_picture,
)
from capstan_library.index import LibraryIndex  # noqa: E402

JPEG = b"\xff\xd8\xff\xdb" + b"\x00" * 32 + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24

MUSIC = Path(__file__).resolve().parent / "Music"


def _synchsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def id3_apic(image: bytes, ptype: int = 3) -> bytes:
    payload = b"\x00" + b"image/jpeg\x00" + bytes([ptype]) + b"\x00" + image
    frame = b"APIC" + len(payload).to_bytes(4, "big") + b"\x00\x00" + payload
    return b"ID3\x03\x00\x00" + _synchsafe(len(frame)) + frame


def flac_picture(image: bytes, ptype: int = 3, last: bool = True) -> bytes:
    mime = b"image/jpeg"
    body = (
        ptype.to_bytes(4, "big")
        + len(mime).to_bytes(4, "big")
        + mime
        + (0).to_bytes(4, "big")
        + (0).to_bytes(16, "big")
        + len(image).to_bytes(4, "big")
        + image
    )
    kind = (0x80 if last else 0) | 6
    return b"fLaC" + bytes([kind]) + len(body).to_bytes(3, "big") + body


def minimal_dsf(id3: bytes, meta_off: int = 64) -> bytes:
    pad = meta_off - 28
    header = bytearray(28 + max(0, pad))
    header[0:4] = b"DSD "
    total = 28 + max(0, pad) + len(id3)
    header[12:20] = total.to_bytes(8, "little")
    header[20:28] = meta_off.to_bytes(8, "little")
    return bytes(header[:meta_off]) + id3


class EmbeddedArtTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_flac_with_leading_id3_picture_block(self):
        # ID3 with no APIC, then a FLAC PICTURE block.
        path = self.dir / "lead.flac"
        path.write_bytes(id3_apic(b"not-an-image")[:10] + b"\x00" * 8 + flac_picture(JPEG))
        # The short dummy above may not be a valid ID3 size. Build it properly:
        empty_id3 = b"ID3\x03\x00\x00" + _synchsafe(0)
        path.write_bytes(empty_id3 + flac_picture(JPEG))
        pics = embedded_pictures(str(path))
        picked = pick_picture(pics)
        self.assertIsNotNone(picked)
        blob, mime = picked
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(blob.startswith(b"\xff\xd8\xff"))

    def test_flac_leading_id3_apic(self):
        path = self.dir / "apic.flac"
        path.write_bytes(id3_apic(JPEG) + b"fLaC" + bytes([0x80]) + b"\x00\x00\x00")
        pics = embedded_pictures(str(path))
        picked = pick_picture(pics)
        self.assertIsNotNone(picked)
        self.assertTrue(picked[0].startswith(b"\xff\xd8\xff"))

    def test_dsf_trailing_id3(self):
        path = self.dir / "track.dsf"
        path.write_bytes(minimal_dsf(id3_apic(JPEG), meta_off=80))
        pics = embedded_pictures(str(path))
        picked = pick_picture(pics)
        self.assertIsNotNone(picked, pics)
        self.assertTrue(picked[0].startswith(b"\xff\xd8\xff"))

    def test_dsf_no_metadata_pointer(self):
        path = self.dir / "bare.dsf"
        buf = bytearray(64)
        buf[0:4] = b"DSD "
        buf[12:20] = (64).to_bytes(8, "little")
        # offset 20 stays 0
        path.write_bytes(bytes(buf))
        self.assertEqual(embedded_pictures(str(path)), [])


class FolderCoverTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name) / "Mirel Davanzo" / "Kiln of Blue"
        self.dir.mkdir(parents=True)

    def tearDown(self):
        self.td.cleanup()

    def test_prefers_cover_any_extension(self):
        (self.dir / "scan.jpg").write_bytes(JPEG)
        (self.dir / "Cover.PNG").write_bytes(PNG)
        got = folder_cover(str(self.dir / "track.flac"))
        self.assertEqual(Path(got).name.lower(), "cover.png")

    def test_artist_album_name(self):
        (self.dir / "Mirel Davanzo - Kiln of Blue.jpg").write_bytes(JPEG)
        got = folder_cover(str(self.dir / "track.flac"), artist="Mirel Davanzo", album="Kiln of Blue")
        self.assertIn("Mirel Davanzo - Kiln of Blue", Path(got).name)

    def test_single_image(self):
        (self.dir / "scan_2024.jpg").write_bytes(JPEG)
        got = folder_cover(str(self.dir))
        self.assertTrue(got.endswith("scan_2024.jpg"))

    def test_largest_when_several(self):
        (self.dir / "small.jpg").write_bytes(JPEG)
        (self.dir / "large.jpg").write_bytes(JPEG + b"\x00" * 4000)
        got = folder_cover(str(self.dir))
        self.assertTrue(got.endswith("large.jpg"))


def _quiet_ffmpeg(test: unittest.TestCase) -> None:
    """The fixtures hold deliberately broken image bytes; keep ffmpeg's decode
    errors out of the test log (the conversion itself still runs)."""
    import subprocess
    from unittest import mock

    real = subprocess.run

    def run(*a, **kw):
        kw.setdefault("stderr", subprocess.DEVNULL)
        return real(*a, **kw)

    patch = mock.patch("capstan_library.thumbs.subprocess.run", run)
    patch.start()
    test.addCleanup(patch.stop)


class MissingArtRetryTests(unittest.TestCase):
    def setUp(self):
        _quiet_ffmpeg(self)
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.music = self.root / "lib" / "Artist" / "Album"
        self.music.mkdir(parents=True)
        src = MUSIC / "Mirel Davanzo" / "Kiln of Blue" / "So Warm.flac"
        self.track = self.music / "So Warm.flac"
        shutil.copy(src, self.track)
        # Keep mtime stable across later cover writes.
        os.utime(self.track, (1_700_000_000, 1_700_000_000))
        self.art = self.root / "art"
        self.db = self.root / "library.db"
        self.stats = self.root / "stats.json"

    def tearDown(self):
        self.td.cleanup()

    def _index(self):
        return LibraryIndex(
            db_path=str(self.db),
            stats_path=str(self.stats),
            art_cache=str(self.art),
            roots=[str(self.root / "lib")],
        )

    def test_rescan_picks_up_folder_image_without_touching_the_file(self):
        with self._index() as idx:
            idx.scan()
            row = idx.conn.execute("SELECT art_hash FROM tracks").fetchone()
            self.assertIsNone(row["art_hash"])
            mtime = self.track.stat().st_mtime
            (self.music / "front.png").write_bytes(PNG * 8)
            # Audio file must not look changed:
            os.utime(self.track, (mtime, mtime))
            second = idx.scan()
            row = idx.conn.execute("SELECT art_hash FROM tracks").fetchone()
            self.assertTrue(row["art_hash"], msg=f"expected art after retry, scan={second}")
            album = idx.conn.execute("SELECT art_hash FROM albums").fetchone()
            self.assertTrue(album["art_hash"])

    def test_clear_missing_art_nulls_gone_thumbs(self):
        with self._index() as idx:
            (self.music / "cover.jpg").write_bytes(JPEG * 20)
            idx.scan()
            row = idx.conn.execute("SELECT art_hash FROM tracks").fetchone()
            digest = row["art_hash"]
            self.assertTrue(digest)
            # Wipe the thumbnail files as if the cache was emptied.
            for child in self.art.iterdir():
                child.unlink()
            n = idx.clear_missing_art()
            self.assertGreater(n, 0)
            row = idx.conn.execute("SELECT art_hash FROM tracks").fetchone()
            self.assertIsNone(row["art_hash"])


if __name__ == "__main__":
    unittest.main()
