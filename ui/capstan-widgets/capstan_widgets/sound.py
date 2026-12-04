"""Sound adjustments state: ~/.config/capstan-player/sound.json.

Same JSON contract as the sound tile (mode, eq, dcpl, replaygain,
normalizer). Older files may still use type-a..type-f DCPL ids, a
string normalizer on/off flag, or a leveling field; those are migrated
on load. Dynamic normalizer is stored as {enabled, mode}. The Linux tile never
shows a "direct" label; remaster is a toggle, and the footer reports
bit-perfect / enhanced / remaster DSD. Remaster is unavailable (dim, not
toggleable) unless the backend sets remaster_available or
capabilities.dsd_remaster to true. ReplayGain is stored but not applied
until the backend marks it available.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping

from .soundspec import (  # noqa: F401 (re-exported: sound.EQ_BUILTIN etc.)
    CROSSFEED_DEFAULT,
    CROSSFEED_PRESETS,
    DCPL_LEGACY,
    DCPL_TYPES,
    EQ_BANDS_HZ,
    EQ_BUILTIN,
    EQ_DB_MAX,
    EQ_DB_MIN,
    PEQ_PREAMP_MAX,
    PEQ_PREAMP_MIN,
    VINYL_TYPES,
    clamp_peq_preamp,
    clean_bands,
    crossfeed_available,
    crossfeed_on,
    migrate_dcpl,
    parse_crossfeed,
    parse_vinyl_type,
    peq_available,
    peq_on,
    preset_bands,
    vinyl_available,
    vinyl_on,
)
from capstan_ui import config as _config
from capstan_ui.mainloop import once

if TYPE_CHECKING:
    from gi.repository import Gio


def _gio():
    from gi.repository import Gio, GLib
    return Gio, GLib


DEFAULT_PATH = Path.home() / ".config" / "capstan-player" / "sound.json"

DCPL_TYPE_IDS = ("a", "b", "c")
DCPL_LEVELS = ("low", "normal", "high")
PHASE_NOTE = "inspired by sony's dc phase linearizer"
REPLAYGAIN_MODES = ("off", "track", "album", "auto")
REPLAYGAIN_ON = "auto"
REPLAYGAIN_HINT = "track or album gain from tags"
REPLAYGAIN_PREAMP_NOTE = "preamp changes apply on the next stop"
REPLAYGAIN_FIRST_NOTE = "volume leveling applies first"
NORMALIZER_UI_MODES = ("normal", "gentle")
NORMALIZER_NOTE = "inspired by sony's dynamic normalizer"
# Optional DSP features advertised in `dsp status`. ReplayGain is always on.
DEFAULT_CAPABILITIES = (
    "phase",
    "normalizer",
    "normalizer.gentle",
    "eq",
    "eq.am2",
    "limiter",
    "dsee",
)
ROW_CAPABILITY = {
    "eq": "eq",
    "dcpl": "phase",
    "normalizer": "normalizer",
    "dsee": "dsee",
}
VINYL_DEFAULT = 1
VINYL_LABEL = "vinyl processor"
VINYL_TYPE_LABEL = "type"
PEQ_LABEL = "parametric eq"
CROSSFEED_LABEL = "crossfeed"
MODES = ("direct", "remaster")

EQ_CUSTOM = "custom"
EQ_PRESETS = ("flat", "warm", "smooth", "vocal", "bass", EQ_CUSTOM)
# Retired built-ins, used only to keep sound when a saved name is unknown
# and no eq_bands were stored (e.g. the old "bright" preset).
_RETIRED_EQ: dict[str, list[float]] = {
    "bright": [-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.5, 2.5, 3.5, 4.0],
}

DEFAULT_STATE: dict[str, Any] = {
    "mode": "direct",
    "eq": "off",
    "dcpl": "off",
    "replaygain": "off",
    "replaygain_preamp": 0.0,
    "replaygain_fallback": 0.0,
    "replaygain_limit": True,
    "replaygain_last": "auto",
    "replaygain_available": True,
    "normalizer": {"enabled": False, "mode": "normal"},
    "dsee": {"enabled": False},
    "leveling": "off",
    "user_presets": {},
    "dcpl_last": "b-normal",
    "eq_last": None,
    "eq_bands": None,
    "remaster_available": False,
    "dsp_capabilities": list(DEFAULT_CAPABILITIES),
    "dsp_unavailable": False,
}


def sound_path(override: str | Path | None = None) -> Path:
    raw = override if override is not None else _config.get("CAPSTAN_SOUND")
    if raw:
        return Path(raw).expanduser()
    return DEFAULT_PATH


def _is_on(value: Any) -> bool:
    return value not in (None, "", "off", False)


def remaster_available(state: Mapping[str, Any] | None) -> bool:
    """True when dsp status advertises remaster / dsd_remaster, or an explicit flag.

    There is no remaster backend yet; the row stays visible but disabled
    until the capability appears in `capstan-sys dsp status`.
    """
    if not state:
        return False
    caps = dsp_capabilities(state)
    if "dsd_remaster" in caps or "remaster" in caps:
        return True
    if "remaster_available" in state:
        return bool(state["remaster_available"])
    legacy = state.get("capabilities")
    if isinstance(legacy, Mapping):
        if legacy.get("dsd_remaster") or legacy.get("remaster"):
            return True
    return False


def remaster_on(state: Mapping[str, Any] | None) -> bool:
    return bool(state) and state.get("mode") == "remaster" and remaster_available(state)


def dcpl_parts(value: Any) -> tuple[str, str] | None:
    """Split a phase preset into (type, level), or None when off."""
    preset = migrate_dcpl(value)
    if preset == "off" or "-" not in preset:
        return None
    typ, level = preset.split("-", 1)
    if typ not in DCPL_TYPE_IDS or level not in DCPL_LEVELS:
        return None
    return typ, level


def dcpl_label(value: Any) -> str:
    parts = dcpl_parts(value)
    if not parts:
        return "off"
    typ, level = parts
    return f"{typ} {level}"


def phase_preset(typ: str, level: str) -> str:
    if typ in DCPL_TYPE_IDS and level in DCPL_LEVELS:
        return f"{typ}-{level}"
    return "b-normal"


def dsp_capabilities(state: Mapping[str, Any] | None) -> list[str]:
    if state and state.get("dsp_unavailable"):
        return []
    caps = (state or {}).get("dsp_capabilities")
    if caps is None:
        return list(DEFAULT_CAPABILITIES)
    return [str(c) for c in caps]


def has_capability(state: Mapping[str, Any] | None, name: str) -> bool:
    return name in dsp_capabilities(state)


def row_visible(rid: str, state: Mapping[str, Any] | None) -> bool:
    """ReplayGain is always present (MPD). Other DSP rows follow capabilities."""
    if rid in ("remaster", "replaygain"):
        return True
    cap = ROW_CAPABILITY.get(rid)
    if not cap:
        return True
    return has_capability(state, cap)


def replaygain_available(state: Mapping[str, Any] | None = None) -> bool:
    # Always present: ReplayGain is applied in MPD.
    if state and "replaygain_available" in state:
        return bool(state["replaygain_available"])
    return True


def replaygain_mode(state: Mapping[str, Any] | None) -> str:
    if not state:
        return "off"
    mode = str(state.get("replaygain") or "off")
    return mode if mode in REPLAYGAIN_MODES else "off"


def replaygain_on(state: Mapping[str, Any] | None) -> bool:
    return replaygain_available(state) and replaygain_mode(state) != "off"


def normalizer_record(state: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (state or {}).get("normalizer")
    if isinstance(raw, Mapping):
        # On is always the standard mode; stored "gentle" migrates to on.
        return {"enabled": bool(raw.get("enabled")), "mode": "normal"}
    return {"enabled": False, "mode": "normal"}


def normalizer_on(state: Mapping[str, Any] | None, *, dsd: Any = False) -> bool:
    """Dynamic normalizer is forced off (unavailable) on DSD tracks."""
    if dsd:
        return False
    if not has_capability(state, "normalizer"):
        return False
    return bool(normalizer_record(state)["enabled"])


def normalizer_available(state: Mapping[str, Any] | None = None, *, dsd: Any = False) -> bool:
    return (not bool(dsd)) and has_capability(state, "normalizer")


def normalizer_label(state: Mapping[str, Any] | None, *, dsd: Any = False) -> str:
    rec = normalizer_record(state)
    if dsd or not rec["enabled"]:
        return "off"
    return rec["mode"]


def track_hires(np: Any = None, *, sample_rate: Any = 0, bit_depth: Any = 0, dsd: Any = False) -> bool:
    """True when the track is hi-res PCM: not DSD and above 48 kHz.

    Matches Sony's DSEE Ultimate gate: 44.1/48 kHz sources are processed
    at any bit depth (24-bit included), so only the sample rate counts.
    """
    if np is not None:
        dsd = getattr(np, "dsd", "") or dsd
        sample_rate = getattr(np, "sample_rate", 0) or sample_rate
        bit_depth = getattr(np, "bit_depth", 0) or bit_depth
    if dsd:
        return False
    try:
        sr = int(sample_rate or 0)
    except (TypeError, ValueError):
        return False
    return sr > 48000


def dsee_skip(np: Any = None, *, sample_rate: Any = 0, bit_depth: Any = 0, dsd: Any = False) -> str:
    """Why DSEE Ultimate would leave this PCM track alone ("" when it applies).

    Sony's gate: 44.1/48 kHz at any bit depth is processed; hi-res (above
    48 kHz) is untouched; low-rate sources (32 kHz or below) are skipped.
    DSD is handled separately by the callers.
    """
    if np is not None:
        dsd = getattr(np, "dsd", "") or dsd
        sample_rate = getattr(np, "sample_rate", 0) or sample_rate
    if dsd:
        return ""
    try:
        sr = int(sample_rate or 0)
    except (TypeError, ValueError):
        return ""
    if sr > 48000:
        return "hi-res"
    if 0 < sr <= 32000:
        return "low sample rate"
    return ""


def dsee_record(state: Mapping[str, Any] | None) -> dict[str, Any]:
    rec = (state or {}).get("dsee") if isinstance((state or {}).get("dsee"), Mapping) else None
    return {"enabled": bool(rec.get("enabled"))} if rec else {"enabled": False}


def dsee_enabled(state: Mapping[str, Any] | None) -> bool:
    return bool(dsee_record(state)["enabled"]) and has_capability(state, "dsee")


def dsee_active(state: Mapping[str, Any] | None, *, dsd: Any = False, hires: bool = False) -> bool:
    """Runtime: on only when enabled and the track is 44.1/48 kHz PCM (any bit depth).

    ``hires`` is truthy when DSEE skips the track: True or "hi-res" for
    hi-res, "low sample rate" for 32 kHz-or-below sources.
    """
    return dsee_enabled(state) and (not dsd) and (not hires)


def dsee_note(state: Mapping[str, Any] | None, *, dsd: Any = False, hires: bool = False) -> str:
    if not dsee_enabled(state) or dsee_active(state, dsd=dsd, hires=hires):
        return ""
    if dsd:
        return "not applied to this track (DSD)"
    reason = hires if isinstance(hires, str) and hires else "hi-res"
    return f"not applied to this track ({reason})"


def dsp_on(state: Mapping[str, Any] | None, *, dsd: Any = False, hires: bool = False) -> bool:
    if not state:
        return False
    state = _normalize(state)
    if dsd:
        return False
    return (
        _is_on(state.get("eq"))
        or migrate_dcpl(state.get("dcpl")) != "off"
        or replaygain_on(state)
        or normalizer_on(state)
        or dsee_active(state, dsd=dsd, hires=hires)
        or vinyl_on(state)
        or peq_on(state)
        or crossfeed_on(state)
    )


def bit_perfect(state: Mapping[str, Any] | None, *, dsd: Any = False) -> bool:
    """True when the audible path is bit-perfect.

    Phase or dynamic normalizer on makes the path not bit-perfect, but a
    DSD track forces both off, so DSD still counts as bit-perfect
    (unless remaster is on).
    """
    if remaster_on(state):
        return False
    if dsd:
        return True
    return not dsp_on(state)


def status_value(state: Mapping[str, Any] | None, *, dsd: Any = False, hires: bool = False) -> str:
    """Footer value: remaster takes priority over DSP on.

    Pass dsd=True (or a non-empty DSD label) when the current track is DSD
    so the bit-perfect badge stays up even if phase is on in settings.
    DSEE enabled on a hi-res track also stays bit-perfect, because it is
    not applied.
    """
    if state is not None:
        state = _normalize(state)
    if remaster_on(state):
        return "remaster DSD"
    if dsd:
        return "bit-perfect"
    if dsp_on(state, hires=hires):
        return "DSP on"
    return "bit-perfect"


def status_is_accent(state: Mapping[str, Any] | None, *, dsd: Any = False, hires: bool = False) -> bool:
    """Gold + slightly bolder for DSP on / remaster DSD; cream for bit-perfect."""
    return status_value(state, dsd=dsd, hires=hires) != "bit-perfect"


def eq_ids(state: Mapping[str, Any]) -> list[str]:
    """off, saved user presets, then the built-ins not already listed."""
    presets = state.get("user_presets") or {}
    ids = ["off"]
    if isinstance(presets, Mapping):
        ids.extend(str(k) for k in presets.keys())
    ids.extend(p for p in EQ_PRESETS if p not in ids)
    return ids


def custom_bands(state: Mapping[str, Any]) -> list[float] | None:
    rec = (state.get("user_presets") or {}).get(EQ_CUSTOM)
    return clean_bands(rec.get("bands")) if isinstance(rec, Mapping) else None


def apply_audio_route(
    state: Mapping[str, Any],
    runner=None,
    *,
    playing: bool = False,
    background: bool = False,
    on_done: Callable | None = None,
    vinyl_cmd: object | None = None,
) -> bool:
    """Push eq / phase / replaygain / normalizer / dsee through capstan-sys.

    The adapter is a no-op when capstan-sys is missing. Never write ALSA
    controls or /proc from here. Pass background=True to run off the UI
    thread (save() from the widgets and the player UI does this). Tests
    keep the default (synchronous) and inject a runner.
    """
    from capstan_widgets.dsp import apply_sound_dsp

    def run():
        result = apply_sound_dsp(state, runner=runner, playing=playing, vinyl_cmd=vinyl_cmd)
        if on_done is not None:
            on_done(result)
        return result

    if background:
        threading.Thread(target=run, daemon=True, name="capstan-dsp-apply").start()
        return True
    return run()


def eq_display_name(state: Mapping[str, Any]) -> str | None:
    """Lowercase preset name when eq is on, else None."""
    eq = state.get("eq") or "off"
    if not _is_on(eq):
        return None
    presets = state.get("user_presets") or {}
    name = None
    if isinstance(presets, Mapping) and eq in presets:
        rec = presets[eq]
        if isinstance(rec, Mapping):
            name = rec.get("name") or eq
        elif rec:
            name = str(rec)
        else:
            name = str(eq)
    else:
        name = str(eq)
    text = str(name).strip().lower()
    return text or str(eq).lower()


def _normalize_replaygain(raw: Mapping[str, Any], state: dict[str, Any]) -> None:
    """Fill the ReplayGain on/off flag and the fixed internal values.

    The user-facing control is a plain on/off. On is MPD mode auto (album
    gain when playing an album in order, else track). Any previously
    stored mode other than off (track, album, auto, or a leftover
    normalizer=on placeholder) migrates to on. Preamp, fallback and
    clipping prevention stay at the fixed internal values: 0 dB, 0 dB,
    and on. A lone leveling field stays off so it does not clear
    bit-perfect.
    """
    mode = raw.get("replaygain")
    if mode in ("track", "album", "auto", "on", True, 1, "1"):
        mode = REPLAYGAIN_ON
    elif mode not in REPLAYGAIN_MODES:
        if raw.get("normalizer") == "on":
            mode = REPLAYGAIN_ON
        else:
            mode = "off"
    else:
        mode = "off"
    state["replaygain"] = mode
    state["replaygain_last"] = REPLAYGAIN_ON
    state["replaygain_preamp"] = 0.0
    state["replaygain_fallback"] = 0.0
    state["replaygain_limit"] = True
    state["replaygain_available"] = bool(raw.get("replaygain_available", True))
    leveling = raw.get("leveling", "off")
    state["leveling"] = leveling if leveling in ("off", "album", "track", "auto") else "off"


def _normalize_normalizer(raw: Mapping[str, Any], state: dict[str, Any]) -> None:
    """Fill `normalizer: {enabled, mode}`.

    The user-facing control is a plain on/off. On is the standard
    adapter mode ("on"); a stored "gentle" (or leftover strength)
    migrates to on. A leftover string "on"/"off" belonged to the old
    placeholder row and is ignored here.
    """
    rec = raw.get("normalizer")
    if isinstance(rec, Mapping):
        state["normalizer"] = {"enabled": bool(rec.get("enabled")), "mode": "normal"}
        return
    state["normalizer"] = {"enabled": False, "mode": "normal"}


def _normalize_dsee(raw: Mapping[str, Any], state: dict[str, Any]) -> None:
    """Persist only `dsee: {enabled}`. `active` is runtime, never stored."""
    rec = raw.get("dsee")
    if isinstance(rec, Mapping):
        state["dsee"] = {"enabled": bool(rec.get("enabled"))}
        return
    if rec in (True, "on", 1, "1"):
        state["dsee"] = {"enabled": True}
        return
    state["dsee"] = {"enabled": False}


def _adopt_unknown_eq(state: dict[str, Any], *, name: Any = None) -> None:
    """Retired or unknown preset names load as custom, keeping saved bands."""
    bands = clean_bands(state.get("eq_bands"))
    if bands is None:
        retired = _RETIRED_EQ.get(str(name or ""))
        bands = list(retired) if retired is not None else [0.0] * len(EQ_BANDS_HZ)
        state["eq_bands"] = list(bands)
    presets = dict(state.get("user_presets") or {})
    presets[EQ_CUSTOM] = {"name": "custom", "bands": list(bands)}
    state["user_presets"] = presets


def _normalize(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    state = dict(DEFAULT_STATE)
    state["user_presets"] = {}
    state["normalizer"] = dict(DEFAULT_STATE["normalizer"])
    state["dsee"] = dict(DEFAULT_STATE["dsee"])
    state["dsp_capabilities"] = list(DEFAULT_CAPABILITIES)
    state["dsp_unavailable"] = False
    if not raw:
        return state
    mode = raw.get("mode", "direct")
    state["mode"] = mode if mode in MODES else "direct"
    eq = raw.get("eq", "off")
    state["eq"] = "off" if eq in (None, "", "off") else str(eq)
    state["dcpl"] = migrate_dcpl(raw.get("dcpl", "off"))
    _normalize_replaygain(raw, state)
    _normalize_normalizer(raw, state)
    _normalize_dsee(raw, state)
    presets = raw.get("user_presets") or {}
    if isinstance(presets, Mapping):
        state["user_presets"] = dict(presets)
    last = migrate_dcpl(raw.get("dcpl_last", "b-normal"))
    if last == "off":
        last = "b-normal"
    state["dcpl_last"] = last
    state["eq_bands"] = clean_bands(raw.get("eq_bands"))
    ids = eq_ids(state)
    eq_last = raw.get("eq_last")
    unknown_eq = state["eq"] not in (None, "", "off") and state["eq"] not in ids
    unknown_last = eq_last not in (None, "", "off") and eq_last not in ids
    if unknown_eq or unknown_last:
        _adopt_unknown_eq(state, name=state["eq"] if unknown_eq else eq_last)
        if unknown_eq:
            state["eq"] = EQ_CUSTOM
        state["eq_last"] = EQ_CUSTOM
    else:
        state["eq_last"] = eq_last if eq_last in ids and eq_last != "off" else None
    if state["eq"] not in eq_ids(state):
        state["eq"] = "off"
    caps = raw.get("capabilities")
    if isinstance(caps, Mapping):
        state["capabilities"] = dict(caps)
    if "dsp_capabilities" in raw:
        listed = raw.get("dsp_capabilities")
        if isinstance(listed, (list, tuple)):
            state["dsp_capabilities"] = [str(c) for c in listed]
    state["dsp_unavailable"] = bool(raw.get("dsp_unavailable"))
    if state["dsp_unavailable"]:
        state["dsp_capabilities"] = []
    dsp_caps = state.get("dsp_capabilities") or []
    if "dsd_remaster" in dsp_caps or "remaster" in dsp_caps:
        state["remaster_available"] = True
    elif "remaster_available" in raw:
        state["remaster_available"] = bool(raw["remaster_available"])
    elif isinstance(caps, Mapping) and (caps.get("dsd_remaster") or caps.get("remaster")):
        state["remaster_available"] = True
    else:
        state["remaster_available"] = False
    _normalize_vinyl(raw, state)
    _normalize_peq(raw, state)
    _normalize_crossfeed(raw, state)
    return state


def load(path: str | Path | None = None) -> dict[str, Any]:
    target = sound_path(path)
    if not target.is_file():
        return _normalize(None)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return _normalize(None)
    if not isinstance(raw, dict):
        return _normalize(None)
    return _normalize(raw)


def save(
    state: Mapping[str, Any],
    path: str | Path | None = None,
    *,
    apply: bool = True,
    background: bool = False,
    on_done: Callable | None = None,
    runner=None,
    playing: bool = False,
    vinyl_cmd: object | None = None,
) -> Path:
    target = sound_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = _normalize(state)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    if apply:
        apply_audio_route(
            payload,
            runner=runner,
            playing=playing,
            background=background,
            on_done=on_done,
            vinyl_cmd=vinyl_cmd,
        )
    return target


def set_dcpl(state: Mapping[str, Any], preset: str) -> dict[str, Any]:
    """Set the phase type, or off. Remembers the last non-off type."""
    next_state = _normalize(state)
    if preset in (None, "", "off"):
        if next_state["dcpl"] != "off":
            next_state["dcpl_last"] = next_state["dcpl"]
        next_state["dcpl"] = "off"
        return next_state
    chosen = migrate_dcpl(preset)
    if chosen == "off":
        return next_state
    next_state["dcpl"] = chosen
    next_state["dcpl_last"] = chosen
    return next_state


def set_replaygain(
    state: Mapping[str, Any],
    *,
    mode: str | None = None,
    preamp: Any = None,
    fallback: Any = None,
    limit: bool | None = None,
    playing: bool = False,
) -> dict[str, Any]:
    """Update ReplayGain. The user-facing control is on or off.

    Any non-off mode maps to auto. Preamp, fallback and clipping
    prevention stay at the fixed internal values; the leftover
    arguments are accepted and ignored so older callers still run.
    """
    next_state = _normalize(state)
    if mode is not None:
        if mode == "off":
            next_state["replaygain"] = "off"
        elif mode in REPLAYGAIN_MODES or mode in ("on", True, 1, "1"):
            next_state["replaygain"] = REPLAYGAIN_ON
        else:
            return next_state
        next_state["replaygain_last"] = REPLAYGAIN_ON
    next_state["replaygain_preamp"] = 0.0
    next_state["replaygain_fallback"] = 0.0
    next_state["replaygain_limit"] = True
    return next_state


def set_normalizer(state: Mapping[str, Any], mode: str) -> dict[str, Any]:
    """Set the dynamic normalizer. Any non-off verb maps to standard on."""
    next_state = _normalize(state)
    if mode in ("on", "gentle", "normal"):
        next_state["normalizer"] = {"enabled": True, "mode": "normal"}
    elif mode == "off":
        next_state["normalizer"] = {"enabled": False, "mode": "normal"}
    return next_state


def set_dsee(state: Mapping[str, Any], enabled: bool) -> dict[str, Any]:
    next_state = _normalize(state)
    next_state["dsee"] = {"enabled": bool(enabled)}
    return next_state


def vinyl_type(state: Mapping[str, Any] | None) -> int:
    typ = parse_vinyl_type((state or {}).get("vinyl"))
    return typ if typ in VINYL_TYPES else 0


def vinyl_preferred(state: Mapping[str, Any] | None) -> int:
    typ = parse_vinyl_type((state or {}).get("vinyl_last"), default=VINYL_DEFAULT)
    if typ in VINYL_TYPES:
        return typ
    current = vinyl_type(state)
    return current if current in VINYL_TYPES else VINYL_DEFAULT


def vinyl_type_label(typ: int) -> str:
    return f"type {typ}"


def set_vinyl(state: Mapping[str, Any], value: Any) -> dict[str, Any]:
    """Set vinyl off, on (preferred type), or to a type. Remembers the last type."""
    next_state = _normalize(state)
    if value is True or value == "on":
        typ = vinyl_preferred(next_state)
    else:
        typ = parse_vinyl_type(value)
    if typ in VINYL_TYPES:
        next_state["vinyl"] = typ
        next_state["vinyl_last"] = typ
    else:
        next_state["vinyl"] = 0
        if "vinyl_last" not in next_state:
            next_state["vinyl_last"] = VINYL_DEFAULT
    return next_state


def apply_eq_status(state: dict[str, Any], status: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge eq {enabled, preset, bands} from dsp status into sound.json state.

    capstan-sys keeps the stored curve when EQ is disabled, so a disabled
    status still carries preset and bands. The EQ page must show those,
    with the switch off. The missing-binary default ({enabled: False,
    preset: "flat"} and no bands) is ignored so it cannot wipe sound.json.
    Retired names such as "bright" load as custom with their bands.
    """
    if not status or status.get("unavailable"):
        return state
    raw = status.get("eq")
    if not isinstance(raw, Mapping):
        return state
    bands = clean_bands(raw.get("bands")) if "bands" in raw else None
    preset = str(raw.get("preset") or "").strip()
    enabled = bool(raw.get("enabled"))
    # Skip the no-op default so a missing capstan-sys cannot reset the page.
    if bands is None and not enabled and preset in ("", "flat"):
        return state
    if not preset:
        preset = EQ_CUSTOM if bands is not None else "flat"
    if preset not in EQ_PRESETS:
        adopted = {
            "eq_bands": list(bands) if bands is not None else state.get("eq_bands"),
            "user_presets": dict(state.get("user_presets") or {}),
        }
        _adopt_unknown_eq(adopted, name=preset)
        state["eq_bands"] = adopted["eq_bands"]
        state["user_presets"] = adopted["user_presets"]
        preset = EQ_CUSTOM
    elif bands is not None:
        state["eq_bands"] = list(bands)
        if preset == EQ_CUSTOM:
            presets = dict(state.get("user_presets") or {})
            presets[EQ_CUSTOM] = {"name": "custom", "bands": list(bands)}
            state["user_presets"] = presets
    elif state.get("eq_bands") is None:
        state["eq_bands"] = preset_bands(state, preset)
    if not enabled:
        # EQ off means flat. A custom curve reported
        # by the backend was saved to user_presets above; the active choice
        # goes back to flat so a status sync cannot bring an old preset back.
        state["eq_bands"] = list(EQ_BUILTIN["flat"])
        preset = "flat"
    state["eq_last"] = preset
    state["eq"] = preset if enabled else "off"
    return state


