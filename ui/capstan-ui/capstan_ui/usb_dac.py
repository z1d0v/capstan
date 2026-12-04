"""USB DAC contract (audio.json v0) and format labels.

A missing or empty usb_dac object means the mode is off. This module is
pure: no I/O, no capstan-sys, nothing on the draw path.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MODES = ("off", "host", "gadget")
FORMATS = ("pcm", "dsd_native", "dop")
DSD_MHZ = {64: "2.8", 128: "5.6", 256: "11.2", 512: "22.6"}


@dataclass(frozen=True)
class UsbDac:
    """Parsed audio.json usb_dac object."""

    mode: str = "off"  # off | host | gadget
    device: str = ""
    hw_volume: bool | None = None
    streaming: bool = False
    rate: int | None = None  # Hz; DSD sample rate when format is DSD
    bits: int | None = None
    format: str | None = None  # pcm | dsd_native | dop
    gadget_enabled: bool = False

    @property
    def on(self) -> bool:
        return self.mode in ("host", "gadget")


def _bool(v: Any, default: bool | None = False) -> bool | None:
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
    return default


def _int(v: Any) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _mode(v: Any) -> str:
    raw = str(v or "").strip().lower()
    return raw if raw in MODES else "off"


def _format(v: Any) -> str | None:
    raw = str(v or "").strip().lower()
    if raw in FORMATS:
        return raw
    if raw in ("dsd", "native", "dsd-native", "dsd_nat"):
        return "dsd_native"
    return None


def parse_usb_dac(audio: Mapping[str, Any] | None) -> UsbDac:
    """Parse audio.json (or a bare usb_dac object). Missing -> off."""
    src = dict(audio or {})
    raw = src.get("usb_dac", src if "mode" in src or "gadget_enabled" in src else None)
    if not isinstance(raw, Mapping):
        return UsbDac()
    mode = _mode(raw.get("mode"))
    return UsbDac(
        mode=mode,
        device=str(raw.get("device") or "").strip(),
        hw_volume=_bool(raw.get("hw_volume"), None),
        streaming=bool(_bool(raw.get("streaming"), False)),
        rate=_int(raw.get("rate")),
        bits=_int(raw.get("bits")),
        format=_format(raw.get("format")),
        gadget_enabled=bool(_bool(raw.get("gadget_enabled"), False)),
    )


def usb_dac_mode(audio: Mapping[str, Any] | None = None) -> str | None:
    """'host' or 'gadget', or None when missing or off."""
    mode = parse_usb_dac(audio).mode
    return mode if mode in ("host", "gadget") else None


def dsd_level(rate: int | None) -> int | None:
    """DSD64/128/256/512 from a DSD sample rate in Hz."""
    if not rate or rate <= 0:
        return None
    n = round(rate / 44100)
    return n if n in DSD_MHZ else None


def khz_label(rate_hz: int) -> str:
    if rate_hz <= 0:
        return ""
    if rate_hz % 1000 == 0:
        return f"{rate_hz // 1000} kHz"
    return f"{rate_hz / 1000:.1f} kHz".replace(".0 ", " ")


def incoming_label(dac: UsbDac) -> str:
    """Gadget incoming format, e.g. '96 kHz / 24 bit' or 'DSD64 · 2.8 MHz'."""
    fmt = dac.format
    rate = dac.rate
    bits = dac.bits
    if fmt in ("dsd_native", "dop") or (fmt is None and rate and rate >= 2822400):
        level = dsd_level(rate)
        if level is not None:
            text = f"DSD{level} · {DSD_MHZ[level]} MHz"
        elif rate:
            text = f"DSD · {khz_label(rate)}"
        else:
            text = "DSD"
        if fmt == "dop":
            return f"DoP · {text}"
        return text
    if rate and bits:
        return f"{khz_label(rate)} / {bits} bit"
    if rate:
        return khz_label(rate)
    return ""


def gadget_bar_format(dac: UsbDac) -> str:
    """Status-bar format slot in gadget mode, idle or streaming."""
    incoming = incoming_label(dac) if dac.streaming or dac.rate or dac.format else ""
    if incoming:
        return f"USB DAC  ·  {incoming}"
    return "USB DAC"


def host_format_label(dac: UsbDac, fallback: str | None = None) -> str | None:
    """Host-mode format: native DSD vs PCM/DoP, else the usual playing label."""
    fmt = dac.format
    if fmt == "dsd_native":
        level = dsd_level(dac.rate)
        return f"DSD{level}" if level else "DSD"
    if fmt == "dop":
        level = dsd_level(dac.rate)
        return f"DoP · DSD{level}" if level else "DoP"
    if fmt == "pcm" and dac.rate and dac.bits:
        return f"{khz_label(dac.rate)} / {dac.bits} bit"
    return fallback or None
