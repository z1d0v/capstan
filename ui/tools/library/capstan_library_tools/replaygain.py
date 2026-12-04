"""ReplayGain catalog (replaygain.json) and per-album destination sidecars.

The JSON catalog is the source of truth for the device index and display.
`capstan-sync --replaygain` turns it into one `.capstan-replaygain` TSV file
per album directory on the destination. Audio files are never modified;
ReplayGain tags are never written. Capstan's patched MPD reads the
TSV sidecar as a fallback when a file has no RG tags.

Sidecar format (UTF-8 TSV):

    #capstan-rg 1
    01 - Intro.flac<TAB>-7.32<TAB>0.988123<TAB>-8.10<TAB>0.995000

filename is the basename in that album directory. A field is left empty
when the value is missing. Peaks are linear (not dB). The decimal
separator is always '.'; gains have 2 decimal places and peaks 6.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping

from .util import atomic_write_text, expand

SIDECAR_NAME = ".capstan-replaygain"
SIDECAR_HEADER = "#capstan-rg 1"
SIDECAR_VERSION = 1
JSON_VERSION = 1
CATALOG_NAME = "replaygain.json"


@dataclass(frozen=True)
class TrackGain:
    """One track's ReplayGain values. Gains are dB; peaks are linear."""

    path: str  # relative to the music root, POSIX separators
    track_gain: float | None = None
    track_peak: float | None = None
    album_gain: float | None = None
    album_peak: float | None = None
    size: int | None = None
    mtime_ns: int | None = None

    @property
    def filename(self) -> str:
        return PurePosixPath(self.path).name

    @property
    def album_dir(self) -> str:
        parent = PurePosixPath(self.path).parent
        return "" if str(parent) == "." else str(parent)

    def has_data(self) -> bool:
        return any(
            v is not None
            for v in (self.track_gain, self.track_peak, self.album_gain, self.album_peak)
        )


def format_gain(value: float | None) -> str:
    """2 decimal places, or empty when missing. Always uses '.'."""
    if value is None:
        return ""
    return f"{float(value):.2f}"


def format_peak(value: float | None) -> str:
    """6 decimal places, linear, or empty when missing. Always uses '.'."""
    if value is None:
        return ""
    return f"{float(value):.6f}"


def _parse_float(raw: str) -> float | None:
    text = (raw or "").strip()
    if not text:
        return None
    return float(text)


def _check_filename(name: str) -> str:
    if not name or name in (".", ".."):
        raise ValueError("sidecar filename is empty")
    if "/" in name or "\\" in name:
        raise ValueError(f"sidecar filename must be a basename, got {name!r}")
    if "\t" in name or "\n" in name or "\r" in name:
        raise ValueError(f"sidecar filename must not contain tab or newline: {name!r}")
    return name


def format_sidecar_line(track: TrackGain) -> str:
    name = _check_filename(track.filename)
    return "\t".join(
        (
            name,
            format_gain(track.track_gain),
            format_peak(track.track_peak),
            format_gain(track.album_gain),
            format_peak(track.album_peak),
        )
    )


def format_sidecar(tracks: Iterable[TrackGain]) -> str:
    rows = [t for t in tracks if t.has_data() or t.filename]
    rows = sorted(rows, key=lambda t: t.filename)
    lines = [SIDECAR_HEADER, *(format_sidecar_line(t) for t in rows)]
    return "\n".join(lines) + "\n"


def parse_sidecar_line(line: str) -> TrackGain:
    parts = line.rstrip("\n\r").split("\t")
    while len(parts) < 5:
        parts.append("")
    name, track_gain, track_peak, album_gain, album_peak = parts[:5]
    return TrackGain(
        path=_check_filename(name),
        track_gain=_parse_float(track_gain),
        track_peak=_parse_float(track_peak),
        album_gain=_parse_float(album_gain),
        album_peak=_parse_float(album_peak),
    )


def parse_sidecar(text: str, *, album_dir: str = "") -> list[TrackGain]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != SIDECAR_HEADER:
        raise ValueError("not a capstan ReplayGain sidecar (expected '#capstan-rg 1')")
    out: list[TrackGain] = []
    prefix = f"{album_dir}/" if album_dir else ""
    for raw in lines[1:]:
        if not raw.strip() or raw.startswith("#"):
            continue
        rec = parse_sidecar_line(raw)
        out.append(
            TrackGain(
                path=f"{prefix}{rec.filename}",
                track_gain=rec.track_gain,
                track_peak=rec.track_peak,
                album_gain=rec.album_gain,
                album_peak=rec.album_peak,
            )
        )
    return out


def write_sidecar(path: str | os.PathLike, tracks: Iterable[TrackGain]) -> Path:
    dest = Path(path)
    atomic_write_text(dest, format_sidecar(tracks))
    return dest