def apply_vinyl_status(state: dict[str, Any], status: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge `vinyl` {type, preferred_type, available} from dsp status.

    Hide when 'vinyl' is missing from capabilities or vinyl.available is false.
    """
    if not status:
        return state
    caps = status.get("capabilities")
    in_caps = None
    if isinstance(caps, (list, tuple)):
        in_caps = "vinyl" in [str(c) for c in caps]
        if not in_caps:
            state["vinyl_available"] = False
    raw = status.get("vinyl")
    if not isinstance(raw, Mapping):
        if in_caps is False:
            state["vinyl_available"] = False
        return state
    typ = parse_vinyl_type(raw.get("type"))
    pref = parse_vinyl_type(raw.get("preferred_type"), default=VINYL_DEFAULT)
    if typ in VINYL_TYPES:
        state["vinyl"] = typ
    else:
        state["vinyl"] = 0
    state["vinyl_last"] = pref if pref in VINYL_TYPES else (typ if typ in VINYL_TYPES else VINYL_DEFAULT)
    if in_caps is False or raw.get("available") is False:
        state["vinyl_available"] = False
    else:
        state["vinyl_available"] = True
    return state


def _normalize_vinyl(raw: Mapping[str, Any], state: dict[str, Any]) -> None:
    if "vinyl_available" in raw:
        state["vinyl_available"] = bool(raw.get("vinyl_available"))
    if "vinyl" in raw:
        state["vinyl"] = parse_vinyl_type(raw.get("vinyl"))
    if "vinyl_last" in raw:
        last = parse_vinyl_type(raw.get("vinyl_last"), default=VINYL_DEFAULT)
        state["vinyl_last"] = last if last in VINYL_TYPES else VINYL_DEFAULT
    elif "vinyl" in raw and state.get("vinyl") in VINYL_TYPES:
        state["vinyl_last"] = state["vinyl"]


def peq_record(state: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (state or {}).get("peq")
    if isinstance(raw, Mapping):
        bands = raw.get("bands")
        return {
            "enabled": bool(raw.get("enabled")),
            "preamp_db": clamp_peq_preamp(raw.get("preamp_db", 0.0)),
            "bands": list(bands) if isinstance(bands, list) else [],
            "name": str(raw.get("name") or ""),
        }
    return {"enabled": False, "preamp_db": 0.0, "bands": [], "name": ""}


def peq_label(state: Mapping[str, Any] | None) -> str:
    """Short status value for the PEQ hub pad (profile name or band count)."""
    rec = peq_record(state)
    if not rec["enabled"]:
        return ""
    name = str(rec.get("name") or "").strip().lower()
    if name:
        return name
    n = len(rec.get("bands") or ())
    return f"{n} bands" if n else "on"


def crossfeed_mode(state: Mapping[str, Any] | None) -> str:
    return parse_crossfeed((state or {}).get("crossfeed"))


def crossfeed_preferred(state: Mapping[str, Any] | None) -> str:
    last = parse_crossfeed((state or {}).get("crossfeed_last"), default=CROSSFEED_DEFAULT)
    if last != "off":
        return last
    cur = crossfeed_mode(state)
    return cur if cur != "off" else CROSSFEED_DEFAULT


def crossfeed_label(value: Any) -> str:
    mode = parse_crossfeed(value)
    return "" if mode == "off" else mode


def _normalize_peq(raw: Mapping[str, Any], state: dict[str, Any]) -> None:
    if "peq_available" in raw:
        state["peq_available"] = bool(raw.get("peq_available"))
    if "peq" in raw:
        state["peq"] = peq_record(raw)


def _normalize_crossfeed(raw: Mapping[str, Any], state: dict[str, Any]) -> None:
    if "crossfeed_available" in raw:
        state["crossfeed_available"] = bool(raw.get("crossfeed_available"))
    if "crossfeed" in raw:
        state["crossfeed"] = parse_crossfeed(raw.get("crossfeed"))
    if "crossfeed_last" in raw:
        last = parse_crossfeed(raw.get("crossfeed_last"), default=CROSSFEED_DEFAULT)
        state["crossfeed_last"] = last if last != "off" else CROSSFEED_DEFAULT
    elif "crossfeed" in raw and state.get("crossfeed") not in (None, "", "off"):
        state["crossfeed_last"] = state["crossfeed"]


def set_peq(state: Mapping[str, Any], enabled: bool) -> dict[str, Any]:
    next_state = _normalize(state)
    rec = peq_record(next_state)
    rec["enabled"] = bool(enabled)
    next_state["peq"] = rec
    return next_state


def set_peq_preamp(state: Mapping[str, Any], db: Any) -> dict[str, Any]:
    next_state = _normalize(state)
    rec = peq_record(next_state)
    rec["preamp_db"] = clamp_peq_preamp(db)
    next_state["peq"] = rec
    return next_state


def set_crossfeed(state: Mapping[str, Any], value: Any) -> dict[str, Any]:
    next_state = _normalize(state)
    if value is True or value == "on":
        mode = crossfeed_preferred(next_state)
    else:
        mode = parse_crossfeed(value)
    next_state["crossfeed"] = mode
    if mode != "off":
        next_state["crossfeed_last"] = mode
    elif "crossfeed_last" not in next_state:
        next_state["crossfeed_last"] = CROSSFEED_DEFAULT
    return next_state


def apply_peq_status(state: dict[str, Any], status: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge `peq` {enabled, preamp_db, bands, name} from dsp status."""
    if not status:
        return state
    caps = status.get("capabilities")
    if isinstance(caps, (list, tuple)):
        state["peq_available"] = "peq" in [str(c) for c in caps]
    raw = status.get("peq")
    if isinstance(raw, Mapping):
        state["peq"] = peq_record({"peq": raw})
    return state


def apply_crossfeed_status(state: dict[str, Any], status: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge `crossfeed` {mode} from dsp status."""
    if not status:
        return state
    caps = status.get("capabilities")
    if isinstance(caps, (list, tuple)):
        state["crossfeed_available"] = "crossfeed" in [str(c) for c in caps]
    raw = status.get("crossfeed")
    if isinstance(raw, Mapping):
        mode = parse_crossfeed(raw.get("mode") or raw.get("preset") or "off")
        state["crossfeed"] = mode
        if mode != "off":
            state["crossfeed_last"] = mode
    elif isinstance(raw, str):
        mode = parse_crossfeed(raw)
        state["crossfeed"] = mode
        if mode != "off":
            state["crossfeed_last"] = mode
    return state


def toggle_field(state: Mapping[str, Any], field: str) -> dict[str, Any]:
    """Toggle remaster, dcpl, replaygain, dsee, or eq. Unavailable rows are a no-op."""
    next_state = _normalize(state)
    if field == "remaster":
        if not remaster_available(next_state):
            return next_state
        next_state["mode"] = "direct" if next_state["mode"] == "remaster" else "remaster"
        return next_state
    if field == "dcpl":
        if next_state["dcpl"] == "off":
            last = next_state.get("dcpl_last") or "b-normal"
            next_state["dcpl"] = last if last in DCPL_TYPES else "b-normal"
        else:
            next_state["dcpl_last"] = next_state["dcpl"]
            next_state["dcpl"] = "off"
        return next_state
    if field == "replaygain":
        if not replaygain_available(next_state):
            return next_state
        if next_state["replaygain"] == "off":
            next_state["replaygain"] = REPLAYGAIN_ON
        else:
            next_state["replaygain"] = "off"
        next_state["replaygain_last"] = REPLAYGAIN_ON
        next_state["replaygain_preamp"] = 0.0
        next_state["replaygain_fallback"] = 0.0
        next_state["replaygain_limit"] = True
        return next_state
    if field == "normalizer":
        if not normalizer_available(next_state):
            return next_state
        rec = dict(normalizer_record(next_state))
        rec["enabled"] = not rec["enabled"]
        rec["mode"] = "normal"
        next_state["normalizer"] = rec
        return next_state
    if field == "dsee":
        if not has_capability(next_state, "dsee"):
            return next_state
        rec = dict(dsee_record(next_state))
        rec["enabled"] = not rec["enabled"]
        next_state["dsee"] = rec
        return next_state
    if field == "vinyl":
        if not vinyl_available(next_state):
            return next_state
        if vinyl_on(next_state):
            next_state["vinyl_last"] = vinyl_preferred(next_state)
            next_state["vinyl"] = 0
        else:
            typ = vinyl_preferred(next_state)
            next_state["vinyl"] = typ
            next_state["vinyl_last"] = typ
        return next_state
    if field == "peq":
        if not peq_available(next_state):
            return next_state
        rec = peq_record(next_state)
        rec["enabled"] = not rec["enabled"]
        next_state["peq"] = rec
        return next_state
    if field == "crossfeed":
        if not crossfeed_available(next_state):
            return next_state
        if crossfeed_on(next_state):
            next_state["crossfeed_last"] = crossfeed_preferred(next_state)
            next_state["crossfeed"] = "off"
        else:
            mode = crossfeed_preferred(next_state)
            next_state["crossfeed"] = mode
            next_state["crossfeed_last"] = mode
        return next_state
    if field == "eq":
        if _is_on(next_state["eq"]):
            # Turning the EQ off resets the preset to flat (the saved custom
            # curve is kept in user_presets; only the active choice goes back
            # to flat).
            next_state["eq_last"] = "flat"
            next_state["eq_bands"] = list(EQ_BUILTIN["flat"])
            next_state["eq"] = "off"
            return next_state
        ids = [i for i in eq_ids(next_state) if i != "off"]
        last = next_state.get("eq_last")
        if last in ids:
            next_state["eq"] = last
        elif ids:
            next_state["eq"] = ids[0]
        return next_state
    raise ValueError(f"unknown sound field: {field}")


_WATCH_UNSET = object()


class SoundWatcher:
    """Notify when sound.json appears, changes, or is replaced atomically."""

    def __init__(
        self,
        path: Path,
        on_change: Callable[[dict[str, Any]], None],
    ) -> None:
        self.path = Path(path)
        self.on_change = on_change
        self._file_mon: Gio.FileMonitor | None = None
        self._dir_mon: Gio.FileMonitor | None = None
        self._last: Any = _WATCH_UNSET

    def load(self) -> dict[str, Any]:
        return load(self.path)

    def start(self) -> None:
        Gio, GLib = _gio()
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        self._dir_mon = Gio.File.new_for_path(str(parent)).monitor_directory(
            Gio.FileMonitorFlags.NONE, None
        )
        self._dir_mon.connect("changed", self._on_dir)
        if self.path.exists():
            self._watch_file()

    def stop(self) -> None:
        for mon in (self._file_mon, self._dir_mon):
            if mon is not None:
                mon.cancel()
        self._file_mon = self._dir_mon = None

    def _watch_file(self) -> None:
        Gio, GLib = _gio()
        if self._file_mon is not None:
            self._file_mon.cancel()
        self._file_mon = Gio.File.new_for_path(str(self.path)).monitor_file(
            Gio.FileMonitorFlags.NONE, None
        )
        self._file_mon.connect("changed", self._on_file)

    def _emit(self) -> None:
        data = load(self.path)
        if data == self._last:
            return
        self._last = data
        self.on_change(data)

    def _on_file(
        self,
        _monitor: Gio.FileMonitor,
        _file: Gio.File,
        _other: Gio.File | None,
        event: Gio.FileMonitorEvent,
    ) -> None:
        Gio, GLib = _gio()
        if event in (
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.CHANGED,
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.DELETED,
            Gio.FileMonitorEvent.MOVED,
            Gio.FileMonitorEvent.RENAMED,
        ):
            GLib.idle_add(once(self._emit))

    def _on_dir(
        self,
        _monitor: Gio.FileMonitor,
        file: Gio.File,
        _other: Gio.File | None,
        event: Gio.FileMonitorEvent,
    ) -> None:
        Gio, GLib = _gio()
        if Path(file.get_path() or "") != self.path:
            return
        if event in (
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.MOVED,
            Gio.FileMonitorEvent.RENAMED,
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
        ):
            self._watch_file()
            GLib.idle_add(once(self._emit))
        elif event == Gio.FileMonitorEvent.DELETED:
            GLib.idle_add(once(self._emit))
