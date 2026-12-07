"""Built-in MPRIS service for capstan-player.

Event-driven: the service is refreshed when MPD idle reports a change,
never by polling. Exposes org.mpris.MediaPlayer2, org.mpris.MediaPlayer2.Player,
and the custom org.capstan.Player interface (bit-perfect, format, output,
and OpenView / ViewRequested for the future full-screen UI).

Dependency: python-dbus-next (pure Python, asyncio). Chosen over PyGObject
GLib/Gio so the player service can run without GTK and share an asyncio
loop with the MPD idle waiter.
"""
from __future__ import annotations

import contextvars
import hashlib
import inspect
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable

from dbus_next import PropertyAccess, Variant
from dbus_next.service import ServiceInterface, dbus_property, method, signal

from . import mpdclient
from capstan_ui import config as _config

BUS_NAME = "org.mpris.MediaPlayer2.capstan"
OBJECT_PATH = "/org/mpris/MediaPlayer2"
ROOT_IFACE = "org.mpris.MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
CAPSTAN_IFACE = "org.capstan.Player"

# Full-screen views the home tiles can request. OpenView always logs and
# emits ViewRequested. These views are served by capstan-player-ui (started or
# raised, returns OPEN_VIEW_OK).
OPEN_VIEWS = ("player", "library", "streaming", "eq", "search", "sound")
IMPLEMENTED_VIEWS = ("player", "library", "streaming", "eq", "search", "sound")
OPEN_VIEW_OK = "ok"
OPEN_VIEW_NOT_IMPLEMENTED = "not implemented yet"
UI_BUS_NAME = "org.capstan.PlayerUI"

MICRO = 1_000_000

log = logging.getLogger("capstan-player")

# dbus-next does not pass the invocation message into @method handlers.
# A bus user hook records the sender so Play/Pause/… can log it.
_dbus_sender: contextvars.ContextVar[str] = contextvars.ContextVar(
    "capstan_mpris_sender", default=""
)


def invocation_sender() -> str:
    return _dbus_sender.get() or ""


def capture_invocation_sender(msg: Any) -> bool:
    """Record the D-Bus method-call sender, then let normal dispatch continue."""
    try:
        from dbus_next.constants import MessageType

        if getattr(msg, "message_type", None) == MessageType.METHOD_CALL:
            _dbus_sender.set(getattr(msg, "sender", None) or "")
    except Exception:
        pass
    return False



def file_uri(path: str | None) -> str:
    if not path:
        return ""
    p = Path(path).resolve()
    return p.as_uri() if p.is_file() else Path(path).absolute().as_uri()


def _v(signature: str, value: Any) -> Variant:
    return Variant(signature, value)


def default_quality() -> dict[str, Any]:
    return {
        "bit_perfect": False,
        "sample_rate": 0,
        "bit_depth": 0,
        "format": "",
        "output_path": "",
        "dsd": "",
    }


class PlayerState:
    """In-memory now-playing + quality, filled from MPD on events."""

    def __init__(self) -> None:
        self.playback = "Stopped"  # Playing | Paused | Stopped
        self.file = ""
        self.title = ""
        self.artist = ""
        self.album = ""
        self.trackid = "/org/mpris/MediaPlayer2/TrackList/NoTrack"
        self.duration_us = 0
        self.position_us = 0
        self.position_mono = time.monotonic()
        self.volume = 1.0  # hardware volume, 0..1; 1.0 if MPD has no mixer
        self.can_seek = False
        self.can_control = True
        self.art_url = ""
        self.quality = default_quality()
        self.has_mixer = False

    def copy_quality(self) -> dict[str, Any]:
        return dict(self.quality)

    def live_position_us(self) -> int:
        pos = self.position_us
        if self.playback == "Playing":
            pos += int((time.monotonic() - self.position_mono) * MICRO)
        if self.duration_us:
            pos = max(0, min(self.duration_us, pos))
        return max(0, pos)

    def display_playback(self) -> str:
        """MPRIS PlaybackStatus. Playing with nothing plugged in stays Playing (the idle sink plays it muted)."""
        return self.playback


