#!/usr/bin/env python3
"""Album art extraction for the AM2 library index.

Source order: embedded picture (FLAC PICTURE, ID3 APIC including a
leading ID3v2 tag in front of a FLAC stream, trailing ID3v2 on DSF,
MP4 covr), then a folder image (cover/folder/front, then
"Artist - Album", then a single image, then the largest).

Read-only on Music roots and on any leftover Android path for a
configured or auto-detected music card. Extracted bytes are cached only under
~/.cache/capstan-player/art. Never opens an audio device.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

from .paths import refuse_write
from capstan_ui import config as _config

DEFAULT_CACHE = os.path.expanduser("~/.cache/capstan-player/art")
FOLDER_NAMES = ("cover.jpg", "folder.jpg", "front.jpg", "cover.png")
PREFERRED_STEMS = ("cover", "folder", "front")
_IMAGE_EXT = {".jpg", ".jpeg", ".png"}
# MIME sniffing
_JPEG = b"\xff\xd8\xff"
_PNG = b"\x89PNG\r\n\x1a\n"


def cache_dir(path: str | None = None) -> str:
    return path or _config.get("CAPSTAN_ART_CACHE") or DEFAULT_CACHE


def sniff_mime(data: bytes) -> str:
    if data.startswith(_PNG):
        return "image/png"
    if data.startswith(_JPEG):
        return "image/jpeg"
    return ""


def ext_for_mime(mime: str) -> str:
    if mime == "image/png":
        return ".png"
    return ".jpg"


def _u32(data: bytes, off: int = 0) -> int:
    return int.from_bytes(data[off : off + 4], "big")


def _open_ro(path: str):
    return open(path, "rb")


def _read_flac_pictures(data: bytes) -> list[tuple[int, bytes, str]]:
    """Return (picture_type, image_bytes, mime) for each PICTURE block."""
    if not data.startswith(b"fLaC"):
        return []
    out: list[tuple[int, bytes, str]] = []
    off = 4
    for _ in range(64):
        if off + 4 > len(data):
            break
        head = data[off : off + 4]
        last = head[0] & 0x80
        kind = head[0] & 0x7F
        size = int.from_bytes(b"\x00" + head[1:], "big")
        off += 4
        block = data[off : off + size]
        off += size
        if kind == 6 and len(block) >= 32:
            ptype = _u32(block, 0)
            mime_len = _u32(block, 4)
            p = 8
            mime = block[p : p + mime_len].decode("ascii", "replace").lower()
            p += mime_len
            if p + 4 > len(block):
                continue
            desc_len = _u32(block, p)
            p += 4 + desc_len + 16  # skip desc + width/height/depth/colors
            if p + 4 > len(block):
                continue
            dlen = _u32(block, p)
            p += 4
            blob = block[p : p + dlen]
            if sniff_mime(blob) or mime.startswith("image/"):
                if not mime.startswith("image/"):
                    mime = sniff_mime(blob)
                out.append((ptype, blob, mime))
        if last:
            break
    return out


def _id3_synchsafe(b: bytes) -> int:
    n = 0
    for x in b:
        n = (n << 7) | (x & 0x7F)
    return n


def _id3_span(data: bytes, off: int = 0) -> int:
    """Offset just past any leading ID3v2 tag(s), or `off` if none."""
    pos = off
    for _ in range(4):
        if pos + 10 > len(data) or data[pos:pos + 3] != b"ID3":
            break
        size = _id3_synchsafe(data[pos + 6:pos + 10])
        footer = 10 if data[pos + 5] & 0x10 else 0
        pos += 10 + size + footer
    return pos


def _id3_text_term(enc: int, payload: bytes, start: int) -> int:
    """Index just after the description terminator."""
    if enc in (1, 2):  # UTF-16
        i = start
        while i + 1 < len(payload):
            if payload[i] == 0 and payload[i + 1] == 0:
                return i + 2
            i += 2
        return len(payload)
    z = payload.find(b"\x00", start)
    return len(payload) if z < 0 else z + 1


def _read_id3_apic(data: bytes) -> list[tuple[int, bytes, str]]:
    if not data.startswith(b"ID3") or len(data) < 10:
        return []
    ver = data[3]
    tag_size = _id3_synchsafe(data[6:10])
    body = data[10 : 10 + tag_size]
    out: list[tuple[int, bytes, str]] = []
    off = 0
    while off + 10 <= len(body):
        fid = body[off : off + 4]
        if fid == b"\x00\x00\x00\x00" or not all(32 <= c < 127 for c in fid):
            break
        if ver >= 4:
            flen = _id3_synchsafe(body[off + 4 : off + 8])
        else:
            flen = _u32(body, off + 4)
        payload = body[off + 10 : off + 10 + flen]
        off = off + 10 + flen
        if fid != b"APIC" or len(payload) < 4:
            continue
        enc = payload[0]
        # MIME is always latin-1, null-terminated (even when enc is UTF-16)
        z = payload.find(b"\x00", 1)
        if z < 0:
            continue
        mime = payload[1:z].decode("ascii", "replace").lower() or "image/jpeg"
        p = z + 1
        if p >= len(payload):
            continue
        ptype = payload[p]
        p = _id3_text_term(enc, payload, p + 1)
        blob = payload[p:]
        if sniff_mime(blob):
            mime = sniff_mime(blob)
        if blob and (sniff_mime(blob) or mime.startswith("image/")):
            out.append((ptype, blob, mime))
    return out


def _walk_mp4_boxes(buf: bytes, off: int, end: int, found: list) -> None:
    while off + 8 <= end:
        sz = _u32(buf, off)
        typ = buf[off + 4 : off + 8]
        hdr = 8
        if sz == 1 and off + 16 <= end:
            sz = int.from_bytes(buf[off + 8 : off + 16], "big")
            hdr = 16
        if sz < 8 or off + sz > end:
            break
        payload_off = off + hdr
        if typ == b"meta":
            # version/flags (4) then children
            _walk_mp4_boxes(buf, payload_off + 4, off + sz, found)
        elif typ in (b"moov", b"udta", b"ilst", b"trak", b"mdia"):
            _walk_mp4_boxes(buf, payload_off, off + sz, found)
        elif typ == b"covr":
            _covr_data(buf, payload_off, off + sz, found)
        off += sz


def _covr_data(buf: bytes, off: int, end: int, found: list) -> None:
    while off + 8 <= end:
        sz = _u32(buf, off)
        typ = buf[off + 4 : off + 8]
        if sz < 8 or off + sz > end:
            break
        if typ == b"data" and sz >= 16:
            # 8 byte box hdr + 4 type + 4 locale + image
            kind = _u32(buf, off + 8)
            blob = buf[off + 16 : off + sz]
            mime = sniff_mime(blob)
            if not mime:
                mime = "image/png" if kind == 14 else "image/jpeg"
            if blob:
                found.append((3, blob, mime))
                return
        off += sz


def _read_mp4_covr(data: bytes) -> list[tuple[int, bytes, str]]:
    found: list = []
    # walk top-level (file may start with ftyp then moov, or mdat first)
    off, end = 0, len(data)
    while off + 8 <= end:
        sz = _u32(data, off)
        typ = data[off + 4 : off + 8]
        hdr = 8
        if sz == 1 and off + 16 <= end:
            sz = int.from_bytes(data[off + 8 : off + 16], "big")
            hdr = 16
        if sz < 8:
            break
        if typ == b"moov":
            _walk_mp4_boxes(data, off + hdr, off + sz, found)
            break
        if off + sz > end:
            break
        off += sz
    return found


def _read_from(path: str, offset: int, n: int) -> bytes:
    try:
        with _open_ro(path) as f:
            if offset:
                f.seek(offset)
            return f.read(n)
    except OSError:
        return b""


def _flac_payload(path: str, head: bytes) -> bytes:
    """Bytes starting at the fLaC marker, skipping a leading ID3v2 tag."""
    if head.startswith(b"fLaC"):
        return head
    end = _id3_span(head)
    if end < len(head) and head[end:end + 4] == b"fLaC":
        return head[end:]
    if end >= len(head) and end > 0:
        more = _read_from(path, end, 2 * 1024 * 1024)
        if more.startswith(b"fLaC"):
            return more
    return b""


def _read_dsf_id3(path: str, head: bytes) -> list[tuple[int, bytes, str]]:
    """DSF trailing ID3v2: the metadata pointer is a little-endian u64 at offset 20."""
    if len(head) < 28 or head[:4] != b"DSD ":
        return []
    meta = int.from_bytes(head[20:28], "little")
    if meta == 0:
        return []
    try:
        with _open_ro(path) as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            if meta >= end or meta < 28:
                return []
            f.seek(meta)
            data = f.read(min(2 * 1024 * 1024, end - meta))
    except OSError:
        return []
    return _read_id3_apic(data)


def embedded_pictures(path: str) -> list[tuple[int, bytes, str]]:
    """Read embedded pictures. Never writes. Returns (type, bytes, mime)."""
    try:
        with _open_ro(path) as f:
            # 2 MiB is enough for tags + a front cover; larger covers may
            # live later in the file (MP4 moov-after-mdat, DSF trailing ID3).
            head = f.read(2 * 1024 * 1024)
    except OSError:
        return []
    ext = Path(path).suffix.lower()
    pics: list[tuple[int, bytes, str]] = []
    if head.startswith(b"ID3"):
        pics.extend(_read_id3_apic(head))
    if head.startswith(b"fLaC") or ext == ".flac" or (head.startswith(b"ID3") and _flac_payload(path, head)):
        payload = _flac_payload(path, head)
        if payload:
            pics.extend(_read_flac_pictures(payload))
        if pics:
            return pics
    if ext in {".dsf"} or head.startswith(b"DSD "):
        pics.extend(_read_dsf_id3(path, head))
        if pics:
            return pics
    if head.startswith(b"ID3") or ext in {".mp3", ".mp2"}:
        if not pics:
            pics = _read_id3_apic(head)
    elif ext in {".m4a", ".m4b", ".mp4", ".alac"} or _looks_mp4(head):
        pics = _read_mp4_covr(head)
        if not pics:
            pics = _read_mp4_covr_full(path)
    return pics


def _looks_mp4(head: bytes) -> bool:
    return len(head) >= 8 and head[4:8] == b"ftyp"


def _read_mp4_covr_full(path: str) -> list[tuple[int, bytes, str]]:
    """If moov is after mdat, read the moov box only (still read-only)."""
    try:
        with _open_ro(path) as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            pos = 0
            f.seek(0)
            while pos + 8 <= end:
                f.seek(pos)
                hdr = f.read(16)
                if len(hdr) < 8:
                    break
                sz = _u32(hdr, 0)
                typ = hdr[4:8]
                if sz == 1 and len(hdr) >= 16:
                    sz = int.from_bytes(hdr[8:16], "big")
                if typ == b"moov" and 8 < sz <= 8 * 1024 * 1024:
                    f.seek(pos)
                    data = f.read(sz)
                    found: list = []
                    _walk_mp4_boxes(data, 8 if _u32(data, 0) != 1 else 16, len(data), found)
                    return found
                if sz < 8:
                    break
                pos += sz
    except OSError:
        return []
    return []


def pick_picture(pics: list[tuple[int, bytes, str]]) -> tuple[bytes, str] | None:
    if not pics:
        return None
    for ptype, blob, mime in pics:
        if ptype == 3 and blob:
            return blob, mime
    return pics[0][1], pics[0][2]


def folder_cover(track_or_album: str, artist: str = "", album: str = "") -> str | None:
    """Pick a folder image: cover/folder/front, then 'Artist - Album', then
    the only image, then the largest. Any *.jpg / *.jpeg / *.png name."""
    p = Path(track_or_album)
    folder = p if p.is_dir() else p.parent
    if not folder.is_dir():
        return None
    images: list[tuple[str, str, int]] = []  # path, lower name, size
    try:
        for name in os.listdir(folder):
            cand = folder / name
            if cand.suffix.lower() not in _IMAGE_EXT or not cand.is_file():
                continue
            try:
                images.append((str(cand), name.lower(), int(cand.stat().st_size)))
            except OSError:
                continue
    except OSError:
        return None
    if not images:
        return None
    by_stem: dict[str, list[tuple[str, int]]] = {}
    for path, low, size in images:
        by_stem.setdefault(Path(low).stem, []).append((path, size))
    for stem in PREFERRED_STEMS:
        cands = by_stem.get(stem)
        if not cands:
            continue
        # Prefer jpeg over png when both exist, matching the old FOLDER_NAMES order.
        cands = sorted(cands, key=lambda item: 0 if Path(item[0]).suffix.lower() in {".jpg", ".jpeg"} else 1)
        return cands[0][0]
    artist = (artist or "").strip() or folder.parent.name
    album = (album or "").strip() or folder.name
    want = f"{artist} - {album}".lower()
    named = by_stem.get(want)
    if named:
        return named[0][0]
    if len(images) == 1:
        return images[0][0]
    images.sort(key=lambda item: item[2], reverse=True)
    return images[0][0]


def _file_key(path: str) -> str:
    try:
        st = os.stat(path)
        raw = f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        raw = os.path.abspath(path)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _atomic_write(dest: Path, data: bytes) -> None:
    refuse_write(dest, "album art cache")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".art.", suffix=dest.suffix, dir=str(dest.parent))
    try:
        refuse_write(tmp, "album art cache")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def cache_bytes(data: bytes, mime: str, key: str, cache: str | None = None) -> str:
    mime = mime or sniff_mime(data) or "image/jpeg"
    dest = Path(cache_dir(cache)) / f"{key}{ext_for_mime(mime)}"
    if dest.is_file() and dest.stat().st_size == len(data):
        return str(dest)
    _atomic_write(dest, data)
    return str(dest)


def resolve_art(
    track_path: str | None,
    cache: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    """Locate art for a track. Writes only into the art cache dir.

    Returns {path, source, mime} where source is embedded, folder, or
    placeholder (path is None).
    """
    empty = {"path": None, "source": "placeholder", "mime": ""}
    if track_path:
        pics = embedded_pictures(track_path)
        picked = pick_picture(pics)
        if picked:
            blob, mime = picked
            path = cache_bytes(blob, mime, "emb-" + _file_key(track_path), cache)
            return {"path": path, "source": "embedded", "mime": mime}
    album_dir = folder
    if not album_dir and track_path:
        album_dir = str(Path(track_path).parent)
    cover = folder_cover(album_dir) if album_dir else None
    if cover:
        try:
            with _open_ro(cover) as f:
                blob = f.read(8 * 1024 * 1024)
        except OSError:
            blob = b""
        mime = sniff_mime(blob)
        if blob and mime:
            path = cache_bytes(blob, mime, "dir-" + _file_key(cover), cache)
            return {"path": path, "source": "folder", "mime": mime}
    return empty
