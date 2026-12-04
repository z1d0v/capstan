#!/usr/bin/env python3
"""Read-only header and tag probes for the AM2 library index.

Walks one or more roots and reads only file headers/tags. Never creates,
modifies, moves or deletes anything under the music roots. The SQLite
index and stats.json writer live in capstan_library.index; this module is
the ported parser from the Omalauncher library-stats scanner.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import time
from typing import Any

from .paths import music_card_note, music_card_uuid

VERSION = 4  # 4: track/disc numbers (Vorbis, ID3, MP4) and DSF ID3 tags; 3: ID3-prefixed FLAC, truncated moov, ALAC bit depth, APE, magic sniffing
AUDIO_EXT = {
    ".flac": "FLAC",
    ".wav": "WAV",
    ".aif": "AIFF",
    ".aiff": "AIFF",
    ".dsf": "DSF",
    ".dff": "DFF",
    ".mp3": "MP3",
    ".aac": "AAC",
    ".m4a": "M4A",  # refined to ALAC or AAC from the header
    ".mp4": "M4A",
    ".alac": "ALAC",
    ".ape": "APE",
    ".wma": "WMA",
    ".ogg": "OGG",
    ".oga": "OGG",
    ".opus": "OPUS",
}
LOSSY = {"MP3", "AAC", "WMA", "OGG", "OPUS", "HE-AAC"}
HEADER_CAP = 512 * 1024
DEFAULT_CACHE = os.path.expanduser("~/.local/share/capstan-player/probe-cache.json")
DEFAULT_ROOTS = [
    os.path.expanduser("~/Music/Library"),
    os.path.expanduser("~/Music"),
]
# On-device volume size comes from statvfs. The music-card UUID is resolved
# in paths (env, path.conf, then auto-detect); there is no built-in volume id.
# /storage/<FAT UUID> or a standard UUID, not emulated/self/sdcard.
_STORAGE_UUID_RE = re.compile(
    r"(?i)/(?:storage|mnt/media_rw)/([0-9A-F]{4}-[0-9A-F]{4}|[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12})(?:/|$)"
)

# ---- small binary helpers -------------------------------------------------


def _u32be(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 4], "big")


def _u32le(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 4], "little")


def _u16le(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 2], "little")


def _u16be(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 2], "big")


def _u64le(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 8], "little")


def _u64be(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 8], "big")


def _open_ro(path: str):
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOATIME", 0) | getattr(os, "O_CLOEXEC", 0))
    return os.fdopen(fd, "rb")


def _read(f, n: int) -> bytes:
    return f.read(n) or b""


def _seek(f, off: int, whence: int = os.SEEK_SET) -> None:
    f.seek(off, whence)


# ---- header parsers (read-only) ------------------------------------------


def _synchsafe(b: bytes) -> int:
    """ID3v2 28-bit synchsafe integer (7 bits per byte)."""
    v = 0
    for x in b[:4]:
        v = (v << 7) | (x & 0x7F)
    return v


def _skip_id3(f) -> int:
    """Offset just past any ID3v2 tag(s) at the start of the file (0 if none)."""
    off = 0
    for _ in range(4):  # some taggers stack more than one
        _seek(f, off)
        head = _read(f, 10)
        if len(head) < 10 or head[:3] != b"ID3":
            break
        size = _synchsafe(head[6:10])
        off += 10 + size + (10 if head[5] & 0x10 else 0)  # footer flag
    _seek(f, off)
    return off


def parse_flac(f) -> dict[str, Any] | None:
    hdr = _read(f, 4)
    if hdr[:3] == b"ID3":  # ID3v2 written in front of the FLAC stream (common taggers)
        _skip_id3(f)
        hdr = _read(f, 4)
    if hdr != b"fLaC":
        return None
    rec: dict[str, Any] = {"codec": "FLAC"}
    comments: dict[str, str] = {}
    for _ in range(64):
        block = _read(f, 4)
        if len(block) < 4:
            break
        last = block[0] & 0x80
        kind = block[0] & 0x7F
        size = int.from_bytes(b"\x00" + block[1:], "big")
        data = _read(f, size) if size else b""
        if kind == 0 and len(data) >= 18:  # STREAMINFO
            rec["rate"] = (int.from_bytes(data[10:13], "big") >> 4)
            rec["channels"] = ((data[12] >> 1) & 0x07) + 1
            rec["bit_depth"] = ((data[12] & 0x01) << 4 | (data[13] >> 4)) + 1
            total = int.from_bytes(b"\x00" + data[13:18], "big") & ((1 << 36) - 1)
            if rec["rate"]:
                rec["duration_s"] = total / rec["rate"]
        elif kind == 4 and len(data) >= 8:  # VORBIS_COMMENT
            comments.update(_vorbis_comment(data))
        if last:
            break
    rec.update(_tags(comments))
    return rec


def _vorbis_comment(data: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        vlen = _u32le(data, 0)
        off = 4 + vlen
        n = _u32le(data, off)
        off += 4
        for _ in range(min(n, 256)):
            if off + 4 > len(data):
                break
            L = _u32le(data, off)
            off += 4
            raw = data[off : off + L]
            off += L
            if b"=" in raw:
                k, _, v = raw.partition(b"=")
                out[k.decode("utf-8", "replace").upper()] = v.decode("utf-8", "replace")
    except Exception:
        return out
    return out


def parse_dsf(f) -> dict[str, Any] | None:
    hdr = _read(f, 28)
    if len(hdr) < 28 or hdr[:4] != b"DSD ":
        return None
    rec: dict[str, Any] = {"codec": "DSF"}
    # fmt chunk follows the DSD chunk of size at offset 12? DSF: 12..20 file size, then fmt at 28 typically.
    _seek(f, 28)
    fmt = _read(f, 52)
    if len(fmt) < 52 or fmt[:4] != b"fmt ":
        return rec
    # fmt chunk: name(4)+size(8)+version(4)+id(4)+ch_type(4)+channels(4)+rate(4)+bits(4)+samples(8)
    rec["channels"] = _u32le(fmt, 24) or None
    rec["rate"] = _u32le(fmt, 28) or None  # DSD bit rate, e.g. 2822400
    rec["bit_depth"] = 1
    samples = _u64le(fmt, 36)
    if rec["rate"]:
        rec["duration_s"] = samples / rec["rate"]
    rec["dsd"] = True
    rec.update(_tags(_dsf_id3(f, hdr)))
    return rec


def _dsf_id3(f, hdr: bytes) -> dict[str, str]:
    """ID3v2 tag of a DSF file: the DSD chunk's u64 at offset 20 points at it
    (0 = no tag). Read-only, bounded; a bad pointer or tag gives {}."""
    try:
        ptr = _u64le(hdr, 20)
        if not ptr or ptr < 28:
            return {}
        try:
            if ptr + 10 > _file_size(f):
                return {}
        except Exception:
            pass
        _seek(f, ptr)
        head = _read(f, 10)
        return _id3v2(f, head, base=ptr)
    except Exception:
        return {}


def parse_dff(f) -> dict[str, Any] | None:
    head = _read(f, 16)
    if len(head) < 16 or head[:4] != b"FRM8":
        return None
    rec: dict[str, Any] = {"codec": "DFF", "bit_depth": 1, "dsd": True}
    form = head[12:16]
    if form not in (b"DSD ", b"DST "):
        return rec
    # FRM8 (4) + size (8) + type (4) + chunks. size covers type+chunks.
    end = 12 + _u64be(head, 4)
    pos = 16
    data_bytes = 0
    channels = None
    while pos + 12 < min(end, HEADER_CAP * 2):
        _seek(f, pos)
        ch = _read(f, 12)
        if len(ch) < 12:
            break
        name = ch[:4]
        size = _u64be(ch, 4)
        payload_at = pos + 12
        if name == b"FVER":
            pass
        elif name == b"PROP":
            # PROP contains nested chunks; scan FS and CHNL inside
            _seek(f, payload_at)
            prop = _read(f, min(size, 4096))
            rec.update(_dff_prop(prop))
            channels = rec.get("channels", channels)
        elif name in (b"DSD ", b"DST "):
            data_bytes = size
        pos = payload_at + size + (size & 1)
        if name in (b"DSD ", b"DST "):
            break
    rate = rec.get("rate")
    ch = rec.get("channels") or channels or 2
    if rate and data_bytes:
        # DSD data is 1 bit per sample per channel, packed 8 samples/byte
        rec["duration_s"] = (data_bytes * 8) / (rate * ch)
    return rec


def _dff_prop(prop: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if len(prop) < 4:
        return out
    off = 4 if prop[:4] == b"SND " else 0
    while off + 12 <= len(prop):
        name = prop[off : off + 4]
        size = _u64be(prop, off + 4)
        data = prop[off + 12 : off + 12 + size]
        if name == b"FS  " and len(data) >= 4:
            out["rate"] = _u32be(data, 0)
        elif name == b"CHNL" and len(data) >= 2:
            out["channels"] = _u16be(data, 0)
        off = off + 12 + size + (size & 1)
    return out


def parse_wav(f) -> dict[str, Any] | None:
    riff = _read(f, 12)
    if len(riff) < 12 or riff[:4] not in (b"RIFF", b"RIFX", b"RF64") or riff[8:12] != b"WAVE":
        return None
    rec: dict[str, Any] = {"codec": "WAV"}
    be = riff[:4] == b"RIFX"
    u16 = _u16be if be else _u16le
    u32 = _u32be if be else _u32le
    data_bytes = 0
    pos = 12
    for _ in range(64):
        _seek(f, pos)
        ch = _read(f, 8)
        if len(ch) < 8:
            break
        name = ch[:4]
        size = u32(ch, 4)
        payload = _read(f, min(size, 128))
        if name == b"fmt " and len(payload) >= 16:
            rec["channels"] = u16(payload, 2)
            rec["rate"] = u32(payload, 4)
            rec["bit_depth"] = u16(payload, 14)
        elif name == b"data":
            data_bytes = size
            break
        pos = pos + 8 + size + (size & 1)
    rate = rec.get("rate")
    ch = rec.get("channels") or 2
    depth = rec.get("bit_depth") or 16
    if rate and data_bytes and depth:
        rec["duration_s"] = data_bytes / (rate * ch * max(depth / 8, 1))
    return rec


def parse_aiff(f) -> dict[str, Any] | None:
    head = _read(f, 12)
    if len(head) < 12 or head[:4] != b"FORM" or head[8:12] not in (b"AIFF", b"AIFC"):
        return None
    rec: dict[str, Any] = {"codec": "AIFF"}
    pos = 12
    frames = 0
    for _ in range(64):
        _seek(f, pos)
        ch = _read(f, 8)
        if len(ch) < 8:
            break
        name = ch[:4]
        size = _u32be(ch, 4)
        payload = _read(f, min(size, 64))
        if name == b"COMM" and len(payload) >= 18:
            rec["channels"] = _u16be(payload, 0)
            frames = _u32be(payload, 2)
            rec["bit_depth"] = _u16be(payload, 6)
            rec["rate"] = _f80(payload[8:18])
        pos = pos + 8 + size + (size & 1)
        if name == b"COMM":
            break
    if rec.get("rate") and frames:
        rec["duration_s"] = frames / rec["rate"]
    return rec


def _f80(b: bytes) -> int:
    if len(b) < 10:
        return 0
    exp = int.from_bytes(b[:2], "big") & 0x7FFF
    mant = int.from_bytes(b[2:10], "big")
    if exp == 0:
        return 0
    return int(mant / (2 ** (63 - (exp - 16383))))


def parse_mp3(f) -> dict[str, Any] | None:
    head = _read(f, 10)
    off = 0
    if len(head) >= 10 and head[:3] == b"ID3":
        off = 10 + _synchsafe(head[6:10])
    rec: dict[str, Any] = {"codec": "MP3"}
    tags = _id3v2(f, head) if off else {}
    rec.update(_tags(tags))
    # find first frame
    _seek(f, off)
    buf = _read(f, 8192)
    sync = buf.find(b"\xff")
    while sync != -1 and sync + 4 <= len(buf):
        b1 = buf[sync + 1]
        if b1 & 0xE0 == 0xE0:
            info = _mp3_frame(buf[sync : sync + 4])
            if info:
                rec.update(info)
                # Xing / Info tag often follows the header
                xoff = sync + info["hdr_len"]
                if xoff + 12 <= len(buf) and buf[xoff : xoff + 4] in (b"Xing", b"Info"):
                    flags = _u32be(buf, xoff + 4)
                    p = xoff + 8
                    frames = _u32be(buf, p) if flags & 1 else 0
                    if frames and rec.get("frame_samples") and rec.get("rate"):
                        rec["duration_s"] = frames * rec["frame_samples"] / rec["rate"]
                rec.pop("hdr_len", None)
                rec.pop("frame_samples", None)
                # If there is no Xing tag, estimate from file length and bitrate.
                if "duration_s" not in rec and rec.get("bitrate"):
                    try:
                        flen = _file_size(f)
                    except Exception:
                        flen = 0
                    if flen > off and rec["bitrate"]:
                        rec["duration_s"] = max(flen - off, 0) * 8 / rec["bitrate"]
                rec.pop("bitrate", None)
                return rec
        sync = buf.find(b"\xff", sync + 1)
    rec.pop("hdr_len", None)
    rec.pop("frame_samples", None)
    rec.pop("bitrate", None)
    return rec


def _id3v2(f, head: bytes, base: int = 0) -> dict[str, str]:
    """Text frames of an ID3v2.3/2.4 tag whose 10-byte header `head` was read
    at file offset `base` (0 for MP3; the metadata pointer for DSF). Reads at
    most 64 KiB; a malformed frame ends the walk, never raises."""
    out: dict[str, str] = {}
    if len(head) < 10 or head[:3] != b"ID3":
        return out
    ver = head[3]
    size = _synchsafe(head[6:10])
    _seek(f, base + 10)
    data = _read(f, min(size, 64 * 1024))
    off = 0
    want = {b"TIT2": "TITLE", b"TPE1": "ARTIST", b"TPE2": "ALBUMARTIST", b"TALB": "ALBUM",
            b"TRCK": "TRACKNUMBER", b"TPOS": "DISCNUMBER"}
    if ver < 3:  # ID3v2.2 (3-char frame ids) is not read; header facts still are
        return out
    while off + 10 <= len(data):
        fid = data[off : off + 4]
        if fid == b"\x00\x00\x00\x00" or not all(32 <= c < 127 for c in fid):
            break
        if ver >= 4:
            flen = _synchsafe(data[off + 4 : off + 8])
        else:
            flen = _u32be(data, off + 4)
        if flen <= 0 or off + 10 + flen > len(data):
            break
        payload = data[off + 10 : off + 10 + flen]
        if fid in want and payload:
            enc = payload[0]
            raw = payload[1:]
            try:
                if enc == 0:
                    text = raw.decode("latin-1", "replace")
                elif enc == 3:
                    text = raw.decode("utf-8", "replace")
                else:
                    text = raw.decode("utf-16", "replace")
            except Exception:
                text = ""
            out[want[fid]] = text.replace("\x00", "").strip()
        off = off + 10 + flen
    return out


def _mp3_frame(h: bytes) -> dict[str, Any] | None:
    if len(h) < 4 or h[0] != 0xFF or h[1] & 0xE0 != 0xE0:
        return None
    ver_id = (h[1] >> 3) & 0x03
    layer = (h[1] >> 1) & 0x03
    bitrate_i = (h[2] >> 4) & 0x0F
    rate_i = (h[2] >> 2) & 0x03
    pad = (h[2] >> 1) & 0x01
    ch_i = (h[3] >> 6) & 0x03
    if ver_id == 1 or layer != 1 or bitrate_i in (0, 15) or rate_i == 3:
        return None  # only Layer III
    rates = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}
    rate = rates.get(ver_id, [44100, 48000, 32000])[rate_i]
    # MPEG1 layer III bitrates
    brs = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    if ver_id != 3:
        brs = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
    br = brs[bitrate_i] * 1000
    samples = 1152 if ver_id == 3 else 576
    slot = 144 if ver_id == 3 else 72
    hdr_len = (slot * br // rate) + pad
    return {
        "rate": rate,
        "channels": 1 if ch_i == 3 else 2,
        "bit_depth": 16,
        "bitrate": br,
        "frame_samples": samples,
        "hdr_len": hdr_len,
    }


def parse_mp4(f) -> dict[str, Any] | None:
    rec: dict[str, Any] = {}
    # scan top-level boxes; moov may be after mdat — seek is still read-only
    size = _box_size(f)
    if size is None:
        return None
    _seek(f, 0)
    found = False
    pos = 0
    file_end = _file_size(f)
    while pos + 8 <= file_end and pos < file_end:
        _seek(f, pos)
        hdr = _read(f, 16)
        if len(hdr) < 8:
            break
        sz, typ = _box(hdr)
        if typ in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"meta", b"udta"):
            found = True
        if typ == b"moov":
            _seek(f, pos)
            data = _read(f, min(sz if sz > 0 else file_end - pos, 2 * 1024 * 1024))
            rec.update(_walk_moov(data))
            break
        if sz <= 0:
            break
        pos += sz
    if not found and not rec:
        return None
    if "codec" not in rec:
        rec["codec"] = "M4A"
    return rec or None


def _file_size(f) -> int:
    cur = f.tell()
    f.seek(0, os.SEEK_END)
    n = f.tell()
    f.seek(cur)
    return n


def _box_size(f) -> int | None:
    hdr = _read(f, 8)
    if len(hdr) < 8:
        return None
    return _box(hdr)[0]


def _box(hdr: bytes) -> tuple[int, bytes]:
    sz = _u32be(hdr, 0)
    typ = hdr[4:8]
    if sz == 1 and len(hdr) >= 16:
        sz = _u64be(hdr, 8)
    return sz, typ


_MP4_CONTAINERS = (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"meta", b"ilst", b"stsd")


def _walk_moov(data: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tags: dict[str, str] = {}

    def walk(buf: bytes, off: int, end: int) -> None:
        while off + 8 <= end:
            sz = _u32be(buf, off)
            typ = buf[off + 4 : off + 8]
            if sz == 1 and off + 16 <= end:
                sz = _u64be(buf, off + 8)
                start, payload = off + 16, off + 16
            else:
                start, payload = off + 8, off + 8
            if sz == 0:  # box runs to the end of its parent
                sz = end - off
            if sz < 8:
                break
            if off + sz > end:
                if typ not in _MP4_CONTAINERS:
                    break
                # moov bigger than what we read (large embedded artwork in udta):
                # clamp and keep walking; trak/stsd normally come first.
                sz = end - off
            box = buf[off : off + sz]
            if typ == b"mdhd" and len(box) >= payload - off + 20:
                body = box[start - off :]
                ver = body[0]
                if ver == 1 and len(body) >= 32:
                    timescale = _u32be(body, 20)
                    duration = _u64be(body, 24)
                elif len(body) >= 20:
                    timescale = _u32be(body, 12)
                    duration = _u32be(body, 16)
                else:
                    timescale, duration = 0, 0
                if timescale:
                    out["duration_s"] = duration / timescale
            elif typ == b"stsd" and len(box) > 16:
                _stsd(box[start - off :], out)
            elif typ in (b"\xa9nam", b"\xa9ART", b"\xa9alb", b"data"):
                pass
            elif typ in (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"meta", b"ilst"):
                # ilst has inner data atoms with tags
                if typ == b"ilst":
                    tags.update(_ilst(box[start - off :]))
                elif typ == b"meta" and buf[payload : payload + 4] == b"\x00\x00\x00\x00":
                    walk(buf, payload + 4, off + sz)  # ISO FullBox: version/flags first
                else:
                    walk(buf, payload, off + sz)
            else:
                # still descend into likely containers
                if typ in (b"edts", b"stsd"):
                    pass
            off += sz

    walk(data, 0, len(data))
    out.update(_tags(tags))
    return out


def _stsd(body: bytes, out: dict[str, Any]) -> None:
    # version/flags (4) + entry count (4) + sample entry
    if len(body) < 16:
        return
    entry = body[8:]
    if len(entry) < 8:
        return
    coding = entry[4:8]
    if coding == b"alac":
        out["codec"] = "ALAC"
        # ALAC specific atom often after 28-byte AudioSampleEntry (16 reserved + 20 audio)
        # AudioSampleEntry is 28 bytes from start of entry? entry[16:18] channels, [18:20] sampleSize
        # AudioSampleEntry: 8-byte box hdr, 6+2 reserved/data-ref, 8 reserved,
        # then channels (2), sample size (2), 4 skip, rate as 16.16 (4) at offset 32.
        if len(entry) >= 28:
            out["channels"] = _u16be(entry, 24) or out.get("channels")
            bits = _u16be(entry, 26)
            if bits:
                out["bit_depth"] = bits
        if len(entry) >= 36:
            out["rate"] = _u32be(entry, 32) >> 16 or out.get("rate")
        # The nested 'alac' magic cookie is authoritative (the 16.16 rate above
        # overflows past 65535 Hz). Found by name so QuickTime v1/v2 sound
        # entries (longer than 36 bytes) work too.
        pos = entry.find(b"alac", 12)
        if pos >= 4:
            atom = entry[pos + 4 :]  # version/flags(4), then ALACSpecificConfig
            if len(atom) >= 28:
                # frameLength(4) compatibleVersion(1) bitDepth(1) pb kb mb(3) numChannels(1)
                # maxRun(2) maxFrameBytes(4) avgBitRate(4) sampleRate(4)
                out["bit_depth"] = atom[9] or out.get("bit_depth")
                out["channels"] = atom[13] or out.get("channels")
                out["rate"] = _u32be(atom, 24) or out.get("rate")
    elif coding in (b"mp4a", b"aac "):
        out["codec"] = "AAC"
        if len(entry) >= 36:
            out["channels"] = _u16be(entry, 24) or 2
            out["bit_depth"] = 16
            out["rate"] = _u32be(entry, 32) >> 16
    elif coding == b"dtsc":
        out["codec"] = "DTS"


def _ilst(buf: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    off = 0
    want = {b"\xa9nam": "TITLE", b"\xa9ART": "ARTIST", b"\xa9alb": "ALBUM", b"aART": "ALBUMARTIST",
            b"trkn": "TRACKNUMBER", b"disk": "DISCNUMBER"}
    while off + 8 <= len(buf):
        sz = _u32be(buf, off)
        typ = buf[off + 4 : off + 8]
        if sz < 8 or off + sz > len(buf):
            break
        if typ in want:
            inner = buf[off + 8 : off + sz]
            # find data atom
            i = 0
            while i + 16 <= len(inner):
                dsz = _u32be(inner, i)
                dtyp = inner[i + 4 : i + 8]
                if dtyp == b"data" and dsz >= 16:
                    value = inner[i + 16 : i + dsz]
                    if typ in (b"trkn", b"disk"):
                        # binary: 2 reserved bytes, then the number (big-endian u16)
                        if len(value) >= 4:
                            out[want[typ]] = str(_u16be(value, 2))
                    else:
                        out[want[typ]] = value.decode("utf-8", "replace").strip()
                    break
                if dsz < 8:
                    break
                i += dsz
        off += sz
    return out


def _tags(d: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if d.get("TITLE"):
        out["title"] = d["TITLE"]
    if d.get("ARTIST"):
        out["artist"] = d["ARTIST"]
    if d.get("ALBUM"):
        out["album"] = d["ALBUM"]
    albumartist = d.get("ALBUMARTIST") or d.get("ALBUM ARTIST") or d.get("ALBUM_ARTIST")
    if albumartist:
        out["albumartist"] = albumartist
    track = _leading_int(d.get("TRACKNUMBER") or d.get("TRACK"))
    if track:
        out["track_no"] = track
    disc = _leading_int(d.get("DISCNUMBER") or d.get("DISC"))
    if disc:
        out["disc_no"] = disc
    return out


def _leading_int(v: Any) -> int:
    """'7', '07/12', ' 3 of 9' -> 7, 7, 3; anything else (or <= 0) -> 0."""
    if isinstance(v, int) and not isinstance(v, bool):
        return v if 0 < v < 10000 else 0
    m = re.match(r"\s*(\d{1,4})", str(v or ""))
    n = int(m.group(1)) if m else 0
    return n if n > 0 else 0


_APE_RATES_FLAGS = {0x0001: 8, 0x0008: 24}


def parse_ape(f) -> dict[str, Any] | None:
    """Monkey's Audio header (both the >= 3.98 descriptor layout and the old one)."""
    base = _skip_id3(f)
    head = _read(f, 76)
    if len(head) < 32 or head[:4] != b"MAC ":
        return None
    rec: dict[str, Any] = {"codec": "APE"}
    ver = _u16le(head, 4)
    if ver >= 3980:
        desc_len = _u32le(head, 8)
        _seek(f, base + desc_len)
        h = _read(f, 24)
        if len(h) >= 24:
            blocks, final, frames = _u32le(h, 4), _u32le(h, 8), _u32le(h, 12)
            rec["bit_depth"] = _u16le(h, 16) or None
            rec["channels"] = _u16le(h, 18) or None
            rec["rate"] = _u32le(h, 20) or None
            if rec["rate"] and frames:
                rec["duration_s"] = ((frames - 1) * blocks + final) / rec["rate"]
    else:
        flags = _u16le(head, 8)
        rec["channels"] = _u16le(head, 10) or None
        rec["rate"] = _u32le(head, 12) or None
        rec["bit_depth"] = next((b for fl, b in _APE_RATES_FLAGS.items() if flags & fl), 16)
    return rec