def apply_mpd(
    state: PlayerState,
    status: dict[str, str],
    song: dict[str, str],
    path_cfg: dict[str, str] | None = None,
    art_url: str = "",
) -> tuple[list[str], bool]:
    """Update state from MPD status + currentsong.

    Returns (changed MPRIS property names, quality_changed).
    """
    mapped = mpdclient.map_state(status, song, path_cfg)
    mpd_state = (status.get("state") or "stop").lower()
    playback = {"play": "Playing", "pause": "Paused"}.get(mpd_state, "Stopped")
    path = song.get("file") or ""
    title = mapped.get("title") or ""
    artist = mapped.get("artist") or ""
    album = mapped.get("album") or ""
    duration_s = float(mapped.get("duration_s") or 0)
    position_s = float(mapped.get("position_s") or 0)
    duration_us = int(duration_s * MICRO)
    position_us = int(position_s * MICRO)

    vol_raw = status.get("volume")
    has_mixer = vol_raw is not None and vol_raw != "-1"
    try:
        volume = max(0.0, min(1.0, int(vol_raw) / 100.0)) if has_mixer else 1.0
    except (TypeError, ValueError):
        volume = 1.0
        has_mixer = False

    rate = int(mapped.get("rate_hz") or 0)
    depth = int(mapped.get("bit_depth") or 0)
    fmt = mapped.get("codec") or ""
    if mapped.get("dsd") and not fmt:
        fmt = str(mapped["dsd"])
    bit_perfect = bool(mapped.get("bit_perfect"))
    output = " ".join(x for x in (mapped.get("pcm") or "", mapped.get("jack") or "") if x).strip()

    quality = {
        "bit_perfect": bit_perfect,
        "sample_rate": rate,
        "bit_depth": depth,
        "format": fmt,
        "output_path": output,
        "dsd": str(mapped.get("dsd") or ""),
    }

    changed: list[str] = []
    quality_changed = quality != state.quality

    def note(name: str, old: Any, new: Any) -> Any:
        if old != new:
            changed.append(name)
        return new

    state.playback = note("PlaybackStatus", state.playback, playback)
    old_meta = (state.title, state.artist, state.album, state.trackid, state.duration_us, state.art_url, state.file)
    state.file = path
    state.title = title
    state.artist = artist
    state.album = album
    if path:
        # Object paths may only contain [A-Za-z0-9_]. Hash the file path.
        slug = hashlib.sha256(path.encode("utf-8")).hexdigest()[:32]
        state.trackid = f"/org/mpris/MediaPlayer2/track/{slug}"
    else:
        state.trackid = "/org/mpris/MediaPlayer2/TrackList/NoTrack"
    state.duration_us = duration_us
    state.position_us = position_us
    state.position_mono = time.monotonic()
    if art_url:
        state.art_url = art_url
    new_meta = (state.title, state.artist, state.album, state.trackid, state.duration_us, state.art_url, state.file)
    if old_meta != new_meta:
        changed.append("Metadata")
    state.volume = note("Volume", state.volume, volume)
    state.has_mixer = has_mixer
    state.can_seek = bool(path and duration_us > 0)
    if "CanSeek" not in changed:
        pass
    state.quality = quality
    # Unique, keep order
    out: list[str] = []
    for n in changed:
        if n not in out:
            out.append(n)
    return out, quality_changed


