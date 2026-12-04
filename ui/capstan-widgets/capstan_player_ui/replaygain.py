"""ReplayGain state used by the sound hub toggle.

The user-facing control is a plain on/off. On means MPD replaygain mode
auto (album gain when playing an album in order, else track). Off leaves
playback bit-perfect. Preamp, fallback and clipping prevention stay at
fixed internal values and are not shown. analysed_line() remains for
library coverage, but the hub does not display it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from capstan_widgets import sound


def analysed_line(tracks=None, total=None, *, music_dir=None, catalog_path=None) -> str:
    """Coverage line: 'N of M tracks analysed'.

    Kept for library tools and tests. The sound hub no longer shows it.
    """
    from capstan_library.replaygain import analysed_line as _line

    return _line(tracks, total, path=catalog_path, music_dir=music_dir)


@dataclass
class ReplayGainState:
    enabled: bool = False
    mode: str = sound.REPLAYGAIN_ON
    preamp: float = 0.0
    fallback: float = 0.0
    limit: bool = True
    available: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_sound(cls, state: Mapping[str, Any]) -> "ReplayGainState":
        st = sound._normalize(state)
        mode = sound.replaygain_mode(st)
        return cls(
            enabled=mode != "off",
            mode=sound.REPLAYGAIN_ON if mode != "off" else sound.REPLAYGAIN_ON,
            preamp=0.0,
            fallback=0.0,
            limit=True,
            available=sound.replaygain_available(st),
            extra=st,
        )

    def to_sound(self) -> dict[str, Any]:
        st = dict(self.extra or sound._normalize(None))
        st["replaygain"] = sound.REPLAYGAIN_ON if self.enabled else "off"
        st["replaygain_last"] = sound.REPLAYGAIN_ON
        st["replaygain_preamp"] = 0.0
        st["replaygain_fallback"] = 0.0
        st["replaygain_limit"] = True
        st["replaygain_available"] = bool(self.available)
        return sound._normalize(st)

    def toggle(self) -> None:
        if not self.available:
            return
        self.enabled = not self.enabled
        self.mode = sound.REPLAYGAIN_ON


__all__ = [
    "ReplayGainState",
    "analysed_line",
]
