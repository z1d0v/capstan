"""Walk a music tree, read tags, and detect folder covers.

Tag reading uses stdlib parsers for ID3v2 and FLAC Vorbis comments so
report-only tools work without mutagen. If mutagen is installed it is
preferred, because it covers more formats (DSF, MP4, Ogg).
"""
from __future__ import annotations

import os
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

from .util import AUDIO_EXTS, FOLDER_COVER_STEMS, IMAGE_EXTS, expand

# Keys we care about, stored in lowercase.
TAG_KEYS = (
    "title",
    "artist",
    "album",
    "albumartist",
    "artistsort",
    "albumartistsort",
    "albumsort",
    "titlesort",
    "tracknumber",
)


@dataclass
class Track:
    path: Path
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return self.tags.get("title") or self.path.stem

    @property
    def artist(self) -> str:
        return self.tags.get("artist") or ""

    @property
    def album(self) -> str:
        return self.tags.get("album") or self.path.parent.name

    @property
    def albumartist(self) -> str:
        return self.tags.get("albumartist") or ""

    def display_artist(self) -> str:
        return self.albumartist or self.artist or self.path.parent.parent.name


@dataclass
class AlbumFolder:
    path: Path
    relative: Path
    tracks: list[Track] = field(default_factory=list)
    cover: Path | None = None

    @property
    def artist(self) -> str:
        values = [t.albumartist or t.artist for t in self.tracks if (t.albumartist or t.artist)]
        if not values:
            return self.path.parent.name
        return Counter(values).most_common(1)[0][0]

    @property
    def title(self) -> str:
        values = [t.album for t in self.tracks if t.album]
        if not values:
            return self.path.name
        return Counter(values).most_common(1)[0][0]


# ---------------------------------------------------------------------------
# Folder covers
# ---------------------------------------------------------------------------

def folder_cover(folder: Path) -> Path | None:
    """Pick a folder image in the same order as capstan_library.art.folder_cover."""
    if not folder.is_dir():
        return None
    images: list[tuple[Path, str, int]] = []
    try:
        for name in os.listdir(folder):
            cand = folder / name
            if cand.suffix.lower() not in IMAGE_EXTS or not cand.is_file():
                continue
            try:
                images.append((cand, name.lower(), int(cand.stat().st_size)))
            except OSError:
                continue
    except OSError:
        return None
    if not images:
        return None
    by_stem: dict[str, list[tuple[Path, int]]] = {}
    for path, low, size in images:
        by_stem.setdefault(Path(low).stem, []).append((path, size))
    for stem in FOLDER_COVER_STEMS:
        cands = by_stem.get(stem)
        if not cands:
            continue
        cands = sorted(cands, key=lambda item: 0 if item[0].suffix.lower() in {".jpg", ".jpeg"} else 1)
        return cands[0][0]
    if len(images) == 1:
        return images[0][0]
    images.sort(key=lambda item: item[2], reverse=True)
    return images[0][0]


def has_folder_cover(folder: Path) -> bool:
    return folder_cover(folder) is not None


# ---------------------------------------------------------------------------
# Tag readers
# ---------------------------------------------------------------------------

def _id3_synchsafe(b: bytes) -> int:
    n = 0
    for x in b:
        n = (n << 7) | (x & 0x7F)
    return n


def _decode_id3_text(payload: bytes) -> str:
    if not payload:
        return ""
    enc, data = payload[0], payload[1:]
    try:
        if enc == 0:
            text = data.decode("latin-1", "replace")
        elif enc == 1:
            text = data.decode("utf-16", "replace")
        elif enc == 2:
            text = data.decode("utf-16-be", "replace")
        elif enc == 3:
            text = data.decode("utf-8", "replace")
        else:
            text = data.decode("utf-8", "replace")
    except Exception:
        text = data.decode("utf-8", "replace")
    # ID3 text frames may be null-terminated or contain multiple values.
    return text.split("\x00", 1)[0].strip()


