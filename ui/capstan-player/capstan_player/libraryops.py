"""Library view data for capstan-player-ui, from the capstan library DB.

Runs inside capstan-player: the UI asks over org.capstan.Player and gets
JSON. Albums, artists, artist pages and album pages come from the SQLite
index (capstan_library); stored playlists come from MPD (they are MPD's).
Paths in the DB are absolute; MPD wants URIs relative to its
music_directory, so every track carries both "path" and "file" (the MPD
URI, "" when the file is outside the MPD music directory). A track is
"playable" only when the slim MPD can decode it and MPD can reach it.

Playing replaces the queue with the album or playlist (playable tracks
only, never an unsupported file) and starts at the tapped track.
"""
from __future__ import annotations

import os
import random
from pathlib import Path
from typing import Any, Callable

from capstan_library.browser import (
    ALBUM_GRID_SORT,
    SORT_ARTIST,
    IndexBrowser,
    fmt_duration,
    sort_albums,
    sort_letter,
    sort_name,
)
from capstan_library.formats import is_playable
from capstan_library.thumbs import thumb_path

from . import queueops
from .queueops import FAVORITES, OpError

ART_SIZE = 256
MOSAIC = 4


def to_uri(path: str, music_dir: str | None) -> str:
    """Absolute DB path -> MPD URI ('' if not under the MPD music directory)."""
    if not path:
        return ""
    if not os.path.isabs(path):
        return path
    if not music_dir:
        return ""
    try:
        rel = os.path.relpath(path, music_dir)
    except ValueError:
        return ""
    return "" if rel.startswith("..") else rel.replace(os.sep, "/")


def art_for(idx, art_hash: str | None, size: int = ART_SIZE) -> str:
    if not art_hash:
        return ""
    return thumb_path(art_hash, size=size, cache=idx.art_cache) or ""


def _track(t: dict[str, Any], music_dir: str | None) -> dict[str, Any]:
    uri = to_uri(t.get("path") or "", music_dir)
    return {
        "title": t.get("title") or Path(t.get("path") or "").stem,
        "artist": t.get("artist") or "",
        "album": t.get("album") or "",
        "track_no": int(t.get("track_no") or 0),
        "duration_s": float(t.get("duration_s") or 0),
        "path": t.get("path") or "",
        "file": uri,
        "playable": bool(uri) and is_playable(t.get("path") or ""),
    }


def _album(idx, a: dict[str, Any]) -> dict[str, Any]:
    return {
        "artist": a.get("artist") or "",
        "title": a.get("title") or "",
        "year": a.get("year") or "",
        "tracks": int(a.get("tracks") or 0),
        "art": art_for(idx, a.get("art_hash")),
    }


def library_albums(idx, sort: str = ALBUM_GRID_SORT) -> dict[str, Any]:
    """Album grid: title, then artist (or artist, then year, then title).
    A leading "The " is ignored. The UI re-sorts with the same keys."""
    return {"sort": sort, "albums": sort_albums((_album(idx, a) for a in idx.list_albums(sort=sort)), sort)}


def library_artists(idx) -> dict[str, Any]:
    """Artists that have albums (album artist), A to Z, each with its covers."""
    by: dict[str, dict[str, Any]] = {}
    for a in idx.list_albums(sort="artist"):
        name = a.get("artist") or ""
        if not name:
            continue
        rec = by.setdefault(name.casefold(), {"name": name, "albums": [], "letter": sort_letter(name)})
        rec["albums"].append(_album(idx, a))
    for rec in by.values():
        rec["albums"] = sort_albums(rec["albums"], SORT_ARTIST)  # same artist: year, then title
    artists = sorted(by.values(), key=lambda r: (r["letter"] == "#", sort_name(r["name"])))
    return {"artists": artists}


def library_tracks(idx, music_dir: str | None = None) -> dict[str, Any]:
    """Every indexed track, slim, for search in the UI (title, artist, album,
    album artist). Read-only; nothing here plays."""
    out = []
    rows = idx.conn.execute(
        "SELECT path, title, artist, albumartist, album, track_no, duration FROM tracks"
        " ORDER BY albumartist COLLATE NOCASE, album COLLATE NOCASE, disc_no, track_no, path"
    ).fetchall()
    for r in rows:
        path = r["path"] or ""
        out.append({
            "title": r["title"] or Path(path).stem,
            "artist": r["artist"] or r["albumartist"] or "",
            "album_artist": r["albumartist"] or r["artist"] or "",
            "album": r["album"] or "",
            "track_no": int(r["track_no"] or 0),
            "duration_s": float(r["duration"] or 0),
            "path": path,
            "file": to_uri(path, music_dir),
        })
    return {"tracks": out}


