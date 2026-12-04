#!/usr/bin/env python3
"""Build a tiny synthetic Music tree with real headers and a cover image."""
from __future__ import annotations

import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "Music"


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sine(path: Path, codec: list[str], rate: int, duration: float = 0.4, metadata: dict[str, str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration={duration}",
    ]
    for k, v in (metadata or {}).items():
        cmd += ["-metadata", f"{k}={v}"]
    cmd += codec + [str(path)]
    run(cmd)


def write_cover(path: Path, color: tuple[int, int, int] = (232, 183, 48), size: int = 64) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image
        Image.new("RGB", (size, size), color).save(path)
        return
    except ImportError:
        pass
    # Minimal 1x1 PNG fallback, then we still have a folder cover.
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf"
        b"\xc0\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def write_dsf(path: Path, rate: int = 2822400, seconds: float = 0.2, channels: int = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    block = 4096
    samples = int(rate * seconds)
    ch_bytes = ((samples + 7) // 8)
    ch_bytes = ((ch_bytes + block - 1) // block) * block
    fmt_size = 52
    dsd_chunk = 28
    data_chunk = 12 + ch_bytes * channels
    file_size = dsd_chunk + fmt_size + data_chunk
    payload = b"\x00" * (ch_bytes * channels)
    with open(path, "wb") as f:
        f.write(b"DSD ")
        f.write(struct.pack("<Q", dsd_chunk))
        f.write(struct.pack("<Q", file_size))
        f.write(struct.pack("<Q", 0))
        f.write(b"fmt ")
        f.write(struct.pack("<Q", fmt_size))
        f.write(struct.pack("<I", 1))
        f.write(struct.pack("<I", 0))
        f.write(struct.pack("<I", 2))
        f.write(struct.pack("<I", channels))
        f.write(struct.pack("<I", rate))
        f.write(struct.pack("<I", 1))
        f.write(struct.pack("<Q", samples))
        f.write(struct.pack("<I", block))
        f.write(struct.pack("<I", 0))
        f.write(b"data")
        f.write(struct.pack("<Q", data_chunk))
        f.write(payload)


def main() -> None:
    if ROOT.exists():
        import shutil
        shutil.rmtree(ROOT)
    tags = lambda artist, album, title: {"artist": artist, "album": album, "title": title, "albumartist": artist}

    sine(
        ROOT / "Mirel Davanzo" / "Kiln of Blue" / "So Warm.flac",
        ["-c:a", "flac", "-sample_fmt", "s16"],
        44100,
        metadata=tags("Mirel Davanzo", "Kiln of Blue", "So Warm"),
    )
    sine(
        ROOT / "Mirel Davanzo" / "Kiln of Blue" / "Freddo Freewheeler.flac",
        ["-c:a", "flac", "-sample_fmt", "s32"],
        96000,
        metadata=tags("Mirel Davanzo", "Kiln of Blue", "Freddo Freewheeler"),
    )
    write_cover(ROOT / "Mirel Davanzo" / "Kiln of Blue" / "cover.jpg", (20, 40, 120), size=128)

    sine(
        ROOT / "A garota nao" / "Roenda" / "Tema.flac",
        ["-c:a", "flac", "-sample_fmt", "s32"],
        96000,
        metadata=tags("A garota nao", "Roenda", "Tema"),
    )
    sine(
        ROOT / "Pop Star" / "Radio" / "Hit.mp3",
        ["-c:a", "libmp3lame", "-b:a", "192k"],
        44100,
        metadata=tags("Pop Star", "Radio", "Hit"),
    )
    write_dsf(ROOT / "DSD" / "Native" / "track.dsf", rate=2822400, seconds=0.2)
    print(f"wrote fixtures under {ROOT}")


if __name__ == "__main__":
    main()