def sniff_parser(f):
    """Pick a parser from the file's magic bytes, whatever its extension says."""
    try:
        off = _skip_id3(f)
        head = _read(f, 12)
    except Exception:
        return None
    _seek(f, 0)
    if head[:4] == b"fLaC":
        return parse_flac
    if head[:4] == b"MAC ":
        return parse_ape
    if off == 0:
        if head[:4] == b"DSD ":
            return parse_dsf
        if head[:4] == b"FRM8":
            return parse_dff
        if head[:4] in (b"RIFF", b"RIFX", b"RF64") and head[8:12] == b"WAVE":
            return parse_wav
        if head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
            return parse_aiff
        if head[4:8] == b"ftyp":
            return parse_mp4
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return parse_mp3
    return None


def _has_format(rec: dict[str, Any] | None) -> bool:
    return bool(rec and (rec.get("rate") or rec.get("bit_depth") or rec.get("dsd")))


PARSERS = {
    ".flac": parse_flac,
    ".dsf": parse_dsf,
    ".dff": parse_dff,
    ".wav": parse_wav,
    ".aif": parse_aiff,
    ".aiff": parse_aiff,
    ".mp3": parse_mp3,
    ".m4a": parse_mp4,
    ".mp4": parse_mp4,
    ".alac": parse_mp4,
    ".aac": parse_mp3,  # raw ADTS often looks like a sync word; fallback extension
    ".ape": parse_ape,
}


