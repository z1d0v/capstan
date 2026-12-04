"""D-Bus client for capstan-player (MPRIS + org.capstan.Player) over Gio.

All playback control goes through MPRIS (PlayPause, Next, Previous,
SetPosition); the queue, playlists, favorites and album track list
go through the org.capstan.Player API, so MPD state stays in capstan-player.
"""
from __future__ import annotations

import json
import sys
import time
from typing import Any, Callable

from capstan_widgets.data import IFACE_CAPSTAN, IFACE_PLAYER, IFACE_PROPS, MPRIS_BUS, MPRIS_PATH, NowPlaying, _variant_value
from capstan_ui import config as _config

UI_APP_ID = "org.capstan.PlayerUI"
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"


def apply_metadata(np: NowPlaying, meta: dict[str, Any]) -> tuple[str, str]:
    """Replace track fields from a full MPRIS Metadata dict. Returns (trackid, url)."""
    meta = {str(k): _variant_value(v) for k, v in (meta or {}).items()}

    def one(key: str) -> str:
        v = meta.get(key)
        if isinstance(v, list):
            return str(v[0]) if v else ""
        return "" if v is None else str(v)

    np.title = one("xesam:title")
    np.artist = one("xesam:artist")
    np.album = one("xesam:album")
    np.art_url = one("mpris:artUrl")
    try:
        np.duration_s = int(meta.get("mpris:length") or 0) / 1_000_000
    except (TypeError, ValueError):
        np.duration_s = 0.0
    return one("mpris:trackid") or NO_TRACK, one("xesam:url")


def mpd_uri(url: str) -> str:
    """xesam:url back to the MPD uri the org.capstan.Player API expects."""
    if url.startswith("file://"):
        from urllib.parse import unquote, urlparse

        return unquote(urlparse(url).path)
    return url


