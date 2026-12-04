"""Queue, stored-playlist, favorites, album and lyrics operations.

These run inside capstan-player (the only MPD client that changes state), so
the full-screen UI never talks to MPD directly. Each function takes a
connected `mpdclient.MPDClient`-like object (anything with `command`,
`command_map`, and `command_blocks`). Nothing here opens ALSA or writes
music files. Favorites are the stored MPD playlist named "Favorites".
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from capstan_library.formats import is_playable

from . import mpdclient
from capstan_ui import config as _config

FAVORITES = "Favorites"
MAX_PLAYLIST_NAME = 64
ENQUEUE_WHERE = ("next", "end")


class OpError(Exception):
    """A queue/playlist request that cannot be done (bad name, no track)."""


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(str(v).split("/")[0])
    except (TypeError, ValueError):
        return default


def _duration(block: dict[str, str]) -> float:
    if block.get("duration"):
        return _float(block["duration"])
    return _float(block.get("time"))


def track_item(block: dict[str, str]) -> dict[str, Any]:
    """Normalise one MPD song block (lowercased keys) for the UI."""
    return {
        "file": block.get("file", ""),
        "title": block.get("title", "") or Path(block.get("file", "")).stem,
        "artist": block.get("artist") or block.get("albumartist") or "",
        "album": block.get("album", ""),
        "track_no": _int(block.get("track"), 0),
        "disc_no": _int(block.get("disc"), 0),
        "duration_s": _duration(block),
        "pos": _int(block.get("pos"), -1),
        "id": _int(block.get("id"), -1),
        "playable": is_playable(block.get("file", "")),
    }


def require_playable(uri: str) -> str:
    if not is_playable(uri):
        raise OpError("unsupported format on this player")
    return uri


def current_file(client) -> str:
    return client.command_map("currentsong").get("file", "")


def get_queue(client) -> dict[str, Any]:
    """The whole play queue plus the current position (-1 if none)."""
    status = client.command_map("status")
    current = _int(status.get("song"), -1) if "song" in status else -1
    tracks = [track_item(b) for b in client.command_blocks("playlistinfo")]
    for i, t in enumerate(tracks):
        if t["pos"] < 0:
            t["pos"] = i
    return {"current": current, "tracks": tracks}


def play_position(client, pos: int) -> None:
    if pos < 0:
        raise OpError("bad queue position")
    q = get_queue(client)
    if pos < len(q["tracks"]) and not q["tracks"][pos]["playable"]:
        raise OpError("unsupported format on this player")
    client.command("play", str(int(pos)))


def remove_position(client, pos: int) -> None:
    if pos < 0:
        raise OpError("bad queue position")
    client.command("delete", str(int(pos)))


def clear_queue(client) -> None:
    client.command("clear")


def enqueue(client, uri: str, where: str = "end") -> str:
    """Add a track to the queue. 'next' inserts right after the current track."""
    uri = uri or current_file(client)
    if not uri:
        raise OpError("no track")
    require_playable(uri)
    where = (where or "end").strip().lower()
    if where not in ENQUEUE_WHERE:
        raise OpError(f"unknown position {where!r}")
    if where == "next":
        status = client.command_map("status")
        if "song" in status:
            # MPD 0.23+: "+0" is right after the current song.
            client.command("addid", uri, "+0")
            return "ok"
    client.command("add", uri)
    return "ok"


def valid_playlist_name(name: str) -> str:
    n = re.sub(r"\s+", " ", (name or "").strip())
    if not n:
        raise OpError("playlist name is empty")
    if len(n) > MAX_PLAYLIST_NAME:
        raise OpError("playlist name is too long")
    if any(c in n for c in "/\\\n\r\t") or n.startswith("."):
        raise OpError("playlist name has a character that is not allowed")
    return n


def list_playlists(client) -> list[str]:
    names = [b.get("playlist", "") for b in client.command_blocks("listplaylists", start_key="playlist")]
    names = [n for n in names if n]
    # Favorites first, the rest A to Z.
    rest = sorted((n for n in names if n != FAVORITES), key=str.casefold)
    return ([FAVORITES] if FAVORITES in names else []) + rest


def playlist_files(client, name: str) -> list[str]:
    # Ask listplaylists first so a missing name (often Favorites, before it
    # has ever been created) does not make MPD log "No such playlist".
    if name not in list_playlists(client):
        return []
    try:
        lines = client.command("listplaylist", name)
    except mpdclient.MPDError as exc:
        if "No such playlist" in str(exc) or "50@" in str(exc):
            return []
        raise
    return [ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("file:")]


def add_to_playlist(client, name: str, uri: str = "", create: bool = False) -> str:
    """Append a track to a stored playlist. create=True also allows a new name."""
    name = valid_playlist_name(name)
    uri = uri or current_file(client)
    if not uri:
        raise OpError("no track")
    require_playable(uri)
    if create and name in list_playlists(client):
        raise OpError("a playlist with that name already exists")
    if not create and name != FAVORITES and name not in list_playlists(client):
        raise OpError("no such playlist")
    client.command("playlistadd", name, uri)
    return "ok"


def is_favorite(client, uri: str = "") -> bool:
    uri = uri or current_file(client)
    return bool(uri) and uri in playlist_files(client, FAVORITES)


def toggle_favorite(client, uri: str = "") -> bool:
    """Add to or remove from the Favorites playlist. Returns the new state."""
    uri = uri or current_file(client)
    if not uri:
        raise OpError("no track")
    files = playlist_files(client, FAVORITES)
    if uri not in files:
        require_playable(uri)
    if uri in files:
        # Remove from the end so earlier positions stay valid.
        for pos in sorted((i for i, f in enumerate(files) if f == uri), reverse=True):
            client.command("playlistdelete", FAVORITES, str(pos))
        return False
    client.command("playlistadd", FAVORITES, uri)
    return True


def album_tracks(client) -> dict[str, Any]:
    """Tracks of the current track's album, from MPD's database, in disc/track order."""
    song = client.command_map("currentsong")
    album = song.get("album", "")
    cur = song.get("file", "")
    if not album:
        return {"album": "", "artist": "", "current": cur, "tracks": []}
    artist = song.get("albumartist") or song.get("artist") or ""
    blocks = client.command_blocks("find", "album", album)
    tracks = [track_item(b) for b in blocks]
    if artist:
        same = [t for t, b in zip(tracks, blocks)
                if (b.get("albumartist") or b.get("artist") or "") == artist]
        tracks = same or tracks
    tracks.sort(key=lambda t: (t["disc_no"], t["track_no"], t["file"]))
    return {"album": album, "artist": artist, "current": cur, "tracks": tracks}


# --- lyrics -----------------------------------------------------------------

_LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def parse_lyrics(text: str) -> dict[str, Any]:
    """Parse LRC ([mm:ss.xx] lines) or plain text. Never invents lines."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    timed: list[tuple[float, str]] = []
    plain: list[str] = []
    for raw in text.split("\n"):
        stamps = list(_LRC_TIME.finditer(raw))
        if stamps:
            body = _LRC_TIME.sub("", raw).strip()
            for m in stamps:
                frac = m.group(3) or "0"
                t = int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / (10 ** len(frac))
                timed.append((t, body))
            continue
        if re.match(r"^\[[a-zA-Z]+:.*\]$", raw.strip()):
            continue  # [ar:...] [ti:...] header tags
        plain.append(raw.strip())
    if timed:
        timed.sort(key=lambda x: x[0])
        return {"synced": True, "lines": [{"t": t, "text": s} for t, s in timed]}
    while plain and not plain[0]:
        plain.pop(0)
    while plain and not plain[-1]:
        plain.pop()
    return {"synced": False, "lines": [{"t": None, "text": s} for s in plain]}