_ID3_MAP = {
    "TIT2": "title",
    "TPE1": "artist",
    "TPE2": "albumartist",
    "TALB": "album",
    "TSOP": "artistsort",
    "TSO2": "albumartistsort",
    "TSOA": "albumsort",
    "TSOT": "titlesort",
    "TRCK": "tracknumber",
}

_TXXX_MAP = {
    "ALBUMARTIST": "albumartist",
    "ALBUM ARTIST": "albumartist",
    "ALBUM_ARTIST": "albumartist",
    "ARTISTSORT": "artistsort",
    "ALBUMARTISTSORT": "albumartistsort",
    "ALBUM SORT": "albumsort",
    "ALBUMSORT": "albumsort",
    "TITLESORT": "titlesort",
}


def _read_id3(data: bytes) -> dict[str, str]:
    if not data.startswith(b"ID3") or len(data) < 10:
        return {}
    ver = data[3]
    size = _id3_synchsafe(data[6:10])
    body = data[10:10 + size]
    out: dict[str, str] = {}
    off = 0
    while off + 10 <= len(body):
        fid = body[off:off + 4]
        if fid == b"\x00\x00\x00\x00" or not all(32 <= c < 127 for c in fid):
            break
        if ver >= 4:
            flen = _id3_synchsafe(body[off + 4:off + 8])
        else:
            flen = int.from_bytes(body[off + 4:off + 8], "big")
        payload = body[off + 10:off + 10 + flen]
        off = off + 10 + flen
        name = fid.decode("ascii", "replace")
        if name in _ID3_MAP and payload:
            val = _decode_id3_text(payload)
            if val and _ID3_MAP[name] not in out:
                out[_ID3_MAP[name]] = val
        elif name == "TXXX" and payload:
            enc = payload[0] if payload else 0
            rest = payload[1:]
            # description + value, encoding-aware terminator
            if enc in (1, 2):
                # utf-16: look for two NUL bytes
                i = 0
                desc = ""
                while i + 1 < len(rest):
                    if rest[i] == 0 and rest[i + 1] == 0:
                        try:
                            codec = "utf-16-be" if enc == 2 else "utf-16"
                            # include BOM if present at start
                            desc = rest[:i].decode(codec, "replace")
                            val = rest[i + 2:].decode(codec, "replace")
                        except Exception:
                            desc, val = "", ""
                        break
                    i += 2
                else:
                    continue
            else:
                z = rest.find(b"\x00")
                if z < 0:
                    continue
                codec = "utf-8" if enc == 3 else "latin-1"
                desc = rest[:z].decode(codec, "replace")
                val = rest[z + 1:].decode(codec, "replace")
            desc = desc.strip().strip("\x00")
            val = val.strip().strip("\x00")
            key = _TXXX_MAP.get(desc.upper())
            if key and val and key not in out:
                out[key] = val
    return out


def _skip_id3_len(data: bytes) -> int:
    if not data.startswith(b"ID3") or len(data) < 10:
        return 0
    size = _id3_synchsafe(data[6:10])
    footer = 10 if data[5] & 0x10 else 0
    return 10 + size + footer


def _read_flac_vorbis(data: bytes) -> dict[str, str]:
    off = _skip_id3_len(data)
    if data[off:off + 4] != b"fLaC":
        return {}
    off += 4
    comments: dict[str, str] = {}
    for _ in range(64):
        if off + 4 > len(data):
            break
        head = data[off:off + 4]
        last = head[0] & 0x80
        kind = head[0] & 0x7F
        size = int.from_bytes(b"\x00" + head[1:], "big")
        off += 4
        block = data[off:off + size]
        off += size
        if kind == 4:
            comments = _parse_vorbis_comment(block)
        if last:
            break
    return comments


_VORBIS_MAP = {
    "TITLE": "title",
    "ARTIST": "artist",
    "ALBUM": "album",
    "ALBUMARTIST": "albumartist",
    "ALBUM ARTIST": "albumartist",
    "ALBUM_ARTIST": "albumartist",
    "ARTISTSORT": "artistsort",
    "ALBUMARTISTSORT": "albumartistsort",
    "ALBUMSORT": "albumsort",
    "TITLESORT": "titlesort",
    "TRACKNUMBER": "tracknumber",
}


