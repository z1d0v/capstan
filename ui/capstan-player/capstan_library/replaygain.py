"""ReplayGain catalog for the device index and display (read-only).

`replaygain.json` is the catalog the host tools write. Search order:
$CAPSTAN_REPLAYGAIN, ~/.local/share/capstan-player/replaygain.json,
/usr/share/capstan-player/replaygain.json, then an optional music-root
replaygain.json (copied to the destination by `capstan-sync --replaygain`).
Missing values and unknown paths return an empty record. Nothing here
writes tags or modifies audio; MPD reads `.capstan-replaygain` sidecars
as a fallback when a file has no RG tags.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from capstan_ui import config as _config

CATALOG_NAME = "replaygain.json"
SIDECAR_NAME = ".capstan-replaygain"
SIDECAR_HEADER = "#capstan-rg 1"


@dataclass(frozen=True)
class TrackGain:
    path: str = ""
    track_gain: float | None = None
    track_peak: float | None = None
    album_gain: float | None = None
    album_peak: float | None = None

    def has_data(self) -> bool:
        return any(
            v is not None
            for v in (self.track_gain, self.track_peak, self.album_gain, self.album_peak)
        )


def format_gain(value: float | None) -> str:
    if value is None:
        return ""
    return f"{float(value):.2f}"


def format_peak(value: float | None) -> str:
    if value is None:
        return ""
    return f"{float(value):.6f}"


def display(rec: TrackGain) -> str:
    """Short facts line for the UI. Empty when the catalog has no data."""
    if not rec.has_data():
        return ""
    parts: list[str] = []
    if rec.album_gain is not None:
        parts.append(f"album {format_gain(rec.album_gain)} dB")
    if rec.track_gain is not None:
        parts.append(f"track {format_gain(rec.track_gain)} dB")
    return "  ·  ".join(parts)


def _parse_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    return float(raw)


def _rel(path: str) -> str:
    return str(PurePosixPath(str(path).replace("\\", "/")))


def _track_from_entry(path: str, entry: Mapping[str, Any]) -> TrackGain:
    return TrackGain(
        path=_rel(path),
        track_gain=_parse_float(entry.get("track_gain")),
        track_peak=_parse_float(entry.get("track_peak")),
        album_gain=_parse_float(entry.get("album_gain")),
        album_peak=_parse_float(entry.get("album_peak")),
    )


def tracks_from_json(data: Mapping[str, Any]) -> list[TrackGain]:
    raw = data.get("tracks", [])
    out: list[TrackGain] = []
    if isinstance(raw, Mapping):
        items = [(str(k), v) for k, v in raw.items() if isinstance(v, Mapping)]
    elif isinstance(raw, list):
        items = []
        for entry in raw:
            if isinstance(entry, Mapping):
                items.append((str(entry.get("path") or entry.get("file") or ""), entry))
    else:
        items = []
    for path, entry in items:
        key = _rel(path)
        if key and key not in (".", "/"):
            out.append(_track_from_entry(key, entry))
    return out


def catalog_paths(music_dir: str | os.PathLike | None = None) -> list[Path]:
    env = _config.get("CAPSTAN_REPLAYGAIN")
    out = [Path(env)] if env else []
    out += [
        Path.home() / ".local/share/capstan-player" / CATALOG_NAME,
        Path("/usr/share/capstan-player") / CATALOG_NAME,
    ]
    if music_dir:
        out.append(Path(music_dir) / CATALOG_NAME)
    return out


def load_catalog(path: str | os.PathLike | None = None,
                 music_dir: str | os.PathLike | None = None) -> list[TrackGain]:
    paths = [Path(path)] if path else catalog_paths(music_dir)
    for p in paths:
        if not p.is_file():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(raw, dict):
            return tracks_from_json(raw)
    return []


def lookup(tracks: list[TrackGain], path: str) -> TrackGain:
    key = _rel(path)
    name = PurePosixPath(key).name
    for rec in tracks:
        if rec.path == key or rec.path.endswith("/" + key):
            return rec
    # basename match when the caller only has a file name
    hits = [rec for rec in tracks if PurePosixPath(rec.path).name == name]
    if len(hits) == 1:
        return hits[0]
    return TrackGain(path=key)


def has_data(tracks: list[TrackGain], path: str) -> bool:
    return lookup(tracks, path).has_data()


def catalog_library_total(path: str | os.PathLike | None = None,
                          music_dir: str | os.PathLike | None = None) -> int | None:
    """library_tracks from the catalog document, if present."""
    paths = [Path(path)] if path else catalog_paths(music_dir)
    for pth in paths:
        if not pth.is_file():
            continue
        try:
            raw = json.loads(pth.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(raw, dict) and raw.get("library_tracks") is not None:
            return int(raw["library_tracks"])
    return None


def analysed_counts(tracks: list[TrackGain], library_total: int | None = None) -> tuple[int, int]:
    """(N analysed, M in library) for the sound-page coverage line."""
    n = sum(1 for rec in tracks if rec.has_data())
    m = library_total if library_total is not None else len(tracks)
    return n, int(m)


def analysed_line(tracks: list[TrackGain] | None = None,
                  total: int | None = None, *,
                  path: str | os.PathLike | None = None,
                  music_dir: str | os.PathLike | None = None) -> str:
    """Sound-page line: 'N of M tracks analysed'."""
    if tracks is None:
        tracks = load_catalog(path, music_dir)
    if total is None:
        total = catalog_library_total(path, music_dir)
    n, m = analysed_counts(tracks, total)
    return f"{n} of {m} tracks analysed"