def probe_file(path: str, ext: str) -> dict[str, Any]:
    rec: dict[str, Any] = {"codec": AUDIO_EXT.get(ext, ext.lstrip(".").upper()), "source": "extension"}
    parser = PARSERS.get(ext)
    try:
        with _open_ro(path) as f:
            parsed = None
            if parser:
                try:
                    parsed = parser(f)
                except Exception:
                    parsed = None
            if not _has_format(parsed):
                # wrong extension, or a header the extension parser could not
                # read: try what the magic bytes say (read-only, header only)
                _seek(f, 0)
                other = sniff_parser(f)
                if other and other is not parser:
                    _seek(f, 0)
                    alt = other(f)
                    if _has_format(alt):
                        parsed = alt
        if parsed:
            parsed["source"] = "header"
            # keep extension codec if header didn't set one
            if "codec" not in parsed:
                parsed["codec"] = rec["codec"]
            rec = parsed
    except OSError:
        rec["source"] = "unreadable"
    except Exception:
        rec["source"] = "error"
    return rec


def quality_of(rec: dict[str, Any]) -> str:
    """dsd | hires | cd | lossy | unknown, from the stream header values.

    Defensive about partial headers: either the sample rate or the bit depth
    is enough (rate > 48 kHz or depth > 16 bit is hi-res; otherwise CD). A
    lossless file whose header gave only a CD-class rate counts as "cd".
    "unknown" is left only when the header gave neither value.
    """
    codec = (rec.get("codec") or "").upper()
    if rec.get("dsd") or codec in {"DSF", "DFF"}:
        return "dsd"
    if codec in LOSSY:
        return "lossy"
    try:
        rate = int(rec.get("rate") or 0)
        depth = int(rec.get("bit_depth") or 0)
    except (TypeError, ValueError):
        rate = depth = 0
    if rate < 0 or rate > 768000 * 16:  # garbage from a broken header
        rate = 0
    if depth < 0 or depth > 64:
        depth = 0
    if not rate and not depth:
        return "unknown"
    if rate > 48000 or depth > 16:
        return "hires"
    return "cd"


