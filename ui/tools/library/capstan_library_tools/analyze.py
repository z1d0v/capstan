"""Analyse a music library with ffmpeg ebur128 and write replaygain.json.

Track gain is the -18 LUFS ReplayGain 2.0 reference minus the track's
integrated loudness. Album gain uses the combined loudness of the album.
Peaks are true-peak, stored linear. The music source is never written:
output goes only to the catalog file. Analysis is incremental: tracks
whose size and mtime have not changed are reused. DSD (dsf/dff) is
measured when ffmpeg can decode it, otherwise it is skipped with a note.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from .config import fill_from_args, load
from .music import iter_audio
from .replaygain import (
    TrackGain,
    catalog_to_json,
    load_catalog_document,
    relpath_key,
    resolve_catalog_path,
    tracks_from_json,
)
from .util import AUDIO_EXTS, atomic_write_json, expand

REFERENCE_LUFS = -18.0
DSD_EXTS = frozenset({".dsf", ".dff"})
_SUMMARY_I = re.compile(
    r"Integrated loudness:\s*I:\s*([+-]?\d+(?:\.\d+)?)\s*LUFS",
    re.IGNORECASE | re.DOTALL,
)
_SUMMARY_PEAK = re.compile(
    r"True peak:\s*Peak:\s*([+-]?\d+(?:\.\d+)?)\s*dBFS",
    re.IGNORECASE | re.DOTALL,
)

MeasureFn = Callable[[Sequence[Path]], tuple[float, float]]


@dataclass
class Skip:
    path: str
    note: str


@dataclass
class AnalyseResult:
    tracks: list[TrackGain]
    skipped: list[Skip]
    analysed: int
    unchanged: int
    catalog: Path


def file_stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))
    return int(st.st_size), int(mtime_ns)


def peak_db_to_linear(db: float) -> float:
    return 10.0 ** (float(db) / 20.0)


def gain_from_loudness(integrated_lufs: float, reference: float = REFERENCE_LUFS) -> float:
    return float(reference) - float(integrated_lufs)


def parse_ebur128(stderr: str) -> tuple[float, float]:
    """Return (integrated LUFS, true-peak dBFS) from ffmpeg ebur128 log."""
    integ = _SUMMARY_I.search(stderr)
    peak = _SUMMARY_PEAK.search(stderr)
    if not integ or not peak:
        raise ValueError("ffmpeg ebur128 summary was missing integrated loudness or true peak")
    return float(integ.group(1)), float(peak.group(1))


def measure_ffmpeg(paths: Sequence[Path], *, ffmpeg: str = "ffmpeg", timeout: int = 120) -> tuple[float, float]:
    """Integrated LUFS and true-peak dBFS for one file, or several as an album."""
    if not paths:
        raise ValueError("no files to measure")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info"]
    if len(paths) == 1:
        cmd += ["-i", str(paths[0]), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"]
    else:
        # Decode each file to a common rate, then concat, so albums with
        # mixed formats still measure as one programme.
        parts: list[str] = []
        for i, path in enumerate(paths):
            cmd += ["-i", str(path)]
            parts.append(f"[{i}:a]aresample=48000,aformat=sample_fmts=flt,asetpts=PTS-STARTPTS[a{i}]")
        labels = "".join(f"[a{i}]" for i in range(len(paths)))
        parts.append(f"{labels}concat=n={len(paths)}:v=0:a=1,ebur128=peak=true")
        cmd += ["-filter_complex", ";".join(parts), "-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"ffmpeg not found: {ffmpeg}") from exc
    log = (proc.stderr or "") + (proc.stdout or "")
    if proc.returncode != 0:
        raise RuntimeError(log.strip() or f"ffmpeg exited {proc.returncode}")
    return parse_ebur128(log)


def _is_unchanged(existing: TrackGain | None, size: int, mtime_ns: int) -> bool:
    if existing is None or not existing.has_data():
        return False
    return existing.size == size and existing.mtime_ns == mtime_ns and existing.track_gain is not None and existing.track_peak is not None


def _note_for(path: Path, exc: Exception) -> str:
    ext = path.suffix.lower()
    err = str(exc).splitlines()[0] if str(exc) else "ffmpeg failed"
    if ext in DSD_EXTS:
        return f"ffmpeg could not decode this DSD file ({err})"
    return f"ffmpeg could not analyse this file ({err})"


def analyse_library(
    music: str | Path,
    *,
    existing: Sequence[TrackGain] | None = None,
    measure: MeasureFn | None = None,
    ffmpeg: str = "ffmpeg",
    force: bool = False,
    reference: float = REFERENCE_LUFS,
) -> tuple[list[TrackGain], list[Skip], int, int]:
    """Return (tracks, skipped, analysed_count, unchanged_count). Never writes audio."""
    root = expand(music)
    if not root.is_dir():
        raise FileNotFoundError(f"music folder not found: {root}")
    measure = measure or (lambda paths: measure_ffmpeg(paths, ffmpeg=ffmpeg))
    prev = {t.path: t for t in (existing or [])}
    skipped: list[Skip] = []
    analysed = 0
    unchanged = 0

    # Collect files by album directory, in walk order.
    albums: dict[str, list[tuple[Path, str, int, int]]] = {}
    for path in iter_audio(root):
        if path.suffix.lower() not in AUDIO_EXTS:
            continue
        rel = relpath_key(str(path.relative_to(root)))
        size, mtime_ns = file_stamp(path)
        album = "" if str(PurePosixPath(rel).parent) == "." else str(PurePosixPath(rel).parent)
        albums.setdefault(album, []).append((path, rel, size, mtime_ns))

    tracks: list[TrackGain] = []
    for album, files in albums.items():
        measured: list[TrackGain] = []
        album_inputs: list[Path] = []
        album_stale = False
        prev_album = {
            Path(t.path).name: t
            for t in prev.values()
            if t.album_dir == album
        }
        current_names = {rel.split("/")[-1] for _, rel, _, _ in files}
        if set(prev_album) != current_names:
            album_stale = True

        for path, rel, size, mtime_ns in files:
            old = prev.get(rel)
            if not force and _is_unchanged(old, size, mtime_ns):
                unchanged += 1
                measured.append(
                    replace(old, size=size, mtime_ns=mtime_ns) if old is not None else TrackGain(path=rel)
                )
                album_inputs.append(path)
                continue
            try:
                integ, peak_db = measure([path])
            except (RuntimeError, ValueError, OSError) as exc:
                skipped.append(Skip(path=rel, note=_note_for(path, exc)))
                album_stale = True
                continue
            analysed += 1
            album_stale = True
            measured.append(
                TrackGain(
                    path=rel,
                    track_gain=gain_from_loudness(integ, reference),
                    track_peak=peak_db_to_linear(peak_db),
                    size=size,
                    mtime_ns=mtime_ns,
                )
            )
            album_inputs.append(path)

        # Album loudness from the tracks we could decode. Reuse previous
        # album values only when every track in the folder was unchanged.
        album_gain = None
        album_peak = None
        if measured and not album_stale and not force:
            album_gain = measured[0].album_gain
            album_peak = measured[0].album_peak
        elif len(album_inputs) == 1 and measured:
            # A single-track album: the album programme is the track.
            album_gain = measured[0].track_gain
            album_peak = measured[0].track_peak
        elif len(album_inputs) > 1:
            try:
                integ, peak_db = measure(album_inputs)
                album_gain = gain_from_loudness(integ, reference)
                album_peak = peak_db_to_linear(peak_db)
            except (RuntimeError, ValueError, OSError):
                # Fall back to max track peak and leave album gain unset
                # rather than inventing a combined loudness.
                peaks = [t.track_peak for t in measured if t.track_peak is not None]
                album_peak = max(peaks) if peaks else None

        for rec in measured:
            tracks.append(
                replace(rec, album_gain=album_gain, album_peak=album_peak)
            )

    tracks.sort(key=lambda t: t.path)
    return tracks, skipped, analysed, unchanged


def format_report(result: AnalyseResult) -> str:
    lines = [
        "capstan-analyze-replaygain",
        f"catalog: {result.catalog}",
        f"analysed: {result.analysed}",
        f"unchanged: {result.unchanged}",
        f"skipped: {len(result.skipped)}",
        f"tracks: {len(result.tracks)}",
    ]
    for item in result.skipped:
        lines.append(f"  skip {item.path}: {item.note}")
    lines.append(f"wrote {result.catalog}")
    return "\n".join(lines) + "\n"


def run_analyse(
    music: str | Path,
    catalog: str | Path,
    *,
    measure: MeasureFn | None = None,
    ffmpeg: str = "ffmpeg",
    force: bool = False,
) -> AnalyseResult:
    dest = Path(catalog)
    existing: list[TrackGain] = []
    if dest.is_file():
        try:
            existing = tracks_from_json(load_catalog_document(dest))
        except (OSError, ValueError):
            existing = []
    tracks, skipped, analysed, unchanged = analyse_library(
        music, existing=existing, measure=measure, ffmpeg=ffmpeg, force=force
    )
    # Count every audio file (including skips) so the UI can say N of M.
    root = expand(music)
    library_tracks = sum(1 for p in iter_audio(root) if p.suffix.lower() in AUDIO_EXTS)
    payload = catalog_to_json(
        tracks,
        library_tracks=library_tracks,
        skipped=[{"path": s.path, "note": s.note} for s in skipped],
    )
    atomic_write_json(dest, payload)
    return AnalyseResult(
        tracks=tracks,
        skipped=skipped,
        analysed=analysed,
        unchanged=unchanged,
        catalog=dest,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="capstan-analyze-replaygain",
        description=(
            "measure a music library with ffmpeg ebur128 (true peak) and write "
            "replaygain.json. never modifies audio files. incremental by size and mtime"
        ),
    )
    p.add_argument("--config", help="config file (key=value). default: ~/.config/capstan-player/host.conf")
    p.add_argument("--music", help="local music folder to read (never written)")
    p.add_argument(
        "--output",
        dest="replaygain_json",
        default="",
        help=(
            "catalog path (default: $CAPSTAN_REPLAYGAIN, or data_dir/replaygain.json, "
            "or ~/.local/share/capstan-player/replaygain.json)"
        ),
    )
    p.add_argument("--ffmpeg", dest="ffmpeg_bin", default="", help="path to ffmpeg (default: ffmpeg on PATH)")
    p.add_argument("--force", action="store_true", help="re-analyse every track, even if size and mtime match")
    return p


def main(argv: Sequence[str] | None = None, *, measure: MeasureFn | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    settings = load(args.config, fill_from_args(args))
    if not settings.music:
        sys.stderr.write("capstan-analyze-replaygain: music folder is required (--music or config music=)\n")
        return 2
    ffmpeg = args.ffmpeg_bin or shutil.which("ffmpeg") or "ffmpeg"
    catalog = resolve_catalog_path(args.replaygain_json or settings.replaygain_json, settings.data_dir)
    try:
        result = run_analyse(
            settings.music,
            catalog,
            measure=measure,
            ffmpeg=ffmpeg,
            force=bool(args.force),
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        sys.stderr.write(f"capstan-analyze-replaygain: {exc}\n")
        return 2
    sys.stdout.write(format_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