def _parse_vorbis_comment(block: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    if len(block) < 8:
        return out
    try:
        vendor_len = struct.unpack_from("<I", block, 0)[0]
        p = 4 + vendor_len
        if p + 4 > len(block):
            return out
        n = struct.unpack_from("<I", block, p)[0]
        p += 4
        for _ in range(n):
            if p + 4 > len(block):
                break
            ln = struct.unpack_from("<I", block, p)[0]
            p += 4
            raw = block[p:p + ln].decode("utf-8", "replace")
            p += ln
            if "=" not in raw:
                continue
            key, _, val = raw.partition("=")
            mapped = _VORBIS_MAP.get(key.strip().upper())
            if mapped and val.strip() and mapped not in out:
                out[mapped] = val.strip()
    except Exception:
        return out
    return out


def _read_mutagen(path: Path) -> dict[str, str] | None:
    try:
        import mutagen  # type: ignore
    except ImportError:
        return None
    try:
        audio = mutagen.File(str(path), easy=True)
    except Exception:
        return None
    if audio is None:
        return None
    # easy tags are lists
    aliases = {
        "albumartist": ("albumartist", "album artist"),
        "artistsort": ("artistsort", "artist-sort"),
        "albumartistsort": ("albumartistsort", "albumartist-sort"),
        "albumsort": ("albumsort", "album-sort"),
        "titlesort": ("titlesort", "title-sort"),
        "title": ("title",),
        "artist": ("artist",),
        "album": ("album",),
        "tracknumber": ("tracknumber", "tracknumber"),
    }
    out: dict[str, str] = {}
    for dest, keys in aliases.items():
        for key in keys:
            val = audio.get(key)
            if val:
                text = val[0] if isinstance(val, list) else str(val)
                text = str(text).strip()
                if text:
                    out[dest] = text
                    break
    return out


def read_tags(path: Path) -> dict[str, str]:
    """Read the tags we care about from one file. Never writes."""
    # Prefer mutagen when it can see the file, fall back to stdlib parsers.
    tagged = _read_mutagen(path)
    if tagged:
        return tagged
    try:
        # 256 KiB is plenty for ID3v2 headers and FLAC comment blocks.
        with open(path, "rb") as fh:
            data = fh.read(256 * 1024)
    except OSError:
        return {}
    if data.startswith(b"ID3"):
        tags = _read_id3(data)
        if tags:
            # ID3 may be a preface to FLAC; merge FLAC comments (FLAC wins).
            flac = _read_flac_vorbis(data)
            if flac:
                merged = dict(tags)
                merged.update(flac)
                return merged
            return tags
    if b"fLaC" in data[:16] or data[0:4] == b"fLaC":
        return _read_flac_vorbis(data)
    return {}


# ---------------------------------------------------------------------------
# Walk
# ---------------------------------------------------------------------------

def iter_audio(root: Path) -> Iterator[Path]:
    root = expand(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in AUDIO_EXTS:
                yield Path(dirpath) / name


def scan_library(root: str | os.PathLike) -> list[AlbumFolder]:
    """Group audio files by their parent folder (one album folder each)."""
    root_p = expand(root)
    if not root_p.is_dir():
        raise FileNotFoundError(f"music folder not found: {root}")
    buckets: dict[Path, list[Track]] = defaultdict(list)
    for path in iter_audio(root_p):
        buckets[path.parent].append(Track(path=path, tags=read_tags(path)))
    albums: list[AlbumFolder] = []
    for folder, tracks in sorted(buckets.items(), key=lambda item: str(item[0]).casefold()):
        tracks.sort(key=lambda t: (t.tags.get("tracknumber") or "", t.path.name))
        rel = folder.relative_to(root_p)
        albums.append(
            AlbumFolder(
                path=folder,
                relative=rel,
                tracks=tracks,
                cover=folder_cover(folder),
            )
        )
    return albums


def all_tracks(albums: Iterable[AlbumFolder]) -> list[Track]:
    out: list[Track] = []
    for album in albums:
        out.extend(album.tracks)
    return out