class PlayerClient:
    def __init__(self, on_change: Callable[[str], None], bus_name: str | None = None) -> None:
        self.on_change = on_change  # called with "props", "quality", "seeked", "queue", "playlists", "view:<v>", "owner"
        self.bus_name = bus_name or _config.get("CAPSTAN_MPRIS_BUS_NAME") or MPRIS_BUS
        self.np = NowPlaying()
        self.trackid = NO_TRACK
        self.file = ""
        self.pos_base = 0.0
        self.pos_mono = time.monotonic()
        self._bus = None
        self.answered = False   # the last snapshot() got a reply (the service is up)

    # --- connection ---------------------------------------------------------

    def start(self, snapshot: bool = True) -> None:
        from gi.repository import Gio

        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception as exc:
            print(f"capstan-player-ui: no session bus ({exc})", file=sys.stderr)
            return
        sub = self._bus.signal_subscribe
        flags = Gio.DBusSignalFlags.NONE
        sub("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus",
            self.bus_name, flags, lambda *a: self.snapshot() or self.on_change("owner"))
        sub(self.bus_name, IFACE_PROPS, "PropertiesChanged", MPRIS_PATH, None, flags, self._on_props)
        sub(self.bus_name, IFACE_CAPSTAN, "QualityChanged", MPRIS_PATH, None, flags, self._on_quality)
        sub(self.bus_name, IFACE_PLAYER, "Seeked", MPRIS_PATH, None, flags, self._on_seeked)
        sub(self.bus_name, IFACE_CAPSTAN, "ViewRequested", MPRIS_PATH, None, flags, self._on_view)
        sub(self.bus_name, IFACE_CAPSTAN, "QueueChanged", MPRIS_PATH, None, flags, lambda *a: self.on_change("queue"))
        sub(self.bus_name, IFACE_CAPSTAN, "PlaylistsChanged", MPRIS_PATH, None, flags,
            lambda *a: self.on_change("playlists"))
        sub(self.bus_name, IFACE_CAPSTAN, "ScanProgress", MPRIS_PATH, None, flags, self._on_scan)
        sub(self.bus_name, IFACE_CAPSTAN, "LibraryChanged", MPRIS_PATH, None, flags,
            lambda *a: self.on_change("library"))
        if snapshot:
            self.snapshot()


    def _call(self, iface: str, method: str, args=None, reply: str | None = None, timeout: int = 1500):
        if self._bus is None:
            return None
        from gi.repository import Gio, GLib

        try:
            res = self._bus.call_sync(
                self.bus_name, MPRIS_PATH, iface, method, args,
                GLib.VariantType(reply) if reply else None, Gio.DBusCallFlags.NONE, timeout, None,
            )
            return res.unpack() if res is not None else None
        except Exception as exc:
            print(f"capstan-player-ui: {method} failed ({exc})", file=sys.stderr)
            return None

    def _has_owner(self) -> bool:
        if self._bus is None:
            return False
        from gi.repository import Gio, GLib

        try:
            res = self._bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "NameHasOwner", GLib.Variant("(s)", (self.bus_name,)),
                GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 500, None,
            )
            return bool(res.unpack()[0]) if res is not None else False
        except Exception:
            return True

    def snapshot(self) -> None:
        from gi.repository import GLib

        if not self._has_owner():
            # no capstan-player on the bus yet (cold boot: it starts after the player UI's first frame). Keep
            # whatever is shown (the primed last track) instead of blanking it; the owner watch snapshots again.
            self.answered = False
            return
        player = self._call(IFACE_PROPS, "GetAll", GLib.Variant("(s)", (IFACE_PLAYER,)), "(a{sv})")
        capstan = self._call(IFACE_PROPS, "GetAll", GLib.Variant("(s)", (IFACE_CAPSTAN,)), "(a{sv})")
        self.answered = player is not None
        p = dict(player[0]) if player else {}
        a = dict(capstan[0]) if capstan else {}
        self.np = NowPlaying.from_properties(p, a)
        self.trackid, url = apply_metadata(self.np, dict(p.get("Metadata") or {}))
        self.file = mpd_uri(url) or str(a.get("CurrentFile") or "")
        self._set_pos(self.np.position_s)
        # GetAll often omits Position; fetch the paused/playing elapsed time.
        self._fetch_position()

    def _set_pos(self, seconds: float) -> None:
        self.pos_base = max(0.0, float(seconds or 0))
        self.pos_mono = time.monotonic()

    def live_position(self, audio=None) -> float:
        pos = self.pos_base
        playing = self.np.status == "Playing"
        if audio is not None:
            playing = audio.shows_playing(self.np.status, getattr(self.np, "playing", False))
        if playing:
            pos += time.monotonic() - self.pos_mono
        if self.np.duration_s:
            pos = min(pos, self.np.duration_s)
        return max(0.0, pos)

    def _fetch_position(self) -> None:
        from gi.repository import GLib

        res = self._call(IFACE_PROPS, "Get", GLib.Variant("(ss)", (IFACE_PLAYER, "Position")), "(v)")
        if res:
            try:
                self._set_pos(int(res[0]) / 1_000_000)
            except (TypeError, ValueError):
                pass

    # --- signals -------------------------------------------------------------

    def _on_props(self, conn, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            interface, changed, _inv = params.unpack()
        except Exception:
            return
        changed = dict(changed)
        if interface == IFACE_PLAYER:
            if "Metadata" in changed:
                self.trackid, url = apply_metadata(self.np, dict(changed.pop("Metadata") or {}))
                self.file = mpd_uri(url)
            self.np.apply_changed(interface, changed)
            self.np.playing = self.np.status == "Playing"
            self._fetch_position()
        else:
            self.np.apply_changed(interface, changed)
        self.on_change("props")

    def _on_quality(self, conn, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            self.np.apply_changed(IFACE_CAPSTAN, dict(params.unpack()[0]))
        except Exception:
            return
        self.on_change("quality")

    def _on_seeked(self, conn, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            self._set_pos(int(params.unpack()[0]) / 1_000_000)
        except Exception:
            return
        self.on_change("seeked")

    def _on_scan(self, conn, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            done, total, running = params.unpack()
        except Exception:
            return
        self.scan = (int(done), int(total), bool(running))
        self.on_change(f"scan:{int(done)}:{int(total)}:{int(bool(running))}")

    def rescan(self, on_reply: Callable[[str], None] | None = None) -> None:
        """Pull-to-refresh: ask capstan-player for a background scan. Async
        (Gio call with a callback): the UI thread never waits on it."""
        if self._bus is None:
            if on_reply:
                on_reply("error: player service is not running")
            return
        from gi.repository import Gio, GLib

        def done(bus, res, *_a):  # noqa: ANN001
            try:
                out = str(bus.call_finish(res).unpack()[0])
            except Exception as exc:
                out = f"error: {exc}"
            if on_reply:
                on_reply(out)

        self._bus.call(self.bus_name, MPRIS_PATH, IFACE_CAPSTAN, "Rescan", None,
                       GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 3000, None, done)

    def scan_state(self) -> dict[str, Any]:
        return self._json("GetScanState", None, {"running": False})

    def _on_view(self, conn, sender, path, iface, signal, params) -> None:  # noqa: ANN001
        try:
            view = str(params.unpack()[0])
        except Exception:
            return
        self.on_change(f"view:{view}")

    # --- controller API (see gestures.Controller) ------------------------------

    def play_pause(self) -> None:
        """MPRIS PlayPause. capstan-player checks audio.json before starting playback and never sets volume or mute."""
        self._call(IFACE_PLAYER, "PlayPause")

    def next(self) -> None:
        self._call(IFACE_PLAYER, "Next")

    def previous(self) -> None:
        self._call(IFACE_PLAYER, "Previous")

    def set_position(self, seconds: float) -> None:
        from gi.repository import GLib

        us = int(max(0.0, seconds) * 1_000_000)
        self._call(IFACE_PLAYER, "SetPosition", GLib.Variant("(ox)", (self.trackid or NO_TRACK, us)))
        self._set_pos(seconds)

    def _json(self, method: str, args=None, default=None, timeout: int = 1500, retries: int = 0):
        res = self._call(IFACE_CAPSTAN, method, args, "(s)", timeout=timeout)
        if not res:
            return default
        try:
            data = json.loads(res[0])
        except (TypeError, ValueError):
            return default
        if isinstance(data, dict) and data.get("error"):
            err = str(data.get("error") or "")
            if retries > 0 and "MPD connection closed" in err:
                return self._json(method, args, default, timeout=timeout, retries=retries - 1)
            print(f"capstan-player-ui: {method}: {data['error']}", file=sys.stderr)
            return default
        return data

    def _str(self, method: str, args, timeout: int = 5000) -> str:
        res = self._call(IFACE_CAPSTAN, method, args, "(s)", timeout=timeout)
        return str(res[0]) if res else "error: player service is not running"

    def get_queue(self) -> dict[str, Any]:
        return self._json("GetQueue", None, {"current": -1, "tracks": []})

    def play_queue_position(self, pos: int) -> str:
        from gi.repository import GLib

        return self._str("PlayQueuePosition", GLib.Variant("(u)", (max(0, int(pos)),)))

    def remove_queue_position(self, pos: int) -> str:
        from gi.repository import GLib

        return self._str("RemoveQueuePosition", GLib.Variant("(u)", (max(0, int(pos)),)))

    def clear_queue(self) -> str:
        return self._str("ClearQueue", None)

    def enqueue(self, uri: str, where: str) -> str:
        from gi.repository import GLib

        return self._str("Enqueue", GLib.Variant("(ss)", (uri or "", where)))

    def list_playlists(self) -> list[str]:
        return list(self._json("ListPlaylists", None, []) or [])

    def add_to_playlist(self, name: str, uri: str) -> str:
        from gi.repository import GLib

        return self._str("AddToPlaylist", GLib.Variant("(ss)", (name, uri or "")))

    def new_playlist(self, name: str, uri: str) -> str:
        from gi.repository import GLib

        return self._str("NewPlaylist", GLib.Variant("(ss)", (name, uri or "")))

    def is_favorite(self, uri: str) -> bool:
        from gi.repository import GLib

        res = self._call(IFACE_CAPSTAN, "IsFavorite", GLib.Variant("(s)", (uri or "",)), "(b)")
        return bool(res and res[0])

    def toggle_favorite(self, uri: str) -> bool | None:
        from gi.repository import GLib

        data = self._json("ToggleFavorite", GLib.Variant("(s)", (uri or "",)), None)
        return None if data is None else bool(data.get("favorite"))

    def album_tracks(self) -> dict[str, Any]:
        return self._json("GetAlbumTracks", None, {"tracks": [], "current": ""})

    # --- library view ---------------------------------------------------------

    def library_albums(self) -> dict[str, Any]:
        # "unavailable" marks the fallback so the library can say it is not ready (not "empty")
        return self._json("GetLibraryAlbums", None, {"sort": "artist", "albums": [], "unavailable": True},
                          timeout=5000)

    def library_artists(self) -> dict[str, Any]:
        # same fallback marker as the albums: a busy or absent service is not an empty library
        return self._json("GetLibraryArtists", None, {"artists": [], "unavailable": True}, timeout=5000)

    def library_tracks(self) -> dict[str, Any]:
        """Slim track list for search (older services without it: no track hits)."""
        return self._json("GetLibraryTracks", None, {"tracks": []}, timeout=5000)

    def artist(self, name: str) -> dict[str, Any]:
        from gi.repository import GLib

        from .notes import load_bio

        data = self._json("GetArtist", GLib.Variant("(s)", (name,)), {"name": name, "albums": [], "top": []},
                          timeout=5000)
        data["bio"] = load_bio(name)  # curated notes ship with the UI
        return data

    def album(self, artist: str, title: str) -> dict[str, Any]:
        from gi.repository import GLib

        from .notes import load_album

        data = self._json("GetAlbum", GLib.Variant("(ss)", (artist, title)), {}, timeout=5000) or {}
        if data:
            data["notes"] = load_album(artist, title)
        return data

    def playlists(self) -> list[dict[str, Any]]:
        return list(self._json("GetPlaylists", None, [], timeout=5000, retries=1) or [])

    def playlist(self, name: str) -> dict[str, Any]:
        from gi.repository import GLib

        return self._json("GetPlaylist", GLib.Variant("(s)", (name,)), {"name": name, "tracks": []}, timeout=5000)

    def play_album(self, artist: str, title: str, start_file: str = "", shuffle: bool = False) -> str:
        from gi.repository import GLib

        return self._str("PlayAlbum", GLib.Variant("(sssb)", (artist, title, start_file or "", bool(shuffle))))

    def play_playlist(self, name: str, index: int = 0, shuffle: bool = False) -> str:
        from gi.repository import GLib

        return self._str("PlayPlaylist", GLib.Variant("(sub)", (name, max(0, int(index)), bool(shuffle))))


def subscribe_view_requested(on_view: Callable[[str], None], bus_name: str | None = None):
    """Listen for org.capstan.Player ViewRequested before the window exists.

    A view requested while the UI is still starting is stashed by the
    caller so it is not lost between name ownership and client.start().
    Returns the bus connection, or None if the session bus is missing.
    """
    from gi.repository import Gio

    name = bus_name or _config.get("CAPSTAN_MPRIS_BUS_NAME") or MPRIS_BUS
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception as exc:
        print(f"capstan-player-ui: no session bus ({exc})", file=sys.stderr)
        return None

    def handler(_conn, _sender, _path, _iface, _signal, params) -> None:  # noqa: ANN001
        try:
            view = str(params.unpack()[0])
        except Exception:
            return
        on_view(view)

    bus.signal_subscribe(
        name, IFACE_CAPSTAN, "ViewRequested", MPRIS_PATH, None,
        Gio.DBusSignalFlags.NONE, handler,
    )
    return bus


def play_pause(bus_name: str | None = None, client: PlayerClient | None = None) -> None:
    """Call org.mpris.MediaPlayer2.Player.PlayPause on org.mpris.MediaPlayer2.capstan.

    capstan-player's transport already reads /run/capstan/audio.json before
    starting playback (can_play) and never sets volume or mute. This helper
    only issues PlayPause; it does not talk to MPD or the mixer.
    """
    if client is not None:
        client.play_pause()
        return
    c = PlayerClient(lambda *_: None, bus_name=bus_name)
    from gi.repository import Gio

    try:
        c._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception as exc:
        print(f"capstan-widgets: no session bus for PlayPause ({exc})", file=sys.stderr)
        return
    c.play_pause()
