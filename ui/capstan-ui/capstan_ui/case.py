"""capstan_ui.case: sentence case for Capstan's own UI copy, in every theme.

Since 0.8.0, all themes default to sentence case (matching modern-theme).
Shared by the player app (capstan_player_ui.case re-exports it), the home
widgets, capstan-settings and capstan-shell.

`sentence()` puts the first letter up and keeps two explicit tables in their
canonical form (word boundary, any case in, canonical out):
- PHRASES: sound feature names, drawn with canonical capitalization
  ("DSEE Ultimate", "DC Phase Linearizer").
- TOKENS: acronyms, units and proper names ("EQ", "kHz", "TIDAL", "Wi-Fi").
Only the app's own copy goes through it: never track metadata, the format
line, device or network names, or user input. A quoted part and the name
after "added to " are left alone.
"""
from __future__ import annotations

import re

# Sound feature names (Sony's own, or ours named after Sony's): proper names.
# Only names the UI actually uses. Longest first, so "dc phase linearizer"
# wins over "phase linearizer".
PHRASES: tuple[tuple[str, str], ...] = (
    ("dc phase linearizer", "DC Phase Linearizer"),
    ("phase linearizer", "Phase Linearizer"),
    ("dynamic normalizer", "Dynamic Normalizer"),
    ("vinyl processor", "Vinyl Processor"),
    ("dsee ultimate", "DSEE Ultimate"),
    ("parametric eq", "Parametric EQ"),
)

# Acronyms, units and names that keep one form wherever they appear.
TOKENS: dict[str, str] = {
    "eq": "EQ", "peq": "PEQ", "dsp": "DSP", "dsee": "DSEE", "dsd": "DSD", "dc": "DC",
    "dac": "DAC", "usb": "USB", "bt": "BT", "wi-fi": "Wi-Fi", "bluetooth": "Bluetooth",
    "tidal": "TIDAL", "qobuz": "Qobuz", "mqa": "MQA", "flac": "FLAC", "pcm": "PCM",
    "khz": "kHz", "hz": "Hz", "db": "dB", "sony": "Sony", "replaygain": "ReplayGain",
}
# Kept for callers of the 0.6.2-5 name: the leading-word table is TOKENS now.
LEADING = TOKENS

# User data that rides inside a copy string: a quoted query, or a playlist
# name after "added to ". Kept exactly as typed or tagged.
_PROTECTED = re.compile(r"(\u201c[^\u201d]*\u201d|\"[^\"]*\"|(?<=^added to ).*$)", re.IGNORECASE)


def _words(keys) -> re.Pattern[str]:
    alts = "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alts})(?![\w-])", re.IGNORECASE)


_PHRASE_RE = _words(p for p, _ in PHRASES)
_PHRASE_MAP = {p: c for p, c in PHRASES}
_TOKEN_RE = _words(TOKENS)


def _brand_plain(text: str) -> str:
    text = _PHRASE_RE.sub(lambda m: _PHRASE_MAP[m.group(0).lower()], text)
    return _TOKEN_RE.sub(lambda m: TOKENS[m.group(0).lower()], text)


def brand(text: str) -> str:
    """Feature names, acronyms and units in canonical form; nothing else changes.
    Quoted text and the name after "added to " are left alone."""
    if not text:
        return text
    out, pos = [], 0
    for m in _PROTECTED.finditer(text):
        out.append(_brand_plain(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_brand_plain(text[pos:]))
    return "".join(out)


def sentence(text: str) -> str:
    """First letter up, names and acronyms in canonical form, the rest as written."""
    if not text:
        return text
    head = text.split(" ", 1)[0]
    fixed = brand(text)
    if head.lower() in TOKENS or fixed[:1] in ("\u201c", '"'):
        return fixed   # "kHz", "DSEE Ultimate": never "KHz"
    return fixed[:1].upper() + fixed[1:]