def metadata_dict(state: PlayerState) -> dict[str, Variant]:
    meta: dict[str, Variant] = {
        "mpris:trackid": _v("o", state.trackid),
    }
    if state.duration_us:
        meta["mpris:length"] = _v("x", state.duration_us)
    if state.art_url:
        meta["mpris:artUrl"] = _v("s", state.art_url)
    if state.title:
        meta["xesam:title"] = _v("s", state.title)
    if state.artist:
        meta["xesam:artist"] = _v("as", [state.artist])
        meta["xesam:albumArtist"] = _v("as", [state.artist])
    if state.album:
        meta["xesam:album"] = _v("s", state.album)
    if state.file:
        # MPD paths may be relative; still useful as a hint.
        if os.path.isabs(state.file):
            meta["xesam:url"] = _v("s", file_uri(state.file))
        else:
            meta["xesam:url"] = _v("s", state.file)
    return meta


def quality_variants(q: dict[str, Any]) -> dict[str, Variant]:
    return {
        "BitPerfect": _v("b", bool(q.get("bit_perfect"))),
        "SampleRate": _v("u", int(q.get("sample_rate") or 0)),
        "BitDepth": _v("u", int(q.get("bit_depth") or 0)),
        "Format": _v("s", str(q.get("format") or "")),
        "OutputPath": _v("s", str(q.get("output_path") or "")),
        "Dsd": _v("s", str(q.get("dsd") or "")),
    }


