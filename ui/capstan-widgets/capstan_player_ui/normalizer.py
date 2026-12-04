"""Dynamic normalizer state used by the sound hub toggle.

The user-facing control is a plain on/off. On is the standard mode
(the adapter verb "on"). A stored "gentle" setting migrates to on.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from capstan_widgets import sound


@dataclass
class NormalizerState:
    enabled: bool = False
    mode: str = "normal"
    available: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_sound(cls, state: Mapping[str, Any], *, dsd: Any = False) -> "NormalizerState":
        st = sound._normalize(state)
        rec = sound.normalizer_record(st)
        return cls(
            enabled=bool(rec["enabled"]),
            mode="normal",
            available=sound.normalizer_available(st, dsd=dsd),
            extra=st,
        )

    def to_sound(self) -> dict[str, Any]:
        st = dict(self.extra or sound._normalize(None))
        st["normalizer"] = {"enabled": bool(self.enabled), "mode": "normal"}
        return sound._normalize(st)

    def toggle(self) -> None:
        if not self.available:
            return
        self.enabled = not self.enabled
        self.mode = "normal"


__all__ = ["NormalizerState"]
