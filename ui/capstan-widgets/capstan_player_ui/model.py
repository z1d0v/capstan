"""Display state for the full-screen player. Pure Python (no GTK).

Everything shown comes from capstan-player over D-Bus (MPRIS + the
org.capstan.Player queue API) or from the bio/album data files.
There is no sample or fake data here; with no track the UI shows its
empty state. Preview fixtures live in the preview render scripts only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from capstan_library.formats import is_playable
from capstan_widgets.data import NowPlaying
from capstan_ui.style import shorten_no_ellipsis

from capstan_player.audio_status import AudioStatus
from capstan_player.stream_status import StreamStatus

from .eq import EqState
from .normalizer import NormalizerState
from .phase import PhaseState
from .replaygain import ReplayGainState
from .library import LibraryState
from .pages import Nav
from .search import SearchState

EMPTY_VALUE = "—"


def fmt_time(seconds: float | int | None) -> str:
    n = max(0, int(seconds or 0))
    h, rem = divmod(n, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fit_words(text: str, width_fn: Callable[[str], float], max_w: float) -> str:
    """One line, shortened by whole words (then a parenthetical), never with '...'."""
    return shorten_no_ellipsis(text, width_fn, max_w)


def has_track(np: NowPlaying | None) -> bool:
    return bool(np and (np.title or np.artist or np.album))


# Player-page quality line only. The home-widget short label (96k/24) stays on
# NowPlaying.quality_label. DSD on the SE path is played as 352.8 kHz / 32 PCM;
# this formatter still shows the source format when dsd is set.
DSD_MHZ = {64: "2.8", 128: "5.6", 256: "11.2", 512: "22.6"}
DSD_HZ = {64: 2_822_400, 128: 5_644_800, 256: 11_289_600, 512: 22_579_200}
_DSD_LEVEL_RE = re.compile(r"(?:dsd\s*)?(64|128|256|512)\b", re.IGNORECASE)


def _as_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _truthy_dsd(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def _status_field(src: Any, name: str) -> Any:
    if src is None:
        return None
    if isinstance(src, dict):
        return src.get(name)
    return getattr(src, name, None)


def _dsd_level(dsd: Any = None, sample_rate: int = 0) -> int | None:
    if isinstance(dsd, str) and dsd.strip():
        match = _DSD_LEVEL_RE.search(dsd.strip())
        if match:
            return int(match.group(1))
    rate = _as_int(sample_rate)
    for level, hz in DSD_HZ.items():
        if rate == hz:
            return level
    return None


def _khz_label(rate_hz: int) -> str:
    """44.1 kHz, 48 kHz (no trailing .0), 352.8 kHz."""
    khz = rate_hz / 1000
    if abs(khz - round(khz)) < 1e-9:
        return f"{int(round(khz))} kHz"
    return f"{khz:.1f} kHz"


def format_player_quality(
    sample_rate: Any = 0,
    bit_depth: Any = 0,
    dsd: Any = None,
    audio: Any = None,
    sound: Any = None,
    *,
    allow_rate_only: bool = False,
) -> str:
    """Clean, verbose quality line for the player page.

    PCM: '96 kHz / 24 bit' or '44.1 kHz / 16 bit'.
    DSD: 'DSD64 · 2.8 MHz' (source format, even when the SE path plays PCM).
    Lossy streams (allow_rate_only=True, bit_depth=0): '44.1 kHz' / '48 kHz'.
    Empty string means the quality row should be hidden.
    Codec names (FLAC, DSF, …) belong on the separate format row.
    """
    rate = _as_int(sample_rate)
    depth = _as_int(bit_depth)
    flag = dsd
    if not _truthy_dsd(flag):
        for src in (audio, sound):
            val = _status_field(src, "dsd")
            if _truthy_dsd(val):
                flag = val
                break
    level = _dsd_level(flag, rate)
    if level is not None:
        return f"DSD{level} · {DSD_MHZ[level]} MHz"
    if _truthy_dsd(flag):
        return "DSD"
    if rate > 0 and depth > 0:
        return f"{_khz_label(rate)} / {depth} bit"
    if rate > 0 and allow_rate_only:
        return _khz_label(rate)
    return ""


def player_rows(
    np: NowPlaying | None,
    audio: Any = None,
    sound: Any = None,
    stream: Any = None,
) -> list[tuple[str, str]]:
    """Rows in the approved order: artist, album, track, then quality and format.

    Quality is omitted when it cannot be formatted (unknown or missing values).
    The format row still holds the codec name (FLAC, DSF, …).
    When an external streaming service is active (capstan-stream), an extra
    'source' row displays the uppercase service label (rendered in gold).
    """
    s = np or NowPlaying()
    streaming = bool(stream is not None and getattr(stream, "active", False))
    quality = format_player_quality(
        s.sample_rate, s.bit_depth, dsd=s.dsd, audio=audio, sound=sound,
        allow_rate_only=streaming,
    )
    fmt = (s.format or "").strip() or EMPTY_VALUE
    rows = [
        ("artist", s.artist or EMPTY_VALUE),
        ("album", s.display_album or EMPTY_VALUE),
        ("track", s.display_title or EMPTY_VALUE),
    ]
    if quality:
        rows.append(("quality", quality))
    rows.append(("format", fmt))
    if stream is not None and getattr(stream, "active", False):
        label = str(getattr(stream, "service_label", "") or "").strip()
        if label:
            rows.append(("source", label))
    return rows


def strip_ext(name: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{2,4}$", "", name or "")


def _bg_fade():  # noqa: ANN202
    from capstan_ui.covercolor import BgFade

    return BgFade()


@dataclass
class StreamBrowseState:
    """In-player Streaming mode state (only populated when mode == 'streaming')."""
    mode: str = "library"          # "library" | "streaming"
    service: str = "tidal"         # "tidal" | "qobuz"
    tab: str = "albums"            # "albums" | "playlists" | "tracks"
    available: bool = False        # stream.sock present
    services: dict[str, dict[str, Any]] = field(default_factory=dict)
    albums: list[dict[str, Any]] = field(default_factory=list)
    playlists: list[dict[str, Any]] = field(default_factory=list)
    tracks: list[dict[str, Any]] = field(default_factory=list)
    search_query: str = ""
    search_albums: list[dict[str, Any]] = field(default_factory=list)
    search_tracks: list[dict[str, Any]] = field(default_factory=list)
    search_loading: bool = False
    loading: bool = False
    wifi_connecting: bool = False
    error: str = ""
    loaded_key: tuple[str, str] | None = None

    @property
    def is_streaming(self) -> bool:
        return self.mode == "streaming"

    def signed_in(self, service: str | None = None) -> bool | None:
        svc = service or self.service
        entry = self.services.get(svc)
        if not isinstance(entry, dict):
            return None
        return entry.get("signed_in") is True


@dataclass
class UIState:
    np: NowPlaying = field(default_factory=NowPlaying)
    nav: Nav = field(default_factory=Nav)
    file: str = ""
    favorite: bool = False
    queue: dict[str, Any] = field(default_factory=lambda: {"current": -1, "tracks": []})
    album_tracks: dict[str, Any] = field(default_factory=lambda: {"tracks": [], "current": ""})
    bio: dict[str, Any] = field(default_factory=dict)
    album: dict[str, Any] = field(default_factory=dict)
    playlists: list[str] = field(default_factory=list)
    new_name: str = ""
    # "+" menu opened by a long-press on a library track row (decided 2026-11-22):
    # that track's dict (file, title, ...); None = the "+" button's playing track
    plus_target: dict[str, Any] | None = None
    shift: bool = True  # capitalise the first letter of a new playlist name
    toast: str = ""
    fade: float = 1.0  # cover fade-in, 0..1 (VHS-style intro on track start)
    queue_scroll: float = 0.0  # px; 0 puts the current track at the top
    seek_dragging: bool = False
    seek_frac: float | None = None
    page_scroll: dict[str, float] = field(default_factory=dict)
    page_content_h: dict[str, float] = field(default_factory=dict)
    art_path: str = ""
    lib: LibraryState = field(default_factory=LibraryState)
    search: SearchState = field(default_factory=SearchState)
    scale: float = 0.0  # design -> logical px (set by the window; 0 = AM2 default)
    eq: EqState = field(default_factory=EqState)
    phase: PhaseState = field(default_factory=PhaseState)
    replaygain: ReplayGainState = field(default_factory=ReplayGainState)
    normalizer: NormalizerState = field(default_factory=NormalizerState)
    sound: dict = field(default_factory=dict)
    audio: AudioStatus = field(default_factory=AudioStatus)  # /run/capstan/audio.json, read-only
    stream: StreamStatus = field(default_factory=StreamStatus)  # capstan-stream's stream.json (optional), read-only
    streaming: StreamBrowseState = field(default_factory=StreamBrowseState)
    help_topic: str = ""
    help_scroll: float = 0.0
    help_max_scroll: float = 0.0
    # "match background to cover" (modern): option on + the background fade
    # (capstan_ui.covercolor.BgFade; colours come from covermatch / covercolor).
    cover_match: bool = False
    cover_fade: Any = field(default_factory=_bg_fade)

    @property
    def has_track(self) -> bool:
        return has_track(self.np)

    @property
    def stream_label(self) -> str:
        """Gold service badge label ('TIDAL' or 'QOBUZ') while capstan-stream is active."""
        if getattr(self.stream, "active", False):
            return str(getattr(self.stream, "service_label", "") or "").strip()
        return ""

    @property
    def plus_file(self) -> str:
        """The file the "+" menu acts on: a long-pressed track, else the playing one."""
        t = self.plus_target
        return str((t or {}).get("file") or "") if t is not None else (self.file or "")

    @property
    def plus_playable(self) -> bool:
        f = self.plus_file
        return bool(f) and is_playable(f)

    @property
    def current_playable(self) -> bool:
        """The '+' menu and heart only act on files the slim MPD can decode."""
        return bool(self.file) and is_playable(self.file)

    def up_next(self) -> dict[str, Any] | None:
        q = self.queue or {}
        tracks = q.get("tracks") or []
        cur = int(q.get("current", -1))
        if 0 <= cur + 1 < len(tracks):
            return tracks[cur + 1]
        return None
