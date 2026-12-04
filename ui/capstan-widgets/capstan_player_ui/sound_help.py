"""Help copy for the sound-adjustments pages.

Titles and other single-line labels stay lowercase except acronyms, and
titles have no colon. Multi-sentence help bodies use sentence case: the
first letter of each sentence is capitalised, brand names like Sony take
a capital, and acronyms stay uppercase.
"""
from __future__ import annotations

# Each entry: title (title-24, no colon) and 2–4 body-20 sentences.
HELP: dict[str, tuple[str, str]] = {
    "badge": (
        "audio status",
        "The badge shows whether the current path is bit-perfect or whether DSP is on. "
        "Remaster DSD, when it is available and on, has its own label. "
        "A DSD track stays bit-perfect even if phase or the dynamic normalizer is enabled in settings, because those effects are forced off.",
    ),
    "remaster": (
        "remaster DSD",
        "Remaster DSD applies processing to DSD playback when the player supports it. "
        "It is unavailable when that capability is not present. "
        "Turning it on is shown on the audio status badge as remaster DSD.",
    ),
    "replaygain": (
        "volume leveling",
        "Volume leveling evens out loudness between tracks and albums using ReplayGain values. "
        "It never changes your files, and when it is off playback is bit-perfect.",
    ),
    "eq": (
        "equalizer",
        "Equalizer is a Sony-style ten-band equalizer with ±10 dB of gain on each band, in 0.5 dB steps. "
        "Presets set all ten bands at once; choosing one, then moving a band, becomes a custom curve you can save. "
        "Each band can be dragged ±10 dB in 0.5 dB steps, and the ten centres run from 31 Hz to 16 kHz. "
        "Turning it on means the path is no longer bit-perfect.",
    ),
    "eq.presets": (
        "presets",
        "Presets set all ten bands at once. "
        "Choosing one, then moving a band, becomes a custom curve you can save.",
    ),
    "eq.bands": (
        "bands",
        "Each band can be dragged ±10 dB in 0.5 dB steps. "
        "The ten centres run from 31 Hz to 16 kHz.",
    ),
    "dcpl": (
        "dc phase linearizer",
        "• B Normal: Sony’s default. Warmer, rounder bass, like an analog amp.\n"
        "• C Low: Strongest shift. Fuller, deeper, more relaxed bass.\n"
        "• A High: Lightest shift. Punchy, controlled bass with a touch of warmth.\n"
        "• Low/normal/high sets how strong each type is.",
    ),
    "phase.type": (
        "type",
        "Type chooses the character of the bass phase shift: a, b or c. "
        "Type b is Sony's usual setting and is the default.",
    ),
    "phase.level": (
        "level",
        "Level sets the strength: low, normal or high. "
        "Normal is Sony's default.",
    ),
    "normalizer": (
        "dynamic normalizer",
        "The dynamic normalizer is a live leveller, inspired by Sony's effect, that reduces the difference between loud and quiet parts within a track. "
        "Turning it on means the path is no longer bit-perfect, and it is not applied to DSD.",
    ),
    "dsee": (
        "DSEE ultimate",
        "DSEE ultimate is Sony's upscaling that restores detail lost in compressed files and 44.1 or 48 kHz tracks, "
        "including 24-bit ones. "
        "Hi-res and DSD files are never changed, and very low sample rates (32 kHz or below) are skipped. "
        "Turning it on or off takes effect from the next track. "
        "When it is on but not applied, the current track is hi-res, DSD, or a very low sample rate.",
    ),
    "vinyl": (
        "vinyl processor",
        "The vinyl processor adds faint echo and soft surface noise, like playing a record. "
        "Turning it on uses your last type, or type 1. "
        "A type sub-row then opens a list of the available types. "
        "Turning it on means the path is no longer bit-perfect.",
    ),
    "peq": (
        "parametric EQ",
        "The parametric EQ applies a headphone correction profile: up to 16 filters (peak, low or high shelf, low-pass and high-pass), each with its own frequency, gain and Q. "
        "A preamp of up to -24 dB keeps boosts from clipping. "
        "Profiles are imported in the AutoEQ (EqualizerAPO) format, and it is not applied to DSD. "
        "Turning it on means the path is no longer bit-perfect.",
    ),
    "crossfeed": (
        "crossfeed",
        "Crossfeed blends a little of each channel into the other, low-pass filtered like speakers in a room, so hard-panned recordings sound less like they are inside your head. "
        "It uses the Bauer (BS2B) method; the default feeds 4.5 dB below 700 Hz. "
        "It is not applied to DSD. "
        "Turning it on means the path is no longer bit-perfect.",
    ),
    "vinyl-type": (
        "type",
        "Type chooses the mix of record-like sounds, such as vibration, arm resonance, scratch and surface noise. "
        "Type 1 is the default.",
    ),
}


def has_topic(topic: str) -> bool:
    return topic in HELP


def help_title(topic: str) -> str:
    rec = HELP.get(topic)
    return rec[0] if rec else ""


def help_body(topic: str) -> str:
    rec = HELP.get(topic)
    return rec[1] if rec else ""


__all__ = ["HELP", "has_topic", "help_body", "help_title"]
