"""Fetch missing folder covers from MusicBrainz / Cover Art Archive.

Covers are written to a separate output directory, never into the music
source tree. The file name is cover.jpg, which is what the on-device
art loader looks for first.
"""
from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path
from typing import Sequence

from .config import fill_from_args, load
from .mb import MusicBrainz
from .music import AlbumFolder, scan_library
from .util import atomic_write_bytes, expand, refuse_under_source

# 640 is the full-screen player cover size in capstan_library.thumbs.
DEFAULT_SIZE = 640


def resize_jpeg(data: bytes, size: int) -> bytes:
    """Downscale to fit inside `size` x `size`, keeping aspect ratio.

    If Pillow is not available, the original bytes are returned unchanged.
    """
    if size <= 0:
        return data
    try:
        from PIL import Image
    except ImportError:
        return data
    try:
        im = Image.open(io.BytesIO(data))
        im = im.convert("RGB")
        im.thumbnail((size, size), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        im.save(out, format="JPEG", quality=90, optimize=True)
        return out.getvalue()
    except Exception:
        # Keep the original if it does not decode; the caller still saves it
        # only when it looks like an image.
        return data


def output_path(covers_dir: Path, album: AlbumFolder) -> Path:
    return covers_dir / album.relative / "cover.jpg"


def fetch_album_cover(
    album: AlbumFolder,
    covers_dir: Path,
    mb: MusicBrainz,
    *,
    size: int = DEFAULT_SIZE,
    overwrite: bool = False,
) -> str:
    """Return a short status: wrote, skipped, missing, or no-art."""
    dest = output_path(covers_dir, album)
    if album.cover is not None and not overwrite:
        return "has-cover"
    if dest.is_file() and not overwrite:
        return "exists"
    found = mb.find_release(album.artist, album.title)
    if not found:
        return "not-found"
    art = mb.cover_bytes(found, size=size)
    if not art:
        return "no-art"
    body, _url = art
    body = resize_jpeg(body, size)
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(dest, body)
    return "wrote"


def run(
    music: str | Path,
    covers_dir: str | Path,
    mb: MusicBrainz,
    *,
    size: int = DEFAULT_SIZE,
    overwrite: bool = False,
) -> list[tuple[AlbumFolder, str]]:
    source = expand(music)
    out = expand(covers_dir)
    refuse_under_source(out, source, "covers")
    out.mkdir(parents=True, exist_ok=True)
    results: list[tuple[AlbumFolder, str]] = []
    for album in scan_library(source):
        if album.cover is not None and not overwrite:
            results.append((album, "has-cover"))
            continue
        status = fetch_album_cover(album, out, mb, size=size, overwrite=overwrite)
        results.append((album, status))
    return results


def format_report(results: list[tuple[AlbumFolder, str]]) -> str:
    counts: dict[str, int] = {}
    lines = ["capstan-fetch-covers"]
    for album, status in results:
        counts[status] = counts.get(status, 0) + 1
        label = f"{album.artist} - {album.title}"
        lines.append(f"  {status}: {label} ({album.relative})")
    lines.append(
        "summary: "
        + ", ".join(f"{name} {counts[name]}" for name in sorted(counts))
    )
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="capstan-fetch-covers",
        description=(
            "look up a cover.jpg on MusicBrainz and Cover Art Archive for album "
            "folders that have no folder image, and save it in a separate output directory"
        ),
    )
    p.add_argument("--config", help="config file (key=value)")
    p.add_argument("--music", help="local music folder to scan (never written)")
    p.add_argument("--output", dest="covers_dir", help="directory to write cover.jpg files into")
    p.add_argument("--user-agent", dest="user_agent", help="descriptive User-Agent for MusicBrainz")
    p.add_argument("--size", type=int, default=DEFAULT_SIZE, help=f"longest side in pixels (default {DEFAULT_SIZE}; pass 1200 for the larger Cover Art Archive front)")
    p.add_argument("--overwrite", action="store_true", help="replace covers already in the output directory")
    p.add_argument("--interval", type=float, default=1.0, help="minimum seconds between MusicBrainz requests (default 1)")
    p.add_argument("--mb-base", dest="mb_base", help="MusicBrainz API base URL")
    p.add_argument("--caa-base", dest="caa_base", help="Cover Art Archive base URL")
    return p


def main(argv: Sequence[str] | None = None, *, mb: MusicBrainz | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    settings = load(args.config, fill_from_args(args))
    if not settings.music:
        sys.stderr.write("capstan-fetch-covers: music folder is required (--music)\n")
        return 2
    if not settings.covers_dir:
        sys.stderr.write("capstan-fetch-covers: output directory is required (--output)\n")
        return 2
    client_mb = mb or MusicBrainz(
        mb_base=settings.mb_base,
        caa_base=settings.caa_base,
        user_agent=settings.user_agent,
        min_interval=args.interval,
    )
    try:
        results = run(settings.music, settings.covers_dir, client_mb, size=args.size, overwrite=args.overwrite)
    except (ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"capstan-fetch-covers: {exc}\n")
        return 2
    sys.stdout.write(format_report(results))
    # A run that found nothing is still a successful scan.
    return 0


if __name__ == "__main__":
    sys.exit(main())