def _plays(idx, music_dir: str | None) -> dict[str, dict[str, Any]]:
    """Play counts keyed by absolute path (the service records MPD URIs)."""
    plays = dict(idx.plays_map())
    if music_dir:
        for k, v in list(plays.items()):
            if not os.path.isabs(k):
                ab = str(Path(music_dir) / k)
                old = plays.get(ab)
                if old is None or old["play_count"] < v["play_count"]:
                    plays[ab] = v
    return plays


def artist_page(idx, name: str, music_dir: str | None, notes: Callable[[str, str], dict] | None) -> dict[str, Any]:
    albums = [_album(idx, a) for a in idx.list_albums(sort="artist", artist=name)]
    browser = IndexBrowser(idx, notes)
    top = []
    for r in browser.top5(name, plays=_plays(idx, music_dir)):
        t = _track(r["track"], music_dir)
        t.update(album=r["album"], why=r["why"], plays=r["plays"], duration=fmt_duration(t["duration_s"]))
        top.append(t)
    return {"name": name, "albums": albums, "top": top}


def album_page(idx, artist: str, title: str, music_dir: str | None) -> dict[str, Any]:
    al = next((a for a in idx.list_albums(sort="artist", artist=artist or None)
               if (a.get("title") or "").casefold() == (title or "").casefold()), None)
    if al is None:
        raise OpError("album not in the library")
    tracks = [_track(t, music_dir) for t in idx.list_tracks(artist=al["artist"] or None, album=al["title"])]
    rec = _album(idx, al)
    rec["tracks_list"] = tracks
    return rec


def _db_track(idx, uri: str, music_dir: str | None) -> dict[str, Any] | None:
    path = queueops.resolve_path(uri, music_dir)
    return idx.track_by_path(path) if (idx is not None and path) else None


def playlists(client, idx, music_dir: str | None) -> list[dict[str, Any]]:
    """User playlists only (MPD stored playlists, Favorites first). No smart lists."""
    out = []
    for name in queueops.list_playlists(client):
        files = queueops.playlist_files(client, name)
        arts: list[str] = []
        for uri in files:
            rec = _db_track(idx, uri, music_dir)
            a = art_for(idx, rec.get("art_hash")) if rec else ""
            if a and a not in arts:
                arts.append(a)
            if len(arts) >= MOSAIC:
                break
        out.append({"name": name, "count": len(files), "arts": arts, "favorites": name == FAVORITES})
    return out


def playlist_page(client, idx, name: str, music_dir: str | None) -> dict[str, Any]:
    if name not in queueops.list_playlists(client):
        raise OpError(f"no playlist named {name}")
    try:
        blocks = client.command_blocks("listplaylistinfo", name)
    except Exception:
        blocks = [{"file": f} for f in queueops.playlist_files(client, name)]
    tracks, arts = [], []
    for b in blocks:
        item = queueops.track_item(b)
        rec = _db_track(idx, item["file"], music_dir)
        if rec:
            item["title"] = b.get("title") or rec.get("title") or item["title"]
            item["artist"] = item["artist"] or rec.get("albumartist") or rec.get("artist") or ""
            item["album"] = item["album"] or rec.get("album") or ""
            item["duration_s"] = item["duration_s"] or float(rec.get("duration") or 0)
            item["art"] = art_for(idx, rec.get("art_hash"))
        else:
            item["art"] = ""
        if item["art"] and item["art"] not in arts and len(arts) < MOSAIC:
            arts.append(item["art"])
        item.pop("pos", None)
        item.pop("id", None)
        tracks.append(item)
    return {"name": name, "count": len(tracks), "arts": arts, "tracks": tracks}


def play_list(client, items: list[dict[str, Any]], start: int = 0, shuffle: bool = False,
              rng: random.Random | None = None) -> str:
    """Replace the queue with the playable items and play from `start`.

    Unsupported files are skipped (never sent to MPD). Tapping an
    unsupported track is refused. Shuffle orders a copy; MPD's random
    mode is left alone.
    """
    if not items:
        raise OpError("nothing to play")
    if 0 <= start < len(items) and not items[start].get("playable"):
        raise OpError("unsupported format on this player")
    order = list(range(len(items)))
    if shuffle:
        (rng or random).shuffle(order)
        start_pos = 0
    else:
        start_pos = None
    queue: list[str] = []
    for i in order:
        it = items[i]
        if not (it.get("playable") and it.get("file")):
            continue
        if start_pos is None and i == max(0, start):
            start_pos = len(queue)
        queue.append(it["file"])
    if not queue:
        raise OpError("unsupported format on this player")
    client.command("clear")
    for uri in queue:
        client.command("add", uri)
    client.command("play", str(start_pos or 0))
    return "ok"