def unknown_reason(path: str, rec: dict[str, Any] | None = None) -> str:
    """Why a file's quality is unknown (for `python -m capstan_library --unknown`)."""
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)
    if name.startswith("._"):
        return "macOS AppleDouble sidecar (._ file), not audio"
    rec = rec if rec is not None else probe_file(path, ext)
    if quality_of(rec) != "unknown":
        return ""
    src = rec.get("source")
    if src == "unreadable":
        return "file unreadable"
    try:
        with _open_ro(path) as f:
            head = _read(f, 16)
            size = _file_size(f)
    except OSError:
        return "file unreadable"
    if size == 0:
        return "empty file"
    if src != "header":
        return f"header not recognised for {ext} (starts with {head[:8]!r})"
    codec = rec.get("codec") or ext
    return f"{codec} header without sample rate or bit depth"


# ---- walk / cache / volumes ----------------------------------------------


def track_artist(rec: dict[str, Any]) -> str:
    """Album-artist if present, otherwise artist. Used for the artists count."""
    return (rec.get("albumartist") or rec.get("artist") or "").strip()


def dsd_tier_label(rate: float | int | None, merge: bool = False) -> str:
    if merge:
        return "DSD"
    if not rate:
        return "DSD"
    n = max(1, int(round(float(rate) / 2822400)))
    return {1: "DSD64", 2: "DSD128", 4: "DSD256", 8: "DSD512"}.get(n, f"DSD{n * 64}")


