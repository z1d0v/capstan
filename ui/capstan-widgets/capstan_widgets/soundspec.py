"""Sound settings vocabulary: DCPL phase ids, vinyl types, eq bands and the
built-in presets, and the small pure helpers over them. capstan_widgets.sound
(the sound.json model) and capstan_widgets.dsp (the capstan-sys adapter) both
use it; it imports neither."""
from __future__ import annotations

from typing import Any, Mapping

# Current phase ids, used by `capstan-sys dsp phase`.
# Type a/b/c and level low/normal/high; never "standard".
DCPL_TYPES = (
    "a-low", "a-normal", "a-high",
    "b-low", "b-normal", "b-high",
    "c-low", "c-normal", "c-high",
)

# Older sound.json values (type-a..f and the short-lived *-standard ids).
DCPL_LEGACY = {
    "type-a": "a-low",
    "type-b": "a-normal",
    "type-c": "a-high",
    "type-d": "b-low",
    "type-e": "b-normal",
    "type-f": "b-high",
    "a-standard": "a-normal",
    "b-standard": "b-normal",
}

# Vinyl processor types (firmware offers these; 5, 8 and 13 are omitted).
VINYL_TYPES = tuple(t for t in range(1, 20) if t not in (5, 8, 13))

# Parametric EQ (up to 16 RBJ biquads) and Bauer/BS2B crossfeed (capstan-dsp 0.1.0-8/-9).
PEQ_PREAMP_MIN, PEQ_PREAMP_MAX = -24.0, 0.0
CROSSFEED_PRESETS = ("off", "default", "cmoy", "jmeier", "subtle")
CROSSFEED_DEFAULT = "default"
CROSSFEED_FC_MIN, CROSSFEED_FC_MAX = 300.0, 2000.0
CROSSFEED_FEED_MIN, CROSSFEED_FEED_MAX = 1.0, 15.0

# Built-in eq presets (10 ISO bands, 31 Hz to 16 kHz, dB, ±10). "custom" is
# the single user slot, stored in user_presets["custom"]["bands"].
EQ_BANDS_HZ = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_BUILTIN: dict[str, list[float]] = {
    "flat": [0.0] * 10,
    "warm": [2.0, 2.0, 1.5, 0.5, 0.0, 0.0, 0.0, -0.5, -1.5, -1.5],
    "smooth": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.5, -2.0, -2.0, -1.0],
    "vocal": [-1.0, -1.0, -0.5, 0.0, 0.5, 2.0, 2.0, 2.0, 0.5, 0.0],
    "bass": [4.0, 3.5, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
}
EQ_DB_MIN, EQ_DB_MAX = -10.0, 10.0


def migrate_dcpl(value: Any) -> str:
    """Map a stored DCPL/phase value onto off or a current type id."""
    raw = str(value or "off")
    if raw in ("", "off"):
        return "off"
    if raw in DCPL_LEGACY:
        return DCPL_LEGACY[raw]
    if raw in DCPL_TYPES:
        return raw
    return "off"


def clean_bands(raw: Any) -> list[float] | None:
    """Ten gains clamped to ±10 dB in 0.5 dB steps, or None."""
    if not isinstance(raw, (list, tuple)) or len(raw) != len(EQ_BANDS_HZ):
        return None
    out = []
    for v in raw:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        out.append(round(max(EQ_DB_MIN, min(EQ_DB_MAX, f)) * 2) / 2)
    return out


def preset_bands(state: Mapping[str, Any], name: str) -> list[float]:
    if name in EQ_BUILTIN:
        return list(EQ_BUILTIN[name])
    rec = (state.get("user_presets") or {}).get(name)
    if isinstance(rec, Mapping):
        b = clean_bands(rec.get("bands"))
        if b:
            return b
    return list(EQ_BUILTIN["flat"])


def parse_vinyl_type(value: Any, *, default: int = 0) -> int:
    """0 is off; otherwise a firmware type, or `default` if unknown."""
    if value in (None, "", "off", False, 0, "0"):
        return 0
    try:
        typ = int(value)
    except (TypeError, ValueError):
        return default
    if typ == 0:
        return 0
    return typ if typ in VINYL_TYPES else default


def vinyl_available(state: Mapping[str, Any] | None) -> bool:
    """True when vinyl is a capability and status has not marked it unavailable.

    Hide the row if 'vinyl' is missing from capabilities or vinyl.available
    is false. An explicit vinyl_available=True (tests, previews) still shows
    the row when capabilities were not listed.
    """
    if not state:
        return False
    if state.get("vinyl_available") is False:
        return False
    caps = state.get("dsp_capabilities")
    if isinstance(caps, (list, tuple)) and "vinyl" in caps:
        return True
    return state.get("vinyl_available") is True


def vinyl_on(state: Mapping[str, Any] | None) -> bool:
    return vinyl_available(state) and parse_vinyl_type((state or {}).get("vinyl")) in VINYL_TYPES


def clamp_peq_preamp(value: Any, default: float = 0.0) -> float:
    """Clamp Parametric EQ preamp gain to -24..0 dB (0.1 dB precision), matching capstan-sys."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    return round(max(PEQ_PREAMP_MIN, min(PEQ_PREAMP_MAX, n)), 1)


def parse_crossfeed(value: Any, *, default: str = "off") -> str:
    """Validate a crossfeed mode: 'off', preset name, or custom 'FC,FEED_DB'."""
    if value in (None, "", False, "off", 0, "0"):
        return "off"
    if value is True:
        return CROSSFEED_DEFAULT
    raw = str(value).strip().lower()
    if raw in CROSSFEED_PRESETS:
        return raw
    if "," in raw:
        parts = raw.split(",", 1)
        try:
            fc = float(parts[0].strip())
            feed = float(parts[1].strip())
        except ValueError:
            return default
        if CROSSFEED_FC_MIN <= fc <= CROSSFEED_FC_MAX and CROSSFEED_FEED_MIN <= feed <= CROSSFEED_FEED_MAX:
            return f"{fc:g},{feed:g}"
    return default


def peq_available(state: Mapping[str, Any] | None) -> bool:
    """True when 'peq' is advertised in dsp_capabilities (or explicit peq_available=True)."""
    if not state:
        return False
    if state.get("peq_available") is False:
        return False
    caps = state.get("dsp_capabilities")
    if isinstance(caps, (list, tuple)) and "peq" in caps:
        return True
    return state.get("peq_available") is True


def peq_on(state: Mapping[str, Any] | None) -> bool:
    if not peq_available(state) or not state:
        return False
    rec = state.get("peq")
    return isinstance(rec, Mapping) and bool(rec.get("enabled"))


def crossfeed_available(state: Mapping[str, Any] | None) -> bool:
    """True when 'crossfeed' is advertised in dsp_capabilities (or explicit crossfeed_available=True)."""
    if not state:
        return False
    if state.get("crossfeed_available") is False:
        return False
    caps = state.get("dsp_capabilities")
    if isinstance(caps, (list, tuple)) and "crossfeed" in caps:
        return True
    return state.get("crossfeed_available") is True


def crossfeed_on(state: Mapping[str, Any] | None) -> bool:
    if not crossfeed_available(state) or not state:
        return False
    return parse_crossfeed(state.get("crossfeed")) != "off"
