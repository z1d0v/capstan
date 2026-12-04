"""SQLite library index owned by capstan-player.

The player is the only writer. Library roots are read-only. After every
scan the module atomically writes stats.json for the widgets to read.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

from . import probe
from .art import pick_picture, embedded_pictures, folder_cover, sniff_mime
from .paths import (
    DEFAULT_ART_CACHE,
    DEFAULT_DB,
    DEFAULT_STATS,
    atomic_write_text,
    ensure_dir,
    existing_roots,
    refuse_write,
)
from .thumbs import ensure_thumbs, thumb_path
from capstan_ui import config as _config

SCHEMA_VERSION = 3
PROGRESS_EVERY = 25   # files between scan progress callbacks
STATS_VERSION = 1

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS artists (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE,
    sort_name TEXT,
    album_count INTEGER NOT NULL DEFAULT 0,
    track_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE(name)
);

CREATE TABLE IF NOT EXISTS albums (
    id INTEGER PRIMARY KEY,
    artist_id INTEGER REFERENCES artists(id),
    album_artist TEXT COLLATE NOCASE,
    title TEXT NOT NULL COLLATE NOCASE,
    year TEXT,
    path TEXT,
    art_hash TEXT,
    track_count INTEGER NOT NULL DEFAULT 0,
    added_at INTEGER,
    UNIQUE(album_artist, title, path)
);

CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    size INTEGER,
    mtime INTEGER,
    title TEXT,
    artist TEXT,
    album TEXT,
    albumartist TEXT,
    artist_id INTEGER REFERENCES artists(id),
    album_id INTEGER REFERENCES albums(id),
    track_no INTEGER,
    disc_no INTEGER,
    sample_rate INTEGER,
    bit_depth INTEGER,
    format TEXT,
    duration REAL,
    channels INTEGER,
    quality TEXT,
    art_hash TEXT,
    added_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album_id);
CREATE INDEX IF NOT EXISTS idx_tracks_artist ON tracks(artist_id);
CREATE INDEX IF NOT EXISTS idx_tracks_mtime ON tracks(mtime);
CREATE INDEX IF NOT EXISTS idx_tracks_art ON tracks(art_hash);
CREATE INDEX IF NOT EXISTS idx_albums_added ON albums(added_at);

CREATE TABLE IF NOT EXISTS plays (
    path TEXT PRIMARY KEY,
    play_count INTEGER NOT NULL DEFAULT 0,
    last_played INTEGER
);

CREATE TABLE IF NOT EXISTS favorites (
    path TEXT PRIMARY KEY,
    added_at INTEGER
);
"""


def _connect(db_path: str) -> sqlite3.Connection:
    refuse_write(db_path, "library index")
    ensure_dir(Path(db_path).parent, "library data")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _schema_current(conn: sqlite3.Connection) -> bool:
    """True when the schema is already at SCHEMA_VERSION (read-only check)."""
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
        if not row or int(row[0]) < SCHEMA_VERSION:
            return False
        meta = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.Error:
        return False
    return bool(meta) and str(meta[0]) == str(SCHEMA_VERSION)


def _init_schema(conn: sqlite3.Connection) -> None:
    # Every D-Bus library read opens its own LibraryIndex. Writing here on
    # each open made a plain read wait for the write lock: while a scan held
    # it (new music being copied in), GetLibraryAlbums/Artists blocked the
    # service loop for sqlite's 5 s busy timeout and then failed with
    # "database is locked", which the UI showed as an empty or not-ready
    # library. With the schema current, opening is read-only (WAL readers
    # never wait for the writer).
    if _schema_current(conn):
        return
    conn.executescript(SCHEMA)
    row = conn.execute("PRAGMA user_version").fetchone()
    ver = int(row[0]) if row else 0
    if ver < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


