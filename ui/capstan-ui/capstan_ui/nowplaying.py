"""Canonical NowPlaying model shared across capstan-player, capstan-widgets, and capstan-shell.

Living in capstan-ui breaks the historical circular dependency where
capstan-player (stream_status.py) had to import NowPlaying from capstan-widgets.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

IFACE_PLAYER = "org.mpris.MediaPlayer2.Player"
IFACE_CAPSTAN = "org.capstan.Player"


def _variant_value(value: Any) -> Any:
    """Unwrap dbus-next Variant or already-unwrapped Gio value recursively."""
    if hasattr(value, "value") and hasattr(value, "signature"):
        return _variant_value(value.value)
    if isinstance(value, dict):
        return {k: _variant_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_variant_value(v) for v in value]
    return value


def _meta_str(meta: dict[str, Any], key: str, default: str = "") -> str:
    val = _variant_value(meta.get(key))
    if val is None:
        return default
    if isinstance(val, list):
        return str(val[0]) if val else default
    return str(val)


def with_fetched_position(
    player: dict[str, Any] | None,
    position_us: int | None,
) -> dict[str, Any]:
    """Overlay an explicit MPRIS Position (microseconds)."""
    out = dict(player or {})
    if position_us is not None:
        out["Position"] = position_us
    return out


@dataclass
class NowPlaying:
    playing: bool = False
    status: str = "Stopped"  # Playing | Paused | Stopped
    title: str = ""
    artist: str = ""
    album: str = ""
    art_url: str = ""
    position_s: float = 0.0
    duration_s: float = 0.0
    volume: float = 1.0
    bit_perfect: bool = False
    sample_rate: int = 0
    bit_depth: int = 0
    format: str = ""
    output_path: str = ""
    dsd: str = ""

    @property
    def display_title(self) -> str:
        """Track name shown in the UI. Tags and MPRIS stay on `title`."""
        from capstan_ui.display_trim import display_name

        return display_name(self.title, kind="track")

    @property
    def display_album(self) -> str:
        """Album name shown in the UI. Tags and MPRIS stay on `album`."""
        from capstan_ui.display_trim import display_name

        return display_name(self.album, kind="album")

    @property
    def quality_label(self) -> str:
        if self.dsd:
            return self.dsd
        if self.sample_rate and self.bit_depth:
            return f"{int(self.sample_rate) // 1000}k/{int(self.bit_depth)}"
        return ""

    @property
    def remaining_s(self) -> float:
        return max(0.0, (self.duration_s or 0) - (self.position_s or 0))

    @property
    def progress(self) -> float:
        if not self.duration_s:
            return 0.0
        return max(0.0, min(1.0, self.position_s / self.duration_s))

    @property
    def has_track(self) -> bool:
        """True when MPRIS metadata names a current track."""
        return bool(
            (self.title or "").strip()
            or (self.artist or "").strip()
            or (self.album or "").strip()
        )

    @classmethod
    def from_properties(
        cls,
        player: dict[str, Any] | None = None,
        capstan: dict[str, Any] | None = None,
    ) -> "NowPlaying":
        player = {k: _variant_value(v) for k, v in (player or {}).items()}
        capstan = {k: _variant_value(v) for k, v in (capstan or {}).items()}
        meta = player.get("Metadata") or {}
        if not isinstance(meta, dict):
            meta = {}
        meta = {str(k): _variant_value(v) for k, v in meta.items()}
        status = str(player.get("PlaybackStatus") or "Stopped")
        length = meta.get("mpris:length") or 0
        position = player.get("Position") or 0
        try:
            duration_s = int(length) / 1_000_000 if length else 0.0
        except (TypeError, ValueError):
            duration_s = 0.0
        try:
            position_s = int(position) / 1_000_000 if position else 0.0
        except (TypeError, ValueError):
            position_s = 0.0
        return cls(
            playing=status == "Playing",
            status=status,
            title=_meta_str(meta, "xesam:title"),
            artist=_meta_str(meta, "xesam:artist"),
            album=_meta_str(meta, "xesam:album"),
            art_url=_meta_str(meta, "mpris:artUrl"),
            position_s=position_s,
            duration_s=duration_s,
            volume=float(player.get("Volume") or 1.0),
            bit_perfect=bool(capstan.get("BitPerfect")),
            sample_rate=int(capstan.get("SampleRate") or 0),
            bit_depth=int(capstan.get("BitDepth") or 0),
            format=str(capstan.get("Format") or ""),
            output_path=str(capstan.get("OutputPath") or ""),
            dsd=str(capstan.get("Dsd") or ""),
        )

    def apply_changed(self, interface: str, changed: dict[str, Any]) -> None:
        changed = {k: _variant_value(v) for k, v in (changed or {}).items()}
        if interface == IFACE_PLAYER or interface.endswith(".Player"):
            if "PlaybackStatus" in changed:
                self.status = str(changed["PlaybackStatus"] or "Stopped")
                self.playing = self.status == "Playing"
            if "Volume" in changed:
                try:
                    self.volume = float(changed["Volume"])
                except (TypeError, ValueError):
                    pass
            if "Metadata" in changed and isinstance(changed["Metadata"], dict):
                meta = {str(k): _variant_value(v) for k, v in changed["Metadata"].items()}
                self.title = _meta_str(meta, "xesam:title", self.title)
                self.artist = _meta_str(meta, "xesam:artist", self.artist)
                self.album = _meta_str(meta, "xesam:album", self.album)
                self.art_url = _meta_str(meta, "mpris:artUrl", self.art_url)
                length = meta.get("mpris:length") or 0
                try:
                    self.duration_s = int(length) / 1_000_000 if length else 0.0
                except (TypeError, ValueError):
                    pass
            if "Position" in changed:
                try:
                    self.position_s = int(changed["Position"]) / 1_000_000
                except (TypeError, ValueError):
                    pass
        if interface == IFACE_CAPSTAN:
            if "BitPerfect" in changed:
                self.bit_perfect = bool(changed["BitPerfect"])
            if "SampleRate" in changed:
                self.sample_rate = int(changed["SampleRate"] or 0)
            if "BitDepth" in changed:
                self.bit_depth = int(changed["BitDepth"] or 0)
            if "Format" in changed:
                self.format = str(changed["Format"] or "")
            if "OutputPath" in changed:
                self.output_path = str(changed["OutputPath"] or "")
            if "Dsd" in changed:
                self.dsd = str(changed["Dsd"] or "")
