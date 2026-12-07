"""Thin stdlib client for the optional capstan-stream daemon (stream.sock).

Zero hard dependency on capstan-stream: only used when
$XDG_RUNTIME_DIR/capstan-stream/stream.sock exists. Never reads credential
files or puts secrets on argv.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from capstan_ui import config as _config

SERVICE_LABELS = {"tidal": "TIDAL", "qobuz": "Qobuz"}
SERVICE_BADGES = {"tidal": "TIDAL", "qobuz": "QOBUZ"}


def _runtime_dir() -> Path:
    xdg = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    return Path(xdg) if xdg else Path("/run/user") / str(os.getuid())


def default_sock_path() -> Path:
    env = (_config.get("CAPSTAN_STREAM_SOCK") or "").strip()
    if env:
        return Path(env)
    return _runtime_dir() / "capstan-stream" / "stream.sock"


def default_cache_dir() -> Path:
    env = (_config.get("CAPSTAN_STREAM_CACHE") or "").strip()
    if env:
        return Path(env)
    base = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    root = Path(base) if base else Path.home() / ".cache"
    return root / "capstan-player" / "stream"


def _cover_key(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8", "ignore")).hexdigest()[:20]


class StreamBrowseClient:
    """Talks to capstan-stream's stream.sock for browse, search, queue, and playback."""

    def __init__(
        self,
        sock_path: Path | str | None = None,
        cache_dir: Path | str | None = None,
    ) -> None:
        self._sock = Path(sock_path) if sock_path else None
        self._cache = Path(cache_dir) if cache_dir else default_cache_dir()
        self._cover_lock = threading.Lock()
        self._cover_inflight: set[str] = set()
        self._cover_failed: dict[str, float] = {}

    @property
    def sock_path(self) -> Path:
        return self._sock if self._sock is not None else default_sock_path()

    def available(self) -> bool:
        try:
            p = self.sock_path
            return p.exists() or p.is_socket()
        except OSError:
            return False

    def send(self, payload: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
        p = self.sock_path
        if not (p.exists() or p.is_socket()):
            return {"ok": False, "error": "streaming daemon not running"}
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(float(timeout))
                s.connect(str(p))
                s.sendall(raw)
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(16384)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > 4 * 1024 * 1024:
                        return {"ok": False, "error": "reply too large"}
            if not buf:
                return {"ok": False, "error": "empty reply"}
            data = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", "replace"))
            return data if isinstance(data, dict) else {"ok": False, "error": "bad reply"}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    def services(self, timeout: float = 0.4) -> dict[str, dict[str, Any]]:
        rep = self.send({"cmd": "services"}, timeout=timeout)
        if not rep.get("ok"):
            return {}
        blk = rep.get("services")
        return dict(blk) if isinstance(blk, dict) else {}

    def browse(
        self,
        service: str,
        kind: str,
        *,
        item_id: str | None = None,
        query: str | None = None,
        limit: int | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        svc = "qobuz" if service == "qobuz" else "tidal"
        req: dict[str, Any] = {"cmd": "browse", "service": svc, "kind": kind}
        if item_id is not None:
            req["id"] = str(item_id)
        if query is not None:
            req["query"] = str(query)
        if limit is not None:
            req["limit"] = int(limit)
        return self.send(req, timeout=timeout)

    def favorite_albums(self, service: str, limit: int = 60) -> tuple[list[dict[str, Any]], str]:
        rep = self.browse(service, "favorite_albums", limit=limit)
        if not rep.get("ok"):
            return [], str(rep.get("error") or "failed to load albums")
        items = [self._norm_album(service, a) for a in (rep.get("albums") or []) if isinstance(a, dict)]
        self._save_cache(service, "albums", items)
        return items, ""

    def playlists(self, service: str) -> tuple[list[dict[str, Any]], str]:
        rep = self.browse(service, "playlists")
        if not rep.get("ok"):
            return [], str(rep.get("error") or "failed to load playlists")
        items = [self._norm_playlist(service, p) for p in (rep.get("playlists") or []) if isinstance(p, dict)]
        self._save_cache(service, "playlists", items)
        return items, ""

    def favorite_tracks(self, service: str, limit: int = 60) -> tuple[list[dict[str, Any]], str]:
        rep = self.browse(service, "favorite_tracks", limit=limit)
        if not rep.get("ok"):
            return [], str(rep.get("error") or "failed to load tracks")
        items = [self._norm_track(service, t, i) for i, t in enumerate(rep.get("tracks") or []) if isinstance(t, dict)]
        self._save_cache(service, "tracks", items)
        return items, ""

    def album_tracks(self, service: str, album_id: str) -> tuple[list[dict[str, Any]], str]:
        rep = self.browse(service, "album_tracks", item_id=album_id)
        if not rep.get("ok"):
            return [], str(rep.get("error") or "failed to load album")
        items = [self._norm_track(service, t, i) for i, t in enumerate(rep.get("tracks") or []) if isinstance(t, dict)]
        return items, ""

    def playlist_tracks(self, service: str, playlist_id: str) -> tuple[list[dict[str, Any]], str]:
        rep = self.browse(service, "playlist_tracks", item_id=playlist_id)
        if not rep.get("ok"):
            return [], str(rep.get("error") or "failed to load playlist")
        items = [self._norm_track(service, t, i) for i, t in enumerate(rep.get("tracks") or []) if isinstance(t, dict)]
        return items, ""

    def search(self, service: str, query: str, limit: int = 20) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
        q = (query or "").strip()
        if not q:
            return [], [], ""
        a_rep = self.browse(service, "search_albums", query=q, limit=min(limit, 15))
        t_rep = self.browse(service, "search_tracks", query=q, limit=limit)
        err = ""
        albums = [self._norm_album(service, a) for a in (a_rep.get("albums") or []) if isinstance(a, dict)] if a_rep.get("ok") else []
        tracks = [self._norm_track(service, t, i) for i, t in enumerate(t_rep.get("tracks") or []) if isinstance(t, dict)] if t_rep.get("ok") else []
        if not a_rep.get("ok") and not t_rep.get("ok"):
            err = str(t_rep.get("error") or a_rep.get("error") or "search failed")
        return albums, tracks, err

    def play_tracks(self, service: str, tracks: list[dict[str, Any]], index: int = 0) -> dict[str, Any]:
        svc = "qobuz" if service == "qobuz" else "tidal"
        raw_tracks = []
        ids = []
        for t in tracks:
            tid = str(t.get("id") or t.get("track_id") or "")
            if not tid:
                continue
            ids.append(tid)
            raw_tracks.append({
                "service": svc,
                "id": tid,
                "title": str(t.get("title") or ""),
                "artist": str(t.get("artist") or ""),
                "album": str(t.get("album") or ""),
                "duration_s": int(t.get("duration_s") or t.get("duration") or 0),
                "cover_url": t.get("cover_url") or None,
                "quality_tag": t.get("quality_tag") or t.get("quality") or None,
                "track_number": int(t["track_no"]) if t.get("track_no") else None,
            })
        if not ids:
            return {"ok": False, "error": "no tracks"}
        idx = max(0, min(len(ids) - 1, int(index)))
        return self.send(
            {"cmd": "play_queue", "service": svc, "track_ids": ids, "index": idx, "tracks": raw_tracks},
            timeout=10.0,
        )

    def get_queue(self) -> dict[str, Any]:
        rep = self.send({"cmd": "get_queue"}, timeout=2.0)
        if not rep.get("ok"):
            return {"current": -1, "tracks": []}
        raw = rep.get("tracks") or rep.get("queue") or []
        cur = int(rep.get("index", rep.get("current", -1)))
        tracks = []
        for i, t in enumerate(raw):
            if not isinstance(t, dict):
                continue
            tracks.append({
                "pos": i,
                "id": str(t.get("id") or ""),
                "file": f"stream:{t.get('id') or i}",
                "title": str(t.get("title") or ""),
                "artist": str(t.get("artist") or ""),
                "album": str(t.get("album") or ""),
                "duration": float(t.get("duration_s") or t.get("duration") or 0),
                "playable": True,
                "_stream": True,
            })
        return {"current": cur, "tracks": tracks}

    def play_index(self, index: int) -> dict[str, Any]:
        return self.send({"cmd": "play_index", "index": int(index)}, timeout=5.0)

    def seek(self, position_s: float) -> dict[str, Any]:
        return self.send({"cmd": "seek", "position_s": float(position_s)}, timeout=3.0)

    def stop(self) -> dict[str, Any]:
        return self.send({"cmd": "stop"}, timeout=3.0)

    # --- normalization & caching -------------------------------------------------

    def _norm_album(self, service: str, raw: dict[str, Any]) -> dict[str, Any]:
        url = str(raw.get("cover_url") or "")
        art = self.cached_cover(url)
        return {
            "id": str(raw.get("id") or ""),
            "title": str(raw.get("title") or raw.get("name") or ""),
            "artist": str(raw.get("artist") or ""),
            "year": str(raw.get("year") or raw.get("release_date") or "")[:4],
            "count": int(raw.get("track_count") or raw.get("tracks") or 0),
            "cover_url": url,
            "art": art,
            "service": service,
            "_stream": True,
        }

    def _norm_playlist(self, service: str, raw: dict[str, Any]) -> dict[str, Any]:
        url = str(raw.get("cover_url") or "")
        art = self.cached_cover(url)
        return {
            "id": str(raw.get("id") or ""),
            "name": str(raw.get("title") or raw.get("name") or ""),
            "count": int(raw.get("track_count") or raw.get("count") or 0),
            "cover_url": url,
            "arts": [art] if art else [],
            "art": art,
            "service": service,
            "_stream": True,
        }

    def _norm_track(self, service: str, raw: dict[str, Any], index: int = 0) -> dict[str, Any]:
        url = str(raw.get("cover_url") or "")
        dur = float(raw.get("duration_s") or raw.get("duration") or 0)
        tid = str(raw.get("id") or "")
        return {
            "id": tid,
            "file": f"stream:{tid}",
            "path": f"stream:{tid}",
            "track_no": int(raw.get("track_number") or index + 1),
            "title": str(raw.get("title") or ""),
            "artist": str(raw.get("artist") or ""),
            "album": str(raw.get("album") or ""),
            "duration": dur,
            "duration_s": int(round(dur)),
            "cover_url": url,
            "art": self.cached_cover(url),
            "quality": str(raw.get("quality") or ""),
            "playable": True,
            "service": service,
            "_stream": True,
        }

    def _cache_file(self, service: str, kind: str) -> Path:
        return self._cache / "browse" / f"{service}_{kind}.json"

    def load_cache(self, service: str, kind: str) -> list[dict[str, Any]]:
        p = self._cache_file(service, kind)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("cover_url"):
                        art = self.cached_cover(str(item["cover_url"]))
                        if art:
                            item["art"] = art
                            if "arts" in item:
                                item["arts"] = [art]
                return data
        except (OSError, ValueError):
            pass
        return []

    def _save_cache(self, service: str, kind: str, items: list[dict[str, Any]]) -> None:
        p = self._cache_file(service, kind)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(items, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass

    def cached_cover(self, url: str) -> str:
        if not url:
            return ""
        p = self._cache / "covers" / f"{_cover_key(url)}.img"
        return str(p) if p.is_file() else ""

    def ensure_covers(self, items: list[dict[str, Any]], on_ready: Callable[[], None] | None = None) -> None:
        """Download missing cover art off the GTK thread; call on_ready once a batch finishes."""
        urls: list[str] = []
        now = time.monotonic()
        with self._cover_lock:
            for it in items[:24]:
                url = str((it or {}).get("cover_url") or "")
                if not url or not url.startswith(("http://", "https://")):
                    continue
                if self.cached_cover(url):
                    continue
                if url in self._cover_inflight:
                    continue
                if now - self._cover_failed.get(url, 0.0) < 120.0:
                    continue
                self._cover_inflight.add(url)
                urls.append(url)
        if not urls:
            return

        def work() -> None:
            cover_dir = self._cache / "covers"
            try:
                cover_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                return
            fetched = 0
            for url in urls:
                dst = cover_dir / f"{_cover_key(url)}.img"
                ok = False
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Capstan/0.9"})
                    with urllib.request.urlopen(req, timeout=8.0) as resp:
                        data = resp.read(2 * 1024 * 1024)
                    if data:
                        tmp = dst.with_suffix(".tmp")
                        tmp.write_bytes(data)
                        os.replace(tmp, dst)
                        ok = True
                        fetched += 1
                except Exception:
                    pass
                with self._cover_lock:
                    self._cover_inflight.discard(url)
                    if not ok:
                        self._cover_failed[url] = time.monotonic()
            if fetched > 0:
                for it in items:
                    url = str((it or {}).get("cover_url") or "")
                    if url:
                        art = self.cached_cover(url)
                        if art:
                            it["art"] = art
                            if "arts" in it:
                                it["arts"] = [art]
                if callable(on_ready):
                    on_ready()

        threading.Thread(target=work, name="capstan-stream-covers", daemon=True).start()
