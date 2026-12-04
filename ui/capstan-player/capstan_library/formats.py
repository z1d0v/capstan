"""Which files the device's slim MPD build can decode.

The AM2 runs a slim MPD (no ffmpeg): FLAC, DSF/DFF, WAV/AIFF/W64/CAF, MP3,
Ogg Vorbis, Opus and raw ADTS .aac. It cannot play ALAC or AAC inside
.m4a/.mp4, WavPack, APE, WMA, or streams. The UI shows other files dimmed
as "unsupported" and never sends them to MPD.
"""
from __future__ import annotations

import os
from urllib.parse import unquote, urlparse

PLAYABLE_EXTS = frozenset({
    ".flac", ".dsf", ".dff", ".wav", ".aif", ".aiff", ".aifc", ".w64", ".caf",
    ".mp3", ".ogg", ".oga", ".opus", ".aac",
})
UNSUPPORTED_EXTS = frozenset({".m4a", ".mp4", ".m4b", ".alac", ".wv", ".ape", ".wma", ".asf"})
UNSUPPORTED_CODECS = frozenset({"alac", "wavpack", "ape", "monkey's audio", "wma", "wmav2", "wmapro"})
UNSUPPORTED_NOTE = "unsupported"


def _ext(path: str) -> str:
    p = path or ""
    if p.startswith("file://"):
        p = unquote(urlparse(p).path)
    return os.path.splitext(p)[1].lower()


def is_stream(path: str) -> bool:
    p = (path or "").strip().lower()
    return "://" in p and not p.startswith("file://")


def is_playable(path: str, codec: str | None = None) -> bool:
    """True if the slim MPD can decode this file. Unknown extensions are not playable."""
    if not path or is_stream(path):
        return False
    c = (codec or "").strip().lower()
    if c in UNSUPPORTED_CODECS:
        return False
    ext = _ext(path)
    if ext in UNSUPPORTED_EXTS:
        return False
    return ext in PLAYABLE_EXTS
