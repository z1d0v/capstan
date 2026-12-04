#!/usr/bin/env python3
"""Quality detection: why tracks came out 'unknown' and the defensive fixes (package t)."""
from __future__ import annotations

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


def flac_bytes(rate=44100, depth=16, ch=2, samples=441000) -> bytes:
    si = bytearray(34)
    struct.pack_into(">HH", si, 0, 4096, 4096)
    v = (rate << 44) | ((ch - 1) << 41) | ((depth - 1) << 36) | samples
    si[10:18] = v.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(si).to_bytes(3, "big") + bytes(si) + b"\x00" * 64


def id3(size=300) -> bytes:
    frame = b"TIT2" + (size - 10).to_bytes(4, "big") + b"\x00\x00" + b"\x03" + b"x" * (size - 11)
    syn = len(frame)
    ss = bytes([(syn >> 21) & 0x7F, (syn >> 14) & 0x7F, (syn >> 7) & 0x7F, syn & 0x7F])
    return b"ID3\x03\x00\x00" + ss + frame


def wav_bytes(rate=48000, depth=24, ch=2) -> bytes:
    fmt = struct.pack("<HHIIHH", 1, ch, rate, rate * ch * depth // 8, ch * depth // 8, depth)
    data = b"\x00" * 600
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def alac_m4a(rate=96000, depth=24, entry_bits=16, art_bytes=0) -> bytes:
    cookie = struct.pack(">IBBBBBBHIII", 4096, 0, depth, 40, 10, 14, 2, 255, 0, 0, rate)
    alac_atom = box(b"alac", b"\x00\x00\x00\x00" + cookie)
    # AudioSampleEntry: reserved(6) dref(2) reserved(8) ch(2) bits(2) pre(2) res(2) rate 16.16 (overflows > 65535)
    entry = box(b"alac", b"\x00" * 6 + b"\x00\x01" + b"\x00" * 8 + struct.pack(">HHHHI", 2, entry_bits, 0, 0, (rate & 0xFFFF) << 16) + alac_atom)
    stsd = box(b"stsd", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + entry)
    mdhd = box(b"mdhd", b"\x00" * 12 + struct.pack(">II", rate, rate * 60) + b"\x00" * 4)
    trak = box(b"trak", box(b"mdia", mdhd + box(b"minf", box(b"stbl", stsd))))
    udta = box(b"udta", box(b"meta", b"\x00\x00\x00\x00" + box(b"ilst", box(b"covr", box(b"data", b"\x00" * 8 + b"\xff" * art_bytes)))))
    return box(b"ftyp", b"M4A \x00\x00\x00\x00") + box(b"moov", trak + udta) + box(b"mdat", b"\x00" * 64)


def ape_bytes(rate=44100, depth=16, ch=2) -> bytes:
    desc = b"MAC " + struct.pack("<HH", 3990, 0) + struct.pack("<I", 52) + b"\x00" * 40
    hdr = struct.pack("<HHIIIHHI", 2000, 0, 73728, 1000, 10, depth, ch, rate)
    return desc + hdr + b"\x00" * 64


class QualityOfTests(unittest.TestCase):
    def test_full_headers(self):
        self.assertEqual(probe.quality_of({"codec": "FLAC", "rate": 44100, "bit_depth": 16, "source": "header"}), "cd")
        self.assertEqual(probe.quality_of({"codec": "FLAC", "rate": 44100, "bit_depth": 24, "source": "header"}), "hires")
        self.assertEqual(probe.quality_of({"codec": "WAV", "rate": 96000, "bit_depth": 16, "source": "header"}), "hires")
        self.assertEqual(probe.quality_of({"codec": "DSF", "rate": 2822400, "source": "header"}), "dsd")
        self.assertEqual(probe.quality_of({"codec": "MP3", "source": "extension"}), "lossy")

    def test_partial_headers_are_classified(self):
        self.assertEqual(probe.quality_of({"codec": "ALAC", "rate": 44100, "source": "header"}), "cd")
        self.assertEqual(probe.quality_of({"codec": "ALAC", "rate": 88200, "source": "header"}), "hires")
        self.assertEqual(probe.quality_of({"codec": "FLAC", "bit_depth": 24, "source": "header"}), "hires")
        self.assertEqual(probe.quality_of({"codec": "FLAC", "bit_depth": "16", "source": "header"}), "cd")

    def test_unknown_only_without_values(self):
        self.assertEqual(probe.quality_of({"codec": "FLAC", "source": "extension"}), "unknown")
        self.assertEqual(probe.quality_of({"codec": "M4A", "source": "header"}), "unknown")
        self.assertEqual(probe.quality_of({"codec": "FLAC", "rate": -5, "bit_depth": 999, "source": "header"}), "unknown")


class HeaderTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def write(self, name, data):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    def probe(self, name, data):
        p = self.write(name, data)
        rec = probe.probe_file(p, Path(p).suffix.lower())
        return rec, probe.quality_of(rec)

    def test_flac_with_id3v2_in_front(self):
        rec, q = self.probe("a.flac", id3() + flac_bytes(96000, 24))
        self.assertEqual((rec["rate"], rec["bit_depth"], rec["source"], q), (96000, 24, "header", "hires"))

    def test_flac_plain(self):
        rec, q = self.probe("b.flac", flac_bytes())
        self.assertEqual((rec["rate"], rec["bit_depth"], q), (44100, 16, "cd"))

    def test_alac_cookie_bit_depth_and_high_rate(self):
        rec, q = self.probe("c.m4a", alac_m4a(96000, 24, entry_bits=16))
        self.assertEqual((rec["codec"], rec["rate"], rec["bit_depth"], q), ("ALAC", 96000, 24, "hires"))

    def test_alac_with_artwork_bigger_than_read_window(self):
        rec, q = self.probe("d.m4a", alac_m4a(44100, 16, art_bytes=3 * 1024 * 1024))
        self.assertEqual((rec["codec"], rec["rate"], rec["bit_depth"], q), ("ALAC", 44100, 16, "cd"))

    def test_ape(self):
        rec, q = self.probe("e.ape", ape_bytes())
        self.assertEqual((rec["codec"], rec["rate"], rec["bit_depth"], q), ("APE", 44100, 16, "cd"))
        rec, q = self.probe("f.ape", id3() + ape_bytes(96000, 24))
        self.assertEqual(q, "hires")

    def test_wrong_extension_sniffed_by_magic(self):
        rec, q = self.probe("g.flac", wav_bytes(48000, 24))
        self.assertEqual((rec["codec"], rec["rate"], q), ("WAV", 48000, "hires"))

    def test_garbage_stays_unknown_with_reason(self):
        p = self.write("h.flac", b"\x00" * 4096)
        rec = probe.probe_file(p, ".flac")
        self.assertEqual(probe.quality_of(rec), "unknown")
        self.assertIn("header not recognised", probe.unknown_reason(p, rec))
        p = self.write("._h.flac", b"\x00\x05\x16\x07" + b"\x00" * 4092)
        self.assertIn("AppleDouble", probe.unknown_reason(p))

    def test_id3v2_size_is_synchsafe(self):
        # tags >= 128 bytes were mis-sized before (bytes masked but not shifted by 7)
        frame = b"TIT2" + (6).to_bytes(4, "big") + b"\x00\x00" + b"\x03Hello"
        pad = b"\x00" * 400
        tag = frame + pad
        n = len(tag)
        ss = bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])
        mp3 = b"ID3\x03\x00\x00" + ss + tag + b"\xff\xfb\x90\x64" + b"\x00" * 600
        rec, q = self.probe("i.mp3", mp3)
        self.assertEqual((rec.get("title"), rec.get("rate"), q), ("Hello", 44100, "lossy"))

    def test_walk_skips_appledouble(self):
        self.write("Album/01.flac", flac_bytes())
        self.write("Album/._01.flac", b"\x00\x05\x16\x07" + b"\x00" * 4092)
        names = [Path(p).name for p, _ in probe.walk_audio([str(self.dir)])]
        self.assertEqual(names, ["01.flac"])