def mpd_music_dir(conf: str | None = None) -> str:
    path = Path(conf or os.path.expanduser("~/.config/mpd/mpd.conf"))
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r'\s*music_directory\s+"([^"]+)"', line)
            if m:
                return os.path.expanduser(m.group(1))
    except OSError:
        pass
    return ""


def resolve_path(uri: str, music_dir: str | None = None) -> str:
    if not uri:
        return ""
    if uri.startswith("file://"):
        from urllib.parse import unquote, urlparse

        uri = unquote(urlparse(uri).path)
    if os.path.isabs(uri):
        return uri
    base = music_dir or _config.get("CAPSTAN_MUSIC_DIR") or mpd_music_dir()
    return str(Path(base) / uri) if base else ""


def lyrics_for(client, music_dir: str | None = None) -> dict[str, Any]:
    """Lyrics for the current track: embedded tag (MPD readcomments), then a .lrc/.txt sidecar."""
    uri = current_file(client)
    out = {"file": uri, "synced": False, "lines": [], "source": ""}
    if not uri:
        return out
    try:
        comments = client.command_map("readcomments", uri)
    except mpdclient.MPDError:
        comments = {}
    for key in ("lyrics", "unsyncedlyrics", "syncedlyrics"):
        if comments.get(key):
            out.update(parse_lyrics(comments[key].replace("\\n", "\n")))
            out["source"] = "tag"
            return out
    path = resolve_path(uri, music_dir)
    if path:
        stem = Path(path).with_suffix("")
        for ext in (".lrc", ".txt"):
            side = Path(str(stem) + ext)
            try:
                if side.is_file() and side.stat().st_size < 256 * 1024:
                    out.update(parse_lyrics(side.read_text(encoding="utf-8", errors="replace")))
                    out["source"] = ext[1:]
                    return out
            except OSError:
                continue
    return out