def relpath_key(path: str) -> str:
    return str(PurePosixPath(str(path).replace("\\", "/")))


def tracks_from_json(data: Mapping[str, Any]) -> list[TrackGain]:
    """Accept a versioned catalog: {version, tracks: [ {...} ] or {path: {...}}}."""
    raw = data.get("tracks", [])
    items: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(raw, Mapping):
        items = [(str(k), v) for k, v in raw.items() if isinstance(v, Mapping)]
    elif isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, Mapping):
                continue
            path = entry.get("path") or entry.get("file") or ""
            items.append((str(path), entry))
    out: list[TrackGain] = []
    for path, entry in items:
        key = relpath_key(path)
        if not key or key in (".", "/"):
            continue
        out.append(
            TrackGain(
                path=key,
                track_gain=_optional_num(entry, "track_gain"),
                track_peak=_optional_num(entry, "track_peak"),
                album_gain=_optional_num(entry, "album_gain"),
                album_peak=_optional_num(entry, "album_peak"),
                size=_optional_int(entry, "size"),
                mtime_ns=_optional_int(entry, "mtime_ns"),
            )
        )
    return out


def _optional_num(entry: Mapping[str, Any], key: str) -> float | None:
    if key not in entry or entry[key] is None or entry[key] == "":
        return None
    return float(entry[key])


def _optional_int(entry: Mapping[str, Any], key: str) -> int | None:
    if key not in entry or entry[key] is None or entry[key] == "":
        return None
    return int(entry[key])


def catalog_to_json(tracks: Iterable[TrackGain], **meta: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": JSON_VERSION,
        "standard": meta.get("standard") or "ReplayGain 2.0",
        "reference_lufs": meta.get("reference_lufs", -18),
        "tracks": [],
    }
    if meta.get("library_tracks") is not None:
        payload["library_tracks"] = int(meta["library_tracks"])
    if meta.get("skipped"):
        payload["skipped"] = list(meta["skipped"])
    for rec_t in tracks:
        rec: dict[str, Any] = {"path": rec_t.path}
        if rec_t.track_gain is not None:
            rec["track_gain"] = rec_t.track_gain
        if rec_t.track_peak is not None:
            rec["track_peak"] = rec_t.track_peak
        if rec_t.album_gain is not None:
            rec["album_gain"] = rec_t.album_gain
        if rec_t.album_peak is not None:
            rec["album_peak"] = rec_t.album_peak
        if rec_t.size is not None:
            rec["size"] = int(rec_t.size)
        if rec_t.mtime_ns is not None:
            rec["mtime_ns"] = int(rec_t.mtime_ns)
        payload["tracks"].append(rec)
    return payload


def load_catalog_document(path: str | os.PathLike) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"replaygain catalog must be a JSON object: {path}")
    return raw


def load_catalog(path: str | os.PathLike) -> list[TrackGain]:
    return tracks_from_json(load_catalog_document(path))


def default_catalog_path(data_dir: str | os.PathLike | None = None) -> Path:
    env = os.environ.get("CAPSTAN_REPLAYGAIN")
    if env:
        return expand(env)
    if data_dir:
        return expand(data_dir) / CATALOG_NAME
    return expand("~/.local/share/capstan-player") / CATALOG_NAME


def resolve_catalog_path(
    explicit: str | os.PathLike | None = None,
    data_dir: str | os.PathLike | None = None,
    *,
    must_exist: bool = False,
) -> Path:
    path = expand(explicit) if explicit else default_catalog_path(data_dir)
    if must_exist and not path.is_file():
        raise FileNotFoundError(f"replaygain catalog not found: {path}")
    return path


def sidecars_from_catalog(tracks: Iterable[TrackGain]) -> dict[str, str]:
    """album-dir relative path -> sidecar text. Drops albums with no values."""
    grouped: dict[str, list[TrackGain]] = {}
    for track in tracks:
        if not track.has_data():
            continue
        grouped.setdefault(track.album_dir, []).append(track)
    out: dict[str, str] = {}
    for album_dir, rows in grouped.items():
        rel = f"{album_dir}/{SIDECAR_NAME}" if album_dir else SIDECAR_NAME
        out[rel] = format_sidecar(rows)
    return dict(sorted(out.items()))


def write_sidecars(
    dest_root: str | os.PathLike,
    tracks: Iterable[TrackGain],
    *,
    write_catalog: Mapping[str, Any] | None = None,
) -> list[str]:
    """Atomically write per-album sidecars (and optional catalog) under dest_root."""
    root = Path(dest_root)
    written: list[str] = []
    sidecars = sidecars_from_catalog(tracks)
    for rel, text in sidecars.items():
        atomic_write_text(root / rel, text)
        written.append(rel)
    if write_catalog is not None:
        from .util import atomic_write_json

        atomic_write_json(root / CATALOG_NAME, write_catalog)
        written.append(CATALOG_NAME)
    return written
