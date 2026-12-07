"""Where the home's music comes from: the local library (MPD).

SourceState is what the home's Library row and Now playing block need.
"""
from __future__ import annotations

from dataclasses import dataclass

from .data import NowPlaying


@dataclass(frozen=True)
class SourceState:
    """The home's view of the local library source.

    active: "library" while local playback is playing, else None.
    title / artist: the playing track.
    """
    active: str | None = None
    title: str = ""
    artist: str = ""

    def row_kinds(self) -> tuple[str, ...]:
        """The rows the home shows, top to bottom."""
        return ("library",)


def home_state(np: NowPlaying | None) -> tuple[NowPlaying, SourceState]:
    """What the home shows: the Now playing track and the SourceState."""
    local = np or NowPlaying()
    local_playing = bool(local.has_track and (local.playing or local.status == "Playing"))
    src = SourceState(
        active="library" if local_playing else None,
        title=local.display_title if local_playing else "",
        artist=local.artist if local_playing else "",
    )
    return local, src