def format_tier(rec: dict[str, Any], merge_dsd: bool = False) -> str:
    """Exact rate/bit-depth label. Percentages are always of track count."""
    codec = rec.get("codec") or ""
    if rec.get("dsd") or codec in {"DSF", "DFF"}:
        return dsd_tier_label(rec.get("rate"), merge=merge_dsd)
    if rec.get("quality") == "lossy" or codec in LOSSY:
        return "lossy"
    rate = rec.get("rate") or 0
    depth = rec.get("bit_depth") or 0
    if rate and depth:
        return f"{int(rate) // 1000}k/{int(depth)}"
    return "unknown"


def build_tiers(files: list[dict[str, Any]], merge_dsd: bool = False) -> list[dict[str, Any]]:
    """Group tracks by format_tier. pct_tracks is share of TRACK COUNT, not size."""
    counts: dict[str, int] = {}
    for rec in files:
        lab = format_tier(rec, merge_dsd=merge_dsd)
        counts[lab] = counts.get(lab, 0) + 1
    n = len(files)
    return [
        {"label": lab, "tracks": c, "pct_tracks": round(100.0 * c / n, 1) if n else 0.0}
        for lab, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]



def is_within(path: str, roots: list[str]) -> bool:
    real = os.path.realpath(path)
    for r in roots:
        base = os.path.realpath(r)
        if real == base or real.startswith(base + os.sep):
            return True
    return False


def walk_audio(roots: list[str]) -> list[tuple[str, os.stat_result]]:
    out: list[tuple[str, os.stat_result]] = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            # do not descend into symlinked dirs that leave the roots
            keep = []
            for d in dirnames:
                p = os.path.join(dirpath, d)
                if os.path.islink(p) and not is_within(p, roots):
                    continue
                keep.append(d)
            dirnames[:] = keep
            for name in filenames:
                ext = os.path.splitext(name)[1].lower()
                if ext not in AUDIO_EXT:
                    continue
                if name.startswith("._"):
                    # macOS AppleDouble sidecars ("._Track.flac", resource
                    # forks left by Finder copies to exFAT/FAT or by tar/rsync
                    # from a Mac): no audio, never playable.
                    continue
                p = os.path.join(dirpath, name)
                if os.path.islink(p) and not is_within(p, roots):
                    continue
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                out.append((p, st))
    return out


