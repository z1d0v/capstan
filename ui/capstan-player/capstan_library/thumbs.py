"""Pre-scale cover thumbnails at scan time.

Writes ~/.cache/capstan-player/art/<arthash>-{96,256,640}.png (640 is the
full-screen player cover). Prefers Pillow;
falls back to ffmpeg; if neither can scale, stores the original bytes
and points both sizes at that file so mpris:artUrl still resolves.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .art import ext_for_mime, sniff_mime
from .paths import DEFAULT_ART_CACHE, atomic_write_bytes, ensure_dir, refuse_write
from capstan_ui import config as _config

THUMB_SIZES = (96, 256, 640)  # 640: full-screen player cover


def art_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _try_pil(data: bytes, dest: Path, size: int) -> bool:
    try:
        from PIL import Image
    except ImportError:
        return False
    from io import BytesIO

    try:
        im = Image.open(BytesIO(data))
        im = im.convert("RGBA") if im.mode in {"RGBA", "P", "LA"} else im.convert("RGB")
        im.thumbnail((size, size), Image.Resampling.LANCZOS)
        dest.parent.mkdir(parents=True, exist_ok=True)
        refuse_write(dest, "art cache")
        tmp = dest.with_name(dest.name + ".tmp")
        refuse_write(tmp, "art cache")
        im.save(tmp, "PNG")
        os.replace(tmp, dest)
        return dest.is_file() and dest.stat().st_size > 0
    except Exception:
        try:
            os.unlink(dest.with_name(dest.name + ".tmp"))
        except OSError:
            pass
        return False


def _try_ffmpeg(data: bytes, dest: Path, size: int, mime: str) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    ext = ext_for_mime(mime or sniff_mime(data) or "image/jpeg")
    src = dest.with_name(dest.name + ".src" + ext)
    tmp = dest.with_name(dest.name + ".tmp.png")
    try:
        atomic_write_bytes(src, data, "art cache")
        refuse_write(tmp, "art cache")
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src),
                "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease",
                str(tmp),
            ],
            check=True,
            timeout=20,
        )
        if tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, dest)
            return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        for p in (src, tmp):
            try:
                os.unlink(p)
            except OSError:
                pass
    return False


def _store_original(data: bytes, cache: Path, digest: str, mime: str) -> str:
    ext = ext_for_mime(mime or sniff_mime(data) or "image/jpeg")
    dest = cache / f"{digest}{ext}"
    if not (dest.is_file() and dest.stat().st_size == len(data)):
        atomic_write_bytes(dest, data, "art cache")
    return str(dest)


def ensure_thumbs(
    data: bytes,
    mime: str = "",
    cache: str | None = None,
) -> dict[str, Any]:
    """Write 96 and 256 px thumbnails. Returns paths plus the art hash."""
    if not data:
        return {"art_hash": None, "thumbs": {}, "source": None, "scaled": False}
    digest = art_hash(data)
    mime = mime or sniff_mime(data) or "image/jpeg"
    root = Path(cache or _config.get("CAPSTAN_ART_CACHE") or DEFAULT_ART_CACHE)
    ensure_dir(root, "art cache")
    thumbs: dict[int, str] = {}
    scaled = True
    method = "pil"
    for size in THUMB_SIZES:
        dest = root / f"{digest}-{size}.png"
        if dest.is_file() and dest.stat().st_size > 0:
            thumbs[size] = str(dest)
            continue
        if _try_pil(data, dest, size):
            method = "pil"
            thumbs[size] = str(dest)
            continue
        if _try_ffmpeg(data, dest, size, mime):
            method = "ffmpeg"
            thumbs[size] = str(dest)
            continue
        # Graceful fallback: reuse the unscaled original for both sizes.
        scaled = False
        method = "original"
        orig = _store_original(data, root, digest, mime)
        thumbs[size] = orig
    return {
        "art_hash": digest,
        "thumbs": thumbs,
        "source": method,
        "scaled": scaled,
        "mime": mime,
    }


def thumb_path(digest: str, size: int = 256, cache: str | None = None) -> str | None:
    if not digest:
        return None
    root = Path(cache or _config.get("CAPSTAN_ART_CACHE") or DEFAULT_ART_CACHE)
    png = root / f"{digest}-{size}.png"
    if png.is_file():
        return str(png)
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        orig = root / f"{digest}{ext}"
        if orig.is_file():
            return str(orig)
    return None