class ReprobeTests(unittest.TestCase):
    def test_new_prober_reclassifies_unchanged_unknown_tracks(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            music = d / "Music" / "A"
            music.mkdir(parents=True)
            (music / "01.flac").write_bytes(id3() + flac_bytes(44100, 16))
            (music / "._01.flac").write_bytes(b"\x00\x05\x16\x07" + b"\x00" * 4092)
            kw = dict(db_path=str(d / "l.db"), stats_path=str(d / "s.json"), art_cache=str(d / "art"))
            with LibraryIndex(**kw, roots=[str(d / "Music")]) as idx:
                idx.scan()
            # simulate an index written by the old prober
            con = sqlite3.connect(d / "l.db")
            con.execute("UPDATE tracks SET quality='unknown', sample_rate=NULL, bit_depth=NULL")
            con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('probe_version', '2')")
            con.commit()
            con.close()
            with LibraryIndex(**kw, roots=[str(d / "Music")]) as idx:
                self.assertEqual(idx.unknown_report()["unknown"], 1)
                res = idx.scan()
                self.assertEqual(res["tracks"], 1)  # the ._ sidecar is not a track
                self.assertEqual(idx.unknown_report()["unknown"], 0)
                row = idx.conn.execute("SELECT quality, sample_rate, bit_depth FROM tracks").fetchone()
                self.assertEqual(tuple(row), ("cd", 44100, 16))


if __name__ == "__main__":
    unittest.main()