class LibraryIndex:
    """Writable library index. Opened by the player only."""

    def __init__(
        self,
        db_path: str | None = None,
        stats_path: str | None = None,
        art_cache: str | None = None,
        roots: Iterable[str] | None = None,
    ) -> None:
        self.db_path = db_path or _config.get("CAPSTAN_LIBRARY_DB") or DEFAULT_DB
        self.stats_path = stats_path or _config.get("CAPSTAN_STATS") or DEFAULT_STATS
        self.art_cache = art_cache or _config.get("CAPSTAN_ART_CACHE") or DEFAULT_ART_CACHE
        self._roots = list(roots) if roots is not None else None
        refuse_write(self.db_path, "library index")
        refuse_write(self.stats_path, "stats.json")
        self.conn = _connect(self.db_path)
        _init_schema(self.conn)

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def __enter__(self) -> "LibraryIndex":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def roots(self) -> list[str]:
        if self._roots is not None:
            return existing_roots(self._roots)
        return existing_roots()

    def _known_tracks(self) -> dict[str, tuple]:
        """path -> (size, mtime, id, added_at, art_hash) for every indexed track."""
        return {
            row["path"]: (row["size"], row["mtime"], row["id"], row["added_at"], row["art_hash"])
            for row in self.conn.execute(
                "SELECT id, path, size, mtime, added_at, art_hash FROM tracks"
            )
        }

    def _paths_to_reprobe(self) -> set[str]:
        """Tracks a newer header prober must re-read even though the file is unchanged."""
        if self._meta_get("probe_version") == str(probe.VERSION):
            return set()
        return {
            row["path"]
            for row in self.conn.execute(
                # probe v4 reads track/disc numbers (and DSF tags): every
                # track indexed before it has none, so re-read them once
                "SELECT path FROM tracks WHERE track_no IS NULL OR quality IS NULL OR quality = 'unknown' "
                "OR format = 'ALAC' OR format IN ('M4A', 'APE', 'FLAC') AND (sample_rate IS NULL OR bit_depth IS NULL)"
            )
        }

    def scan(
        self,
        roots: Iterable[str] | None = None,
        progress: Callable[[int, int, int], None] | None = None,
        publish: Callable[[dict[str, Any]], None] | None = None,
        publish_every_s: float = 3.0,
    ) -> dict[str, Any]:
        """Incremental rescan. Probes only new or changed files.

        progress(done, total, changed) is called every PROGRESS_EVERY files and
        at the end. publish(stats) runs after a partial commit (aggregates
        rebuilt, stats.json written) at most every publish_every_s while new or
        changed tracks were found, so a pull-to-refresh shows new albums while
        the scan is still running. Both default to None (unchanged behaviour).
        Writes only the index, stats.json and the art cache (all under the
        user's data/cache dirs); the music roots are only read."""
        t0 = time.perf_counter()
        roots_list = existing_roots(roots) if roots is not None else self.roots()
        if not roots_list:
            result = self._empty_result(int((time.perf_counter() - t0) * 1000), roots_list)
            self.write_stats(result)
            return result

        conn = self.conn
        existing = self._known_tracks()
        # A newer header prober re-reads the tracks the old one could not
        # classify (and the containers whose parsing changed), even when the
        # files themselves did not change.
        reprobe = self._paths_to_reprobe()
        hits = misses = 0
        seen: set[str] = set()
        now = int(time.time())
        # art hash -> already generated this scan
        hashed: set[str] = set()

        self.clear_missing_art()
        # Re-read hashes in case clear_missing_art nulled stale ones.
        existing = self._known_tracks()

        files = probe.walk_audio(roots_list)
        total = len(files)
        last_pub = time.monotonic()
        pending = 0
        if progress is not None:
            progress(0, total, 0)
        for n, (path, st) in enumerate(files, 1):
            if progress is not None and n % PROGRESS_EVERY == 0:
                progress(n, total, misses)
            if publish is not None and pending and time.monotonic() - last_pub >= publish_every_s:
                self._rebuild_aggregates(now)
                self.conn.commit()
                publish(self.write_partial_stats(now, t0, roots_list, hits, misses))
                last_pub, pending = time.monotonic(), 0
            seen.add(path)
            prev = existing.get(path)
            size, mtime = int(st.st_size), int(st.st_mtime)
            if prev and prev[0] == size and prev[1] == mtime and path not in reprobe:
                if prev[4]:
                    hits += 1
                    hashed.add(prev[4])
                    continue
                # Unchanged file but no art last time: retry extraction
                # (folder images and previously-missed embedded tags) without
                # re-probing the audio header.
                rec = self._art_rec(path)
                art = self._art_for(path, rec)
                if art.get("art_hash"):
                    hashed.add(art["art_hash"])
                    self._set_art_hash(path, art["art_hash"])
                hits += 1
                continue
            rec = self._probe_track(path, st, roots_list)
            art = self._art_for(path, rec)
            if art.get("art_hash"):
                hashed.add(art["art_hash"])
            added_at = prev[3] if prev else now
            self._upsert_track(rec, art_hash=art.get("art_hash"), added_at=added_at)
            misses += 1
            pending += 1

        stale = [p for p in existing if p not in seen]
        if stale:
            conn.executemany("DELETE FROM tracks WHERE path = ?", [(p,) for p in stale])

        self._rebuild_aggregates(now)
        self._meta_set("probe_version", str(probe.VERSION))
        conn.commit()

        result = self.build_stats(
            generated_at=now,
            scan_ms=int((time.perf_counter() - t0) * 1000),
            roots=roots_list,
            cache_hits=hits,
            cache_misses=misses,
            removed=len(stale),
        )
        self.write_stats(result)
        if progress is not None:
            progress(total, total, misses)
        return result

    def write_partial_stats(self, now: int, t0: float, roots_list: list[str], hits: int, misses: int) -> dict[str, Any]:
        """stats.json mid-scan (removed tracks are only dropped at the end)."""
        result = self.build_stats(
            generated_at=now,
            scan_ms=int((time.perf_counter() - t0) * 1000),
            roots=roots_list,
            cache_hits=hits,
            cache_misses=misses,
            removed=0,
        )
        self.write_stats(result)
        return result

    def _meta_get(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def _meta_set(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))

    def unknown_report(self) -> dict[str, Any]:
        """Read-only: why each 'unknown' track is unknown (re-reads headers only)."""
        rows = list(self.conn.execute("SELECT path, format FROM tracks WHERE quality IS NULL OR quality = 'unknown'"))
        items = []
        by_reason: dict[str, int] = defaultdict(int)
        by_ext: dict[str, int] = defaultdict(int)
        for row in rows:
            path = row["path"]
            ext = os.path.splitext(path)[1].lower()
            rec = probe.probe_file(path, ext) if os.path.exists(path) else {"source": "unreadable"}
            reason = probe.unknown_reason(path, rec) if os.path.exists(path) else "missing on disk"
            now = probe.quality_of(rec) if os.path.exists(path) else "unknown"
            items.append({"path": path, "format": row["format"], "ext": ext, "reason": reason or f"now {now}",
                          "rate": rec.get("rate"), "bit_depth": rec.get("bit_depth"), "quality_now": now})
            by_reason[reason or f"fixed by probe v{probe.VERSION}: {now}"] += 1
            by_ext[ext] += 1
        return {"unknown": len(rows), "by_reason": dict(by_reason), "by_ext": dict(by_ext), "tracks": items}

    def _probe_track(self, path: str, st: os.stat_result, roots: list[str]) -> dict[str, Any]:
        ext = os.path.splitext(path)[1].lower()
        rec = probe.probe_file(path, ext)
        rec["size"] = int(st.st_size)
        rec["mtime"] = int(st.st_mtime)
        rec["quality"] = probe.quality_of(rec)
        probe.fallback_album_artist(path, rec, roots)
        rec["path"] = path
        return rec

    def clear_missing_art(self) -> int:
        """Drop empty/unreadable thumb files and null art_hash values whose
        thumbnails are gone, so albums stored with no usable art are retried."""
        from .thumbs import thumb_path

        root = Path(self.art_cache)
        n = 0
        if root.is_dir():
            for child in root.iterdir():
                if not child.is_file():
                    continue
                try:
                    empty = child.stat().st_size == 0
                except OSError:
                    empty = True
                if empty:
                    try:
                        child.unlink()
                        n += 1
                    except OSError:
                        pass
        conn = self.conn
        hashes = [
            row["art_hash"]
            for row in conn.execute(
                "SELECT DISTINCT art_hash FROM tracks WHERE art_hash IS NOT NULL AND art_hash != ''"
            )
        ]
        for digest in hashes:
            if thumb_path(digest, size=256, cache=self.art_cache) or thumb_path(
                digest, size=96, cache=self.art_cache
            ):
                continue
            conn.execute("UPDATE tracks SET art_hash = NULL WHERE art_hash = ?", (digest,))
            conn.execute("UPDATE albums SET art_hash = NULL WHERE art_hash = ?", (digest,))
            n += 1
        return n

    def _art_rec(self, path: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT artist, album, albumartist FROM tracks WHERE path = ?", (path,)
        ).fetchone()
        if not row:
            return {"path": path}
        return {
            "path": path,
            "artist": row["artist"] or "",
            "album": row["album"] or "",
            "albumartist": row["albumartist"] or "",
        }

    def _set_art_hash(self, path: str, art_hash: str | None) -> None:
        self.conn.execute("UPDATE tracks SET art_hash = ? WHERE path = ?", (art_hash, path))
        # Album hash is rebuilt in _rebuild_aggregates; fill it now if empty.
        if art_hash:
            self.conn.execute(
                """
                UPDATE albums SET art_hash = ?
                WHERE art_hash IS NULL AND id = (
                    SELECT album_id FROM tracks WHERE path = ?
                )
                """,
                (art_hash, path),
            )

    def _art_for(self, path: str, rec: dict[str, Any]) -> dict[str, Any]:
        data = b""
        mime = ""
        pics = embedded_pictures(path)
        picked = pick_picture(pics)
        if picked:
            data, mime = picked
        else:
            cover = folder_cover(
                path,
                artist=(rec.get("albumartist") or rec.get("artist") or ""),
                album=(rec.get("album") or ""),
            )
            if cover:
                try:
                    with open(cover, "rb") as f:
                        data = f.read(8 * 1024 * 1024)
                    mime = sniff_mime(data)
                except OSError:
                    data = b""
        if not data:
            return {"art_hash": None, "thumbs": {}}
        return ensure_thumbs(data, mime, cache=self.art_cache)

    def _upsert_track(self, rec: dict[str, Any], art_hash: str | None, added_at: int) -> int:
        conn = self.conn
        albumartist = (rec.get("albumartist") or rec.get("artist") or "").strip()
        artist = (rec.get("artist") or albumartist or "").strip()
        album = (rec.get("album") or "").strip()
        title = (rec.get("title") or "").strip()
        album_path = str(Path(rec["path"]).parent) if rec.get("path") else ""

        artist_id = self._get_or_create_artist(albumartist or artist)
        album_id = self._get_or_create_album(
            artist_id, albumartist or artist, album, album_path, art_hash, added_at
        )
        conn.execute(
            """
            INSERT INTO tracks (
                path, size, mtime, title, artist, album, albumartist,
                artist_id, album_id, sample_rate, bit_depth, format,
                duration, channels, quality, art_hash, added_at, track_no, disc_no
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                size=excluded.size,
                mtime=excluded.mtime,
                title=excluded.title,
                artist=excluded.artist,
                album=excluded.album,
                albumartist=excluded.albumartist,
                artist_id=excluded.artist_id,
                album_id=excluded.album_id,
                sample_rate=excluded.sample_rate,
                bit_depth=excluded.bit_depth,
                format=excluded.format,
                duration=excluded.duration,
                channels=excluded.channels,
                quality=excluded.quality,
                art_hash=excluded.art_hash,
                track_no=excluded.track_no,
                disc_no=excluded.disc_no
            """,
            (
                rec["path"],
                rec.get("size") or 0,
                rec.get("mtime") or 0,
                title,
                artist,
                album,
                albumartist,
                artist_id,
                album_id,
                rec.get("rate") or None,
                rec.get("bit_depth") or None,
                rec.get("codec") or "",
                rec.get("duration_s") or None,
                rec.get("channels") or None,
                rec.get("quality") or "unknown",
                art_hash,
                added_at,
                int(rec.get("track_no") or 0) or None,
                int(rec.get("disc_no") or 0) or None,
            ),
        )
        row = conn.execute("SELECT id FROM tracks WHERE path = ?", (rec["path"],)).fetchone()
        return int(row["id"])

    def _get_or_create_artist(self, name: str) -> int | None:
        name = (name or "").strip()
        if not name:
            return None
        conn = self.conn
        row = conn.execute("SELECT id FROM artists WHERE name = ?", (name,)).fetchone()
        if row:
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO artists(name, sort_name) VALUES (?, ?)",
            (name, name.casefold()),
        )
        return int(cur.lastrowid)

    def _get_or_create_album(
        self,
        artist_id: int | None,
        album_artist: str,
        title: str,
        path: str,
        art_hash: str | None,
        added_at: int,
    ) -> int | None:
        title = (title or "").strip()
        album_artist = (album_artist or "").strip()
        if not title:
            return None
        conn = self.conn
        row = conn.execute(
            "SELECT id, art_hash, added_at FROM albums WHERE album_artist = ? AND title = ? AND path = ?",
            (album_artist, title, path),
        ).fetchone()
        if row:
            if art_hash and not row["art_hash"]:
                conn.execute("UPDATE albums SET art_hash = ? WHERE id = ?", (art_hash, row["id"]))
            return int(row["id"])
        cur = conn.execute(
            """
            INSERT INTO albums(artist_id, album_artist, title, path, art_hash, added_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (artist_id, album_artist, title, path, art_hash, added_at),
        )
        return int(cur.lastrowid)

    def _rebuild_aggregates(self, now: int) -> None:
        conn = self.conn
        conn.execute(
            """
            UPDATE albums SET
                track_count = (SELECT COUNT(*) FROM tracks WHERE tracks.album_id = albums.id),
                added_at = COALESCE(
                    (SELECT MIN(added_at) FROM tracks WHERE tracks.album_id = albums.id),
                    albums.added_at,
                    ?
                )
            """,
            (now,),
        )
        conn.execute(
            """
            UPDATE albums SET art_hash = (
                SELECT art_hash FROM tracks
                WHERE tracks.album_id = albums.id AND art_hash IS NOT NULL
                LIMIT 1
            )
            WHERE art_hash IS NULL
            """
        )
        conn.execute("DELETE FROM albums WHERE track_count = 0 OR id NOT IN (SELECT DISTINCT album_id FROM tracks WHERE album_id IS NOT NULL)")
        conn.execute(
            """
            UPDATE artists SET
                track_count = (SELECT COUNT(*) FROM tracks WHERE tracks.artist_id = artists.id),
                album_count = (SELECT COUNT(*) FROM albums WHERE albums.artist_id = artists.id)
            """
        )
        conn.execute(
            "DELETE FROM artists WHERE id NOT IN (SELECT DISTINCT artist_id FROM tracks WHERE artist_id IS NOT NULL)"
        )

    def build_stats(
        self,
        generated_at: int | None = None,
        scan_ms: int = 0,
        roots: list[str] | None = None,
        cache_hits: int = 0,
        cache_misses: int = 0,
        removed: int = 0,
    ) -> dict[str, Any]:
        conn = self.conn
        tracks = [dict(r) for r in conn.execute("SELECT * FROM tracks")]
        files = []
        for t in tracks:
            rec = {
                "path": t["path"],
                "size": t["size"] or 0,
                "mtime": t["mtime"] or 0,
                "title": t["title"],
                "artist": t["artist"],
                "album": t["album"],
                "albumartist": t["albumartist"],
                "rate": t["sample_rate"],
                "bit_depth": t["bit_depth"],
                "codec": t["format"],
                "duration_s": t["duration"] or 0,
                "quality": t["quality"] or "unknown",
                "source": "header" if (t["sample_rate"] or t["format"] in {"DSF", "DFF"}) else "extension",
                "dsd": t["quality"] == "dsd" or (t["format"] or "") in {"DSF", "DFF"},
            }
            files.append(rec)
        totals = probe.bucket_summary(files) if files else {
            "music_bytes": 0,
            "tracks": 0,
            "albums": 0,
            "artists": 0,
            "duration_s": 0.0,
            "duration_known": 0,
            "quality": {k: probe.empty_bucket() for k in ("dsd", "hires", "cd", "lossy", "unknown")},
            "codec": {},
            "quality_source": None,
            "quality_tiers": [],
            "quality_tile": [],
        }
        # Prefer counted albums/artists from the relational tables
        album_n = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
        artist_n = conn.execute("SELECT COUNT(*) FROM artists").fetchone()[0]
        totals["albums"] = int(album_n)
        totals["artists"] = int(artist_n)

        top_artists = [
            {"name": r["name"], "albums": r["album_count"], "tracks": r["track_count"]}
            for r in conn.execute(
                "SELECT name, album_count, track_count FROM artists ORDER BY track_count DESC, name LIMIT 8"
            )
        ]
        recently_added = [
            {
                "artist": r["album_artist"] or "",
                "album": r["title"] or "",
                "added_at": r["added_at"],
                "path": r["path"],
                "art_hash": r["art_hash"],
                "tracks": r["track_count"],
            }
            for r in conn.execute(
                "SELECT album_artist, title, added_at, path, art_hash, track_count FROM albums "
                "ORDER BY added_at DESC, title LIMIT 8"
            )
        ]
        duration_s = float(totals.get("duration_s") or 0)
        generated_at = int(generated_at or time.time())
        quality = totals.get("quality") or {}
        hires = quality.get("hires") or probe.empty_bucket()
        return {
            "version": STATS_VERSION,
            "ok": True,
            "error": None,
            "generated_at": generated_at,
            "generated_at_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(generated_at)),
            "scan_ms": scan_ms,
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "removed": removed,
            "roots": roots or [],
            "tracks": totals["tracks"],
            "albums": totals["albums"],
            "artists": totals["artists"],
            "bytes": totals["music_bytes"],
            "size": probe.fmt_bytes(totals["music_bytes"]),
            "duration_s": round(duration_s, 3),
            "hours": round(duration_s / 3600.0, 2),
            "length": probe.fmt_dur(duration_s),
            "format": totals.get("codec") or {},
            "quality": quality,
            "quality_tiers": totals.get("quality_tiers") or [],
            "quality_tile": totals.get("quality_tile") or [],
            "hires": {"tracks": hires.get("tracks") or 0, "pct_tracks": hires.get("pct_tracks") or 0.0},
            "top_artists": top_artists,
            "recently_added": recently_added,
        }

    def write_stats(self, stats: dict[str, Any] | None = None) -> str:
        payload = stats if stats is not None else self.build_stats()
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        if not text.endswith("\n"):
            text += "\n"
        atomic_write_text(self.stats_path, text, "stats.json")
        return self.stats_path

    def _empty_result(self, scan_ms: int, roots: list[str]) -> dict[str, Any]:
        now = int(time.time())
        empty_q = {k: probe.empty_bucket() for k in ("dsd", "hires", "cd", "lossy", "unknown")}
        return {
            "version": STATS_VERSION,
            "ok": True,
            "error": None,
            "generated_at": now,
            "generated_at_iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
            "scan_ms": scan_ms,
            "cache_hits": 0,
            "cache_misses": 0,
            "removed": 0,
            "roots": roots,
            "tracks": 0,
            "albums": 0,
            "artists": 0,
            "bytes": 0,
            "size": "0B",
            "duration_s": 0.0,
            "hours": 0.0,
            "length": "0m 00s",
            "format": {},
            "quality": empty_q,
            "quality_tiers": [],
            "quality_tile": [],
            "hires": {"tracks": 0, "pct_tracks": 0.0},
            "top_artists": [],
            "recently_added": [],
        }

    def art_url(self, art_hash: str | None, size: int = 256) -> str | None:
        path = thumb_path(art_hash or "", size=size, cache=self.art_cache)
        if not path:
            return None
        return Path(path).resolve().as_uri()

    def track_by_path(self, path: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM tracks WHERE path = ?", (path,)).fetchone()
        return dict(row) if row else None

    def record_play(self, path: str, when: int | None = None) -> dict[str, Any]:
        """Increment play_count for a track path. Never writes under Music."""
        import time
        if not path:
            raise ValueError("path is required")
        ts = int(when if when is not None else time.time())
        self.conn.execute(
            """INSERT INTO plays(path, play_count, last_played) VALUES(?, 1, ?)
               ON CONFLICT(path) DO UPDATE SET
                 play_count = play_count + 1,
                 last_played = excluded.last_played""",
            (path, ts),
        )
        self.conn.commit()
        return self.play_of(path)

    def play_of(self, path: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT play_count, last_played FROM plays WHERE path = ?", (path,)
        ).fetchone()
        if not row:
            return {"play_count": 0, "last_played": 0}
        return {"play_count": int(row["play_count"] or 0), "last_played": int(row["last_played"] or 0)}

    def plays_map(self) -> dict[str, dict[str, Any]]:
        out = {}
        for row in self.conn.execute("SELECT path, play_count, last_played FROM plays"):
            out[row["path"]] = {"play_count": int(row["play_count"] or 0), "last_played": int(row["last_played"] or 0)}
        return out

    def maybe_count_play(self, path: str, position_s: float, duration_s: float, session: set[str] | None = None) -> bool:
        """Count a play at 50% or 4 minutes, once per session key."""
        pos, dur = float(position_s or 0), float(duration_s or 0)
        if pos <= 0:
            return False
        if not (pos >= 240 or (dur > 0 and pos >= dur * 0.5)):
            return False
        sig = path
        if session is not None and sig in session:
            return False
        self.record_play(path)
        if session is not None:
            session.add(sig)
        return True

    def list_artists(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT name, album_count, track_count FROM artists ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [{"name": r["name"], "albums": int(r["album_count"] or 0), "tracks": int(r["track_count"] or 0)} for r in rows]

    def list_albums(self, sort: str = "title", artist: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT album_artist, title, path, year, track_count, art_hash FROM albums"
        args: list[Any] = []
        if artist:
            sql += " WHERE album_artist = ?"
            args.append(artist)
        if sort == "title":
            sql += " ORDER BY title COLLATE NOCASE, album_artist COLLATE NOCASE"
        else:
            sql += " ORDER BY album_artist COLLATE NOCASE, title COLLATE NOCASE"
        return [
            {"artist": r["album_artist"] or "", "name": r["title"], "title": r["title"],
             "path": r["path"], "year": r["year"] or "", "tracks": int(r["track_count"] or 0),
             "art_hash": r["art_hash"]}
            for r in self.conn.execute(sql, args)
        ]

    def list_tracks(self, artist: str | None = None, album: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT path, title, artist, album, albumartist, track_no, duration FROM tracks"
        clauses, args = [], []
        if artist:
            clauses.append("(albumartist = ? OR artist = ?)")
            args.extend([artist, artist])
        if album:
            clauses.append("album = ?")
            args.append(album)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        # path last: tracks with equal (or missing) numbers keep a stable,
        # file-name order instead of whatever SQLite returns for ties
        sql += " ORDER BY disc_no, track_no, title COLLATE NOCASE, path"
        return [
            {"path": r["path"], "title": r["title"] or "", "artist": r["albumartist"] or r["artist"] or "",
             "album": r["album"] or "", "track_no": int(r["track_no"] or 0), "duration_s": float(r["duration"] or 0)}
            for r in self.conn.execute(sql, args)
        ]



    def set_favorite(self, path: str, on: bool = True, when: int | None = None) -> bool:
        """Flag a track as a favorite in the library index (companion to Favorites.m3u)."""
        import time
        if not path:
            raise ValueError("path is required")
        if on:
            ts = int(when if when is not None else time.time())
            self.conn.execute(
                "INSERT OR REPLACE INTO favorites(path, added_at) VALUES(?, ?)",
                (path, ts),
            )
        else:
            self.conn.execute("DELETE FROM favorites WHERE path = ?", (path,))
        self.conn.commit()
        return bool(on)

    def is_favorite(self, path: str) -> bool:
        if not path:
            return False
        row = self.conn.execute("SELECT 1 FROM favorites WHERE path = ?", (path,)).fetchone()
        return row is not None

    def list_favorites(self) -> list[str]:
        rows = self.conn.execute("SELECT path FROM favorites ORDER BY added_at DESC, path").fetchall()
        return [r["path"] for r in rows]

    def toggle_favorite(self, path: str) -> bool:
        on = not self.is_favorite(path)
        return self.set_favorite(path, on)




def load_stats(path: str | None = None) -> dict[str, Any] | None:
    p = Path(path or _config.get("CAPSTAN_STATS") or DEFAULT_STATS)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


REQUIRED_STATS_KEYS = (
    "version",
    "ok",
    "generated_at",
    "tracks",
    "albums",
    "artists",
    "bytes",
    "hours",
    "format",
    "quality",
    "quality_tiers",
    "hires",
    "top_artists",
    "recently_added",
)


def validate_stats(stats: dict[str, Any]) -> list[str]:
    """Return a list of schema problems; empty means the document is valid."""
    fails: list[str] = []
    if not isinstance(stats, dict):
        return ["stats is not an object"]
    for key in REQUIRED_STATS_KEYS:
        if key not in stats:
            fails.append(f"missing {key}")
    if stats.get("version") != STATS_VERSION:
        fails.append(f"version {stats.get('version')!r} != {STATS_VERSION}")
    for key in ("tracks", "albums", "artists", "bytes"):
        if key in stats and not isinstance(stats[key], int):
            fails.append(f"{key} is not an int")
    if "hours" in stats and not isinstance(stats["hours"], (int, float)):
        fails.append("hours is not a number")
    if "format" in stats and not isinstance(stats["format"], dict):
        fails.append("format is not an object")
    if "quality" in stats and not isinstance(stats["quality"], dict):
        fails.append("quality is not an object")
    if "top_artists" in stats and not isinstance(stats["top_artists"], list):
        fails.append("top_artists is not a list")
    if "recently_added" in stats and not isinstance(stats["recently_added"], list):
        fails.append("recently_added is not a list")
    return fails