class RootInterface(ServiceInterface):
    def __init__(self) -> None:
        super().__init__(ROOT_IFACE)

    @dbus_property(access=PropertyAccess.READ)
    def CanQuit(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def CanRaise(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def CanSetFullscreen(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def HasTrackList(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def Identity(self) -> "s":
        return "Capstan Player"

    @dbus_property(access=PropertyAccess.READ)
    def DesktopEntry(self) -> "s":
        return "capstan-player"

    @dbus_property(access=PropertyAccess.READ)
    def SupportedUriSchemes(self) -> "as":
        return ["file"]

    @dbus_property(access=PropertyAccess.READ)
    def SupportedMimeTypes(self) -> "as":
        return [
            "audio/flac",
            "audio/x-flac",
            "audio/mpeg",
            "audio/mp4",
            "audio/x-m4a",
            "audio/wav",
            "audio/x-wav",
            "audio/aiff",
            "audio/x-dsf",
            "audio/x-dff",
            "audio/ogg",
            "audio/opus",
        ]

    @method()
    def Raise(self) -> '':
        return

    @method()
    def Quit(self) -> '':
        return


class PlayerInterface(ServiceInterface):
    def __init__(self, state: PlayerState, transport: Callable[[str], None], seek: Callable[[int], None]) -> None:
        super().__init__(PLAYER_IFACE)
        self.state = state
        self._transport = transport
        self._seek = seek

    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> "s":
        return self.state.display_playback()

    @dbus_property(access=PropertyAccess.READ)
    def LoopStatus(self) -> "s":
        return "None"

    @dbus_property(access=PropertyAccess.READ)
    def Rate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def Shuffle(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def Metadata(self) -> "a{sv}":
        return metadata_dict(self.state)

    @dbus_property(access=PropertyAccess.READWRITE)
    def Volume(self) -> "d":
        return float(self.state.volume)

    @Volume.setter
    def Volume(self, value: "d") -> '':
        # Read-only in practice: volume and mute are owned by capstan-audio-route.
        # The player never sets volume (MPRIS keeps the property writable).
        return None

    @dbus_property(access=PropertyAccess.READ)
    def Position(self) -> "x":
        return int(self.state.live_position_us())

    @dbus_property(access=PropertyAccess.READ)
    def MinimumRate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def MaximumRate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def CanGoNext(self) -> "b":
        return bool(self.state.file) or self.state.playback != "Stopped"

    @dbus_property(access=PropertyAccess.READ)
    def CanGoPrevious(self) -> "b":
        return bool(self.state.file) or self.state.playback != "Stopped"

    @dbus_property(access=PropertyAccess.READ)
    def CanPlay(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def CanPause(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def CanSeek(self) -> "b":
        return bool(self.state.can_seek)

    @dbus_property(access=PropertyAccess.READ)
    def CanControl(self) -> "b":
        return True

    def _invoke_transport(self, action: str, source: str) -> None:
        fn = self._transport
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        if "source" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        ):
            fn(action, source=source)
        else:
            fn(action)

    def _call_transport(self, action: str, method: str) -> None:
        """Run a transport action; log errors instead of raising into D-Bus."""
        sender = invocation_sender()
        source = f"{method} from {sender} (mpris)" if sender else f"{method} (mpris)"
        try:
            self._invoke_transport(action, source)
        except Exception as exc:
            log.warning("MPRIS %s failed: %s", method, exc)

    @method()
    def Next(self) -> '':
        self._call_transport("next", "Next")

    @method()
    def Previous(self) -> '':
        self._call_transport("previous", "Previous")

    @method()
    def Pause(self) -> '':
        self._call_transport("pause", "Pause")

    @method()
    def PlayPause(self) -> '':
        self._call_transport("toggle", "PlayPause")

    @method()
    def Stop(self) -> '':
        self._call_transport("stop", "Stop")

    @method()
    def Play(self) -> '':
        self._call_transport("play", "Play")

    @method()
    def Seek(self, Offset: "x") -> '':
        new_pos = self.state.live_position_us() + int(Offset)
        self._seek(max(0, new_pos))

    @method()
    def SetPosition(self, TrackId: "o", Position: "x") -> '':
        if TrackId and TrackId != self.state.trackid:
            return
        self._seek(max(0, int(Position)))

    @method()
    def OpenUri(self, Uri: "s") -> '':
        return

    @signal()
    def Seeked(self, Position: "x") -> "x":
        return Position


def handle_open_view(
    view: str,
    emit: Callable[[str], None] | None = None,
    launch: Callable[[str], None] | None = None,
) -> str:
    """Log an OpenView request, emit ViewRequested, and start/raise the UI.

    The running capstan-player-ui raises itself on ViewRequested; `launch` is
    called so a UI that is not running yet gets started. Views that are not
    built yet still emit (for future UIs) and return "not implemented yet".
    """
    name = (view or "").strip().lower()
    if name not in OPEN_VIEWS:
        log.info("OpenView ignored unknown view: %s", view)
        return "unknown view"
    log.info("OpenView requested: %s", name)
    if emit is not None:
        emit(name)
    if name not in IMPLEMENTED_VIEWS:
        return OPEN_VIEW_NOT_IMPLEMENTED
    if launch is not None:
        try:
            launch(name)
        except Exception as exc:  # never fail the D-Bus call on a launch error
            log.warning("OpenView could not start capstan-player-ui: %s", exc)
            return f"error: {exc}"
    return OPEN_VIEW_OK


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class _NoApi:
    """Placeholder used until the runtime binds the real queue API."""

    def __getattr__(self, name: str):
        def missing(*_a, **_k):
            raise RuntimeError("player API not bound")

        return missing


class CapstanInterface(ServiceInterface):
    """Custom interface: quality, OpenView, and the queue/playlist API.

    JSON-returning methods return {"error": "..."} on failure; string methods
    return "ok" or "error: ...". `api` is the runtime (see PlayerRuntime).
    """

    def __init__(self, state: PlayerState, api: Any = None, launch: Callable[[str], None] | None = None) -> None:
        super().__init__(CAPSTAN_IFACE)
        self.state = state
        self.api = api or _NoApi()
        self.launch = launch

    @dbus_property(access=PropertyAccess.READ)
    def BitPerfect(self) -> "b":
        return bool(self.state.quality.get("bit_perfect"))

    @dbus_property(access=PropertyAccess.READ)
    def SampleRate(self) -> "u":
        return int(self.state.quality.get("sample_rate") or 0)

    @dbus_property(access=PropertyAccess.READ)
    def BitDepth(self) -> "u":
        return int(self.state.quality.get("bit_depth") or 0)

    @dbus_property(access=PropertyAccess.READ)
    def Format(self) -> "s":
        return str(self.state.quality.get("format") or "")

    @dbus_property(access=PropertyAccess.READ)
    def OutputPath(self) -> "s":
        return str(self.state.quality.get("output_path") or "")

    @dbus_property(access=PropertyAccess.READ)
    def CurrentFile(self) -> "s":
        return str(self.state.file or "")

    @signal()
    def QualityChanged(self, Quality: "a{sv}") -> "a{sv}":
        return Quality

    @method()
    def OpenView(self, view: "s") -> "s":
        return handle_open_view(view, emit=self.ViewRequested, launch=self.launch)

    @signal()
    def ViewRequested(self, View: "s") -> "s":
        return View

    # --- queue and playlists (state stays in capstan-player / MPD) -------------

    def _wrap_json(self, fn: Callable[[], Any]) -> str:
        try:
            return _json(fn())
        except Exception as exc:
            log.info("Player call failed: %s", exc)
            return _json({"error": str(exc)})

    def _wrap_str(self, fn: Callable[[], Any]) -> str:
        try:
            out = fn()
            return str(out) if isinstance(out, str) else "ok"
        except Exception as exc:
            log.info("Player call failed: %s", exc)
            return f"error: {exc}"

    @method()
    def GetQueue(self) -> "s":
        return self._wrap_json(self.api.get_queue)

    @method()
    def PlayQueuePosition(self, Position: "u") -> "s":
        return self._wrap_str(lambda: self.api.play_position(int(Position)))

    @method()
    def RemoveQueuePosition(self, Position: "u") -> "s":
        return self._wrap_str(lambda: self.api.remove_position(int(Position)))

    @method()
    def ClearQueue(self) -> "s":
        return self._wrap_str(self.api.clear_queue)

    @method()
    def Enqueue(self, Uri: "s", Where: "s") -> "s":
        return self._wrap_str(lambda: self.api.enqueue(Uri, Where))

    @method()
    def ListPlaylists(self) -> "s":
        return self._wrap_json(self.api.list_playlists)

    @method()
    def AddToPlaylist(self, Name: "s", Uri: "s") -> "s":
        return self._wrap_str(lambda: self.api.add_to_playlist(Name, Uri, False))

    @method()
    def NewPlaylist(self, Name: "s", Uri: "s") -> "s":
        return self._wrap_str(lambda: self.api.add_to_playlist(Name, Uri, True))

    @method()
    def IsFavorite(self, Uri: "s") -> "b":
        try:
            return bool(self.api.is_favorite(Uri))
        except Exception:
            return False

    @method()
    def ToggleFavorite(self, Uri: "s") -> "s":
        return self._wrap_json(lambda: {"favorite": bool(self.api.toggle_favorite(Uri))})

    @method()
    def GetAlbumTracks(self) -> "s":
        return self._wrap_json(self.api.album_tracks)

    @method()
    def GetLyrics(self) -> "s":
        return self._wrap_json(self.api.lyrics)

    # --- library view (capstan library DB + MPD stored playlists) -------------

    @method()
    def GetLibraryAlbums(self) -> "s":
        return self._wrap_json(self.api.library_albums)

    @method()
    def GetLibraryArtists(self) -> "s":
        return self._wrap_json(self.api.library_artists)

    @method()
    def GetLibraryTracks(self) -> "s":
        return self._wrap_json(self.api.library_tracks)

    @method()
    def GetArtist(self, Name: "s") -> "s":
        return self._wrap_json(lambda: self.api.artist_page(Name))

    @method()
    def GetAlbum(self, Artist: "s", Title: "s") -> "s":
        return self._wrap_json(lambda: self.api.album_page(Artist, Title))

    @method()
    def GetPlaylists(self) -> "s":
        return self._wrap_json(self.api.playlists)

    @method()
    def GetPlaylist(self, Name: "s") -> "s":
        return self._wrap_json(lambda: self.api.playlist_page(Name))

    @method()
    def PlayAlbum(self, Artist: "s", Title: "s", StartFile: "s", Shuffle: "b") -> "s":
        return self._wrap_str(lambda: self.api.play_album(Artist, Title, StartFile, bool(Shuffle)))

    @method()
    def PlayPlaylist(self, Name: "s", Index: "u", Shuffle: "b") -> "s":
        return self._wrap_str(lambda: self.api.play_playlist(Name, int(Index), bool(Shuffle)))

    @signal()
    def QueueChanged(self) -> "":
        return None

    # --- library rescan (pull-to-refresh) -------------------------------------

    @method()
    def Rescan(self) -> "s":
        """Start a background library scan: "started" or "busy" (one runs)."""
        fn = getattr(self.api, "start_rescan", None)
        if fn is None:
            return "error: no scanner"
        try:
            return str(fn())
        except Exception as exc:
            log.info("Rescan failed: %s", exc)
            return f"error: {exc}"

    @method()
    def GetScanState(self) -> "s":
        return self._wrap_json(self.api.scan_state)

    @signal()
    def ScanProgress(self, Done: "u", Total: "u", Running: "b") -> "uub":
        return [Done, Total, Running]

    @signal()
    def LibraryChanged(self) -> "":
        return None

    @signal()
    def PlaylistsChanged(self) -> "":
        return None


class MPRISService:
    """Owns the three interfaces and emits change signals after MPD events."""

    def __init__(
        self,
        state: PlayerState | None = None,
        transport: Callable[[str], None] | None = None,
        seek: Callable[[int], None] | None = None,
        api: Any = None,
        launch: Callable[[str], None] | None = None,
    ) -> None:
        self.state = state or PlayerState()
        self.root = RootInterface()
        self.player = PlayerInterface(self.state, transport or (lambda a: None), seek or (lambda p: None))
        self.capstan = CapstanInterface(self.state, api=api, launch=launch)

    def bind(
        self,
        transport: Callable[[str], None],
        seek: Callable[[int], None],
    ) -> None:
        self.player._transport = transport
        self.player._seek = seek

    async def export(self, bus) -> None:
        if hasattr(bus, "add_message_handler"):
            bus.add_message_handler(capture_invocation_sender)
        bus.export(OBJECT_PATH, self.root)
        bus.export(OBJECT_PATH, self.player)
        bus.export(OBJECT_PATH, self.capstan)
        name = _config.get("CAPSTAN_MPRIS_BUS_NAME") or BUS_NAME
        await bus.request_name(name)

    def notify(self, changed: list[str], quality_changed: bool, seeked: bool = False) -> None:
        if changed:
            payload: dict[str, Any] = {}
            getters = {
                "PlaybackStatus": self.state.display_playback(),
                "Metadata": metadata_dict(self.state),
                "Volume": float(self.state.volume),
                "CanSeek": bool(self.state.can_seek),
                "CanGoNext": bool(self.state.file) or self.state.playback != "Stopped",
                "CanGoPrevious": bool(self.state.file) or self.state.playback != "Stopped",
            }
            for name in changed:
                if name == "Position":
                    continue  # MPRIS: use Seeked, do not spam PropertiesChanged
                if name in getters:
                    payload[name] = getters[name]
            if payload:
                self.player.emit_properties_changed(payload)
        if quality_changed:
            variants = quality_variants(self.state.quality)
            self.capstan.emit_properties_changed(
                {
                    "BitPerfect": bool(self.state.quality.get("bit_perfect")),
                    "SampleRate": int(self.state.quality.get("sample_rate") or 0),
                    "BitDepth": int(self.state.quality.get("bit_depth") or 0),
                    "Format": str(self.state.quality.get("format") or ""),
                    "OutputPath": str(self.state.quality.get("output_path") or ""),
                }
            )
            self.capstan.QualityChanged(variants)
        if seeked:
            self.player.Seeked(self.state.live_position_us())