def load_cache(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": VERSION, "files": {}}


def save_cache(path: str, cache: dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def cache_key(path: str, st: os.stat_result) -> str:
    return f"{st.st_size}:{int(st.st_mtime_ns)}:{path}"


def statvfs_volume(path: str, vid: str, label: str, uuid: str | None = None) -> dict[str, Any]:
    try:
        v = os.statvfs(path)
    except OSError:
        rec = {"id": vid, "label": label, "path": path, "present": False}
        if uuid:
            rec["uuid"] = uuid
        return rec
    total = v.f_frsize * v.f_blocks
    free = v.f_frsize * v.f_bavail
    used = max(total - free, 0)
    rec = {
        "id": vid,
        "label": label,
        "path": path,
        "present": True,
        "total": total,
        "used": used,
        "free": free,
        "source": "statvfs",
    }
    if uuid:
        rec["uuid"] = uuid
    return rec


def detect_volumes() -> list[dict[str, Any]]:
    vols = []
    internal_paths = ["/storage/emulated/0", "/sdcard", "/storage/emulated", "/"]
    internal = None
    for p in internal_paths:
        if os.path.isdir(p):
            internal = statvfs_volume(p, "internal", "internal")
            if internal.get("present"):
                break
    if internal:
        vols.append(internal)
    # microSD: Android typically mounts under /storage/<UUID>
    seen_dev = set()
    if internal and internal.get("present"):
        try:
            seen_dev.add(os.stat(internal["path"]).st_dev)
        except OSError:
            pass
    storage = "/storage"
    sd_found: list[dict[str, Any]] = []
    if os.path.isdir(storage):
        try:
            names = os.listdir(storage)
        except OSError:
            names = []
        skip = {"emulated", "self", "sdcard0", "sdcard", ".", ".."}
        for name in names:
            if name in skip or name.startswith("."):
                continue
            p = os.path.join(storage, name)
            if not os.path.isdir(p):
                continue
            try:
                dev = os.stat(p).st_dev
            except OSError:
                continue
            if dev in seen_dev:
                continue
            vol = statvfs_volume(p, "sd", "microsd", uuid=name)
            card = music_card_uuid()
            if card and name.upper() == card:
                vol["reserved"] = "linux-root"
                vol["note"] = music_card_note(card)
            if vol.get("present") and vol.get("total"):
                sd_found.append(vol)
                seen_dev.add(dev)
    # Prefer the configured or auto-detected music card when more than one
    # removable volume is visible.
    card = music_card_uuid()
    sd_found.sort(key=lambda v: (0 if card and str(v.get("uuid", "")).upper() == card else 1, v.get("uuid") or ""))
    vols.extend(sd_found)
    return vols


def classify_volume(path: str, volumes: list[dict[str, Any]] | None = None) -> str:
    """Tag a file as 'internal' or 'sd' from its path (and optional volume prefixes).

    /storage/emulated and /sdcard are internal. /storage/<uuid> is the microSD.
    Unmatched paths default to internal so a box --root still works.
    """
    if not path:
        return "internal"
    norm = path.replace("\\", "/")
    best_id = None
    best_len = -1
    for v in volumes or []:
        vp = (v.get("path") or "").replace("\\", "/").rstrip("/")
        if not vp:
            continue
        if norm == vp or norm.startswith(vp + "/"):
            if len(vp) > best_len:
                best_id, best_len = v.get("id"), len(vp)
        else:
            try:
                real_p = os.path.realpath(path)
                real_v = os.path.realpath(vp)
                if real_p == real_v or real_p.startswith(real_v + os.sep):
                    if len(real_v) > best_len:
                        best_id, best_len = v.get("id"), len(real_v)
            except OSError:
                pass
    if best_id:
        bid = str(best_id)
        return "sd" if bid == "sd" or bid.startswith("sd") else bid
    if "/storage/emulated" in norm or "/storage/self" in norm or "/sdcard/" in norm or norm.rstrip("/").endswith("/sdcard"):
        return "internal"
    m = _STORAGE_UUID_RE.search(norm)
    if m:
        return "sd"
    return "internal"


def volume_uuid_of(path: str) -> str | None:
    m = _STORAGE_UUID_RE.search((path or "").replace("\\", "/"))
    return m.group(1) if m else None


def empty_bucket() -> dict[str, Any]:
    return {"tracks": 0, "bytes": 0, "pct_tracks": 0.0, "pct_bytes": 0.0}


def finish_pct(d: dict[str, dict[str, Any]], tracks: int, nbytes: int) -> None:
    for v in d.values():
        v["pct_tracks"] = round(100.0 * v["tracks"] / tracks, 1) if tracks else 0.0
        v["pct_bytes"] = round(100.0 * v["bytes"] / nbytes, 1) if nbytes else 0.0


def bucket_summary(files: list[dict[str, Any]]) -> dict[str, Any]:
    quality = {k: empty_bucket() for k in ("dsd", "hires", "cd", "lossy", "unknown")}
    codec: dict[str, dict[str, Any]] = {}
    artists: set[str] = set()
    albums: set[str] = set()
    duration = 0.0
    duration_known = 0
    music_bytes = 0
    header_n = 0
    for rec in files:
        size = rec.get("size") or 0
        music_bytes += size
        q = rec.get("quality") or "unknown"
        quality.setdefault(q, empty_bucket())
        quality[q]["tracks"] += 1
        quality[q]["bytes"] += size
        c = rec.get("codec") or "OTHER"
        if c not in codec:
            codec[c] = empty_bucket()
        codec[c]["tracks"] += 1
        codec[c]["bytes"] += size
        who = track_artist(rec)
        if who:
            artists.add(who.casefold())
        if rec.get("album"):
            albums.add(who.casefold() + "\0" + rec["album"].casefold())
        if rec.get("duration_s"):
            duration += rec["duration_s"]
            duration_known += 1
        if rec.get("source") == "header":
            header_n += 1
    n = len(files)
    finish_pct(quality, n, music_bytes)
    finish_pct(codec, n, music_bytes)
    qsrc = "headers" if header_n == n and n else "mixed" if header_n else ("extension" if n else None)
    return {
        "music_bytes": music_bytes,
        "tracks": n,
        "albums": len(albums),
        "artists": len(artists),
        "duration_s": round(duration, 3),
        "duration_known": duration_known,
        "quality": quality,
        "codec": dict(sorted(codec.items(), key=lambda kv: (-kv[1]["tracks"], kv[0]))),
        "quality_source": qsrc,
        # Full-view tiers (DSD64/128/256 kept distinct). pct is of track count.
        "quality_tiers": build_tiers(files, merge_dsd=False),
        # Tile: DSD families merged. The widget shows the top 3; no 'other' unless it fits.
        "quality_tile": build_tiers(files, merge_dsd=True),
    }


def _volume_stub(vid: str, label: str, vol: dict[str, Any] | None, files: list[dict[str, Any]]) -> dict[str, Any]:
    present = bool(vol and vol.get("present"))
    out = bucket_summary(files)
    out.update({
        "id": vid,
        "label": (vol or {}).get("label") or label,
        "present": present or bool(files),
        "path": (vol or {}).get("path"),
        "uuid": (vol or {}).get("uuid"),
        "used": (vol or {}).get("used"),
        "total": (vol or {}).get("total"),
        "free": (vol or {}).get("free"),
        "reserved": (vol or {}).get("reserved"),
        "note": (vol or {}).get("note"),
        "source": (vol or {}).get("source"),
    })
    card = music_card_uuid()
    if vid == "sd" and card and (out.get("uuid") or "").upper() == card:
        out["reserved"] = out.get("reserved") or "linux-root"
        out["note"] = out.get("note") or music_card_note(card)
    return out


def summarize(files: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    volumes = list(meta.get("volumes") or [])
    for rec in files:
        rec["volume"] = classify_volume(rec.get("path") or "", volumes)
        if rec["volume"] == "sd" and not rec.get("volume_uuid"):
            rec["volume_uuid"] = volume_uuid_of(rec.get("path") or "") or next(
                (v.get("uuid") for v in volumes if v.get("id") == "sd" and v.get("uuid")),
                None,
            )
    totals = bucket_summary(files)
    vol_by_id: dict[str, dict[str, Any]] = {}
    for v in volumes:
        vid = "sd" if str(v.get("id", "")).startswith("sd") else v.get("id")
        if vid and vid not in vol_by_id:
            vol_by_id[vid] = v
    by_volume = {
        "internal": _volume_stub("internal", "internal", vol_by_id.get("internal"), [f for f in files if f.get("volume") == "internal"]),
        "sd": _volume_stub("sd", "microsd", vol_by_id.get("sd"), [f for f in files if f.get("volume") == "sd"]),
    }
    # Combined used/free across volumes whose size is known (internal + microSD).
    used = total = free = 0
    present_ids = []
    known = False
    for vid in ("internal", "sd"):
        loc = by_volume[vid]
        if loc.get("total"):
            known = True
            used += loc.get("used") or 0
            total += loc["total"]
            free += loc.get("free") or 0
            present_ids.append(vid)
        elif loc.get("present"):
            present_ids.append(vid)
    storage = {
        "used": used if known else None,
        "total": total if known else None,
        "free": free if known else None,
        "present": present_ids,
    }
    hints = list(meta.get("hints") or [])
    sd = by_volume["sd"]
    card = music_card_uuid()
    if (card and (sd.get("uuid") or "").upper() == card) or sd.get("reserved") == "linux-root":
        note = music_card_note(card or sd.get("uuid"))
        if note not in hints:
            hints.append(note)
    if storage.get("total"):
        pct = int(round(100 * (storage.get("used") or 0) / storage["total"]))
        storage["pct"] = pct
        storage["bar"] = ""  # thin line is drawn by the widget, not as text
        storage["inline"] = f"{pct}%"
    else:
        storage["pct"] = None
        storage["bar"] = ""
        storage["inline"] = "—"
    out = {
        "version": VERSION,
        "ok": True,
        "error": None,
        "hints": hints,
        "scanned_at": meta["scanned_at"],
        "scan_ms": meta["scan_ms"],
        "cache_hits": meta["cache_hits"],
        "cache_misses": meta["cache_misses"],
        "access": meta.get("access") or "direct",
        "roots": meta["roots"],
        "volumes": volumes,
        "storage": storage,
        "by_volume": by_volume,
        **totals,
    }
    out["quality_compact"] = out.get("quality_tile") or []
    return out



def fallback_album_artist(path: str, rec: dict[str, Any], roots: list[str]) -> None:
    if rec.get("album") and rec.get("artist"):
        return
    rel = path
    for r in roots:
        if path.startswith(r.rstrip(os.sep) + os.sep):
            rel = path[len(r.rstrip(os.sep)) + 1 :]
            break
    parts = rel.split(os.sep)
    if not rec.get("album") and len(parts) >= 2:
        rec["album"] = parts[-2]
    if not rec.get("artist") and len(parts) >= 3:
        rec["artist"] = parts[-3]


def scan_direct(roots: list[str], cache_path: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.perf_counter()
    cache = load_cache(cache_path) if cache_path else {"files": {}}
    files_cache: dict[str, Any] = cache.setdefault("files", {})
    hits = misses = 0
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path, st in walk_audio(roots):
        key = cache_key(path, st)
        seen.add(path)
        prev = files_cache.get(path)
        if prev and prev.get("key") == key:
            rec = prev["rec"]
            hits += 1
        else:
            ext = os.path.splitext(path)[1].lower()
            rec = probe_file(path, ext)
            rec["size"] = st.st_size
            rec["mtime"] = int(st.st_mtime)
            rec["quality"] = quality_of(rec)
            fallback_album_artist(path, rec, roots)
            rec["path"] = path
            files_cache[path] = {"key": key, "rec": rec}
            misses += 1
        rec = dict(rec)
        rec["path"] = path
        found.append(rec)
    # drop stale entries so the cache cannot grow without bound
    if cache_path:
        for p in list(files_cache):
            if p not in seen:
                files_cache.pop(p, None)
        cache["version"] = VERSION
        cache["updated"] = int(time.time())
        save_cache(cache_path, cache)
    meta = {
        "scanned_at": int(time.time()),
        "scan_ms": int((time.perf_counter() - t0) * 1000),
        "cache_hits": hits,
        "cache_misses": misses,
        "access": "direct",
        "roots": roots,
        "hints": [],
    }
    return found, meta


def list_omalauncher_folder(folder: str) -> list[dict[str, Any]] | None:
    """Inventory via `omalauncher ls` (names, sizes, mtimes only). Never calls get/put."""
    import shutil
    import subprocess

    if not shutil.which("omalauncher"):
        return None
    # BFS over the granted folder. We never request file bodies.
    out: list[dict[str, Any]] = []
    queue = [folder]
    while queue:
        path = queue.pop(0)
        try:
            proc = subprocess.run(
                ["omalauncher", "ls", path],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            continue
        try:
            entries = json.loads(proc.stdout)
        except json.JSONDecodeError:
            continue
        if not isinstance(entries, list):
            continue
        for e in entries:
            name = e.get("name") or ""
            child = f"{path}/{name}" if path else name
            if e.get("dir"):
                queue.append(child)
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in AUDIO_EXT:
                continue
            rec = {
                "codec": AUDIO_EXT[ext],
                "source": "extension",
                "size": int(e.get("size") or 0),
                "mtime": int(e.get("modified") or 0),
                "path": child,
            }
            rec["quality"] = quality_of(rec)
            fallback_album_artist(child, rec, [folder])
            out.append(rec)
    return out


def maybe_bridge(hints: list[str]) -> list[dict[str, Any]] | None:
    import shutil
    import subprocess

    if not shutil.which("omalauncher"):
        hints.append("Omalauncher's Linux guest cannot see other apps' files on /sdcard (no storage permission). Add the Music folder under Settings → Permissions, then rescan.")
        return None
    try:
        proc = subprocess.run(["omalauncher", "folders"], capture_output=True, text=True, timeout=10, check=False)
        folders = json.loads(proc.stdout) if proc.returncode == 0 else []
    except (OSError, json.JSONDecodeError, subprocess.SubprocessError):
        folders = []
    names = [f.get("name") for f in folders if isinstance(f, dict) and f.get("name")]
    musicish = [n for n in names if "music" in n.lower() or n.lower() in {"music", "musics"}]
    use = musicish or names
    if not use:
        hints.append("No phone folder is granted yet. In Omalauncher: Settings → Permissions → add the Music folder (and the microSD Music folder if you use one). Do not use `omalauncher get` — it would copy the library.")
        return None
    found: list[dict[str, Any]] = []
    for n in use:
        part = list_omalauncher_folder(n)
        if part:
            found.extend(part)
    if found:
        hints.append("Listed via omalauncher ls only (extension-based quality). Headers are not available through the folder bridge; `omalauncher get` is never used because it would copy tracks.")
        return found
    hints.append("Granted folders were listed but no audio files were found.")
    return []


def existing_roots(candidates: list[str]) -> list[str]:
    out = []
    for c in candidates:
        if os.path.isdir(c) and os.access(c, os.R_OK):
            # a readable Music tree must contain something we can *list*
            try:
                os.listdir(c)
            except OSError:
                continue
            out.append(os.path.abspath(c))
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read-only music library stats (JSON).")
    p.add_argument("--root", action="append", dest="roots", help="Music root to walk (repeatable). Never written to.")
    p.add_argument("--cache", default=DEFAULT_CACHE, help="Cache file outside the music tree (default: %(default)s)")
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--no-volumes", action="store_true")
    p.add_argument(
        "--volume",
        action="append",
        default=[],
        metavar="ID=PATH[=UUID]",
        help="Declare a volume for tagging (repeatable). Example: --volume internal=/storage/emulated/0 --volume sd=/storage/0000-C0DE=0000-C0DE",
    )
    p.add_argument("--json", action="store_true", help="Print summary JSON (default).")
    p.add_argument("--text", action="store_true", help="Also print a fetch-style text mockup on stderr? No: on stdout instead.")
    p.add_argument("--pretty", action="store_true")
    args = p.parse_args(argv)

    roots = args.roots or [r for r in os.environ.get("LIBRARY_STATS_ROOTS", "").split(":") if r] or list(DEFAULT_ROOTS)
    cache_path = None if args.no_cache else os.path.abspath(os.path.expanduser(args.cache))
    if cache_path:
        for r in roots:
            try:
                if os.path.commonpath([cache_path, os.path.abspath(os.path.expanduser(r))]) == os.path.abspath(os.path.expanduser(r)):
                    print("error: cache path must not sit inside a music root", file=sys.stderr)
                    return 2
            except ValueError:
                pass
        if classify_volume(cache_path) == "sd" or volume_uuid_of(cache_path):
            print("error: cache path must not sit on the microSD (reserved / read-only for this tool)", file=sys.stderr)
            return 2

    hints: list[str] = []
    live = existing_roots(roots)
    files: list[dict[str, Any]] = []
    meta: dict[str, Any]
    if live:
        files, meta = scan_direct(live, cache_path)
        meta["hints"] = hints
        if not files:
            hints.append("Roots were readable but no audio files were found.")
    else:
        bridged = maybe_bridge(hints)
        t0 = time.time()
        if bridged is None:
            files, meta = [], {
                "scanned_at": int(time.time()),
                "scan_ms": 0,
                "cache_hits": 0,
                "cache_misses": 0,
                "access": "none",
                "roots": roots,
                "hints": hints,
            }
        else:
            files, meta = bridged, {
                "scanned_at": int(time.time()),
                "scan_ms": int((time.time() - t0) * 1000),
                "cache_hits": 0,
                "cache_misses": len(bridged),
                "access": "bridge-ls",
                "roots": roots,
                "hints": hints,
            }

    if args.no_volumes and not args.volume:
        meta["volumes"] = []
    else:
        meta["volumes"] = [] if args.no_volumes else detect_volumes()
        card_uuid = music_card_uuid()
        for spec in args.volume:
            parts = spec.split("=")
            if len(parts) < 2 or not parts[0] or not parts[1]:
                print(f"error: bad --volume {spec!r}, expected ID=PATH[=UUID]", file=sys.stderr)
                return 2
            vid, vpath = parts[0], os.path.abspath(os.path.expanduser(parts[1]))
            uuid = parts[2] if len(parts) > 2 else volume_uuid_of(vpath)
            label = "microsd" if vid == "sd" or str(vid).startswith("sd") else vid
            declared = statvfs_volume(vpath, "sd" if vid.startswith("sd") else vid, label, uuid=uuid)
            if card_uuid and (uuid or "").upper() == card_uuid:
                declared["reserved"] = "linux-root"
                declared["note"] = music_card_note(card_uuid)
            # replace an auto-detected volume of the same id
            meta["volumes"] = [v for v in meta["volumes"] if v.get("id") != declared["id"]]
            meta["volumes"].append(declared)

    summary = summarize(files, meta)
    if not files and meta.get("access") == "none":
        summary["ok"] = False
        summary["error"] = "library not visible from Linux"
    payload = json.dumps(summary, ensure_ascii=False, indent=2 if args.pretty else None)
    if args.text:
        sys.stdout.write(render_text(summary) + "\n")
    else:
        sys.stdout.write(payload + "\n")
    return 0 if summary.get("ok") or files else 0  # widget still needs JSON on a denied scan


def fmt_bytes(n: int | float | None) -> str:
    """Match Omalauncher's fmtBytes: 1536 → 1.5K, 41 GiB → 41G."""
    if n is None:
        return "?"
    v = float(n)
    units = ("B", "K", "M", "G", "T", "P")
    unit = 0
    while abs(v) >= 1024 and unit < len(units) - 1:
        v /= 1024
        unit += 1
    if unit == 0:
        return f"{int(v)}B"
    return f"{v:.1f}{units[unit]}" if abs(v) < 10 else f"{v:.0f}{units[unit]}"


def fmt_dur(s: float) -> str:
    s = int(round(s))
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m {s:02d}s"


def render_text(s: dict[str, Any]) -> str:
    return ""


def render_text_full(s: dict[str, Any]) -> str:
    return ""



if __name__ == "__main__":
    sys.exit(main())
