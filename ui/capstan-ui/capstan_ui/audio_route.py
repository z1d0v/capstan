"""Canonical audio.json route helpers.

On the device, capstan-audio-route writes the top-level ``route`` field
as ``off`` when nothing is plugged in. ``none`` also means no output
(legacy values, and the same word in ``jack_se`` / ``jack_btl``).
``usb`` and ``usb_gadget`` are live outputs. Callers that used to allow
play when the ``route`` field was missing keep doing so.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

NO_OUTPUT_ROUTES = frozenset({"off", "none"})
LIVE_ROUTES = frozenset({"se", "btl", "usb", "usb_gadget", "bluetooth"})

def route_is_off(route: Any) -> bool:
    """True for the no-output values ``off`` and ``none`` (any case)."""
    return str(route or "").strip().lower() in NO_OUTPUT_ROUTES


def route_field_is_off(data: Mapping[str, Any] | None) -> bool:
    """True when a present ``route`` field means no output.

    Missing, ``None``, or a blank value: False, so play-gating stays as
    it was before the field existed.
    """
    if not isinstance(data, Mapping) or "route" not in data:
        return False
    raw = data.get("route")
    if raw is None or str(raw).strip() == "":
        return False
    return route_is_off(raw)


def effective_playing(
    *,
    playing: bool = False,
    status: str | None = None,
    route: Any = None,
    route_present: bool = False,
) -> bool:
    """Whether transport should look, tick, and interpolate as playing.

    Route-independent: playing with no output is allowed.
    """
    if not (playing or (status or "") == "Playing"):
        return False
    return True
