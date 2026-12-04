"""HTTP cache and skip-and-retry state for the notes generator.

The cache keeps fetched pages under a cache directory keyed by URL, with a
TTL, so a second sync does not fetch the same pages again. The state file
(``<data_dir>/.notes-state.json``) remembers which artists and albums were
skipped, why, and when to try again, plus what was written and by which
writer. In dry-run mode both live only in memory and nothing is written.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from .util import atomic_write_json, expand

STATE_NAME = ".notes-state.json"


def default_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return expand(base) / "capstan-notes"


class Cache:
    def __init__(self, directory: str | os.PathLike | None, ttl_days: float = 30.0, *, write: bool = True,
                 clock: Callable[[], float] | None = None) -> None:
        self.dir = expand(directory) if directory else None
        self.ttl = max(0.0, float(ttl_days)) * 86400
        self.write = write and self.dir is not None
        self._clock = clock or time.time
        self._mem: dict[str, dict[str, Any]] = {}

    def _path(self, key: str) -> Path | None:
        if self.dir is None:
            return None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.dir / digest[:2] / f"{digest}.json"

    def get(self, key: str) -> tuple[int, bytes] | None:
        rec = self._mem.get(key)
        if rec is None:
            path = self._path(key)
            if path and path.is_file():
                try:
                    rec = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    rec = None
        if not rec:
            return None
        if self.ttl and self._clock() - float(rec.get("t", 0)) > self.ttl:
            return None
        return int(rec.get("status", 0)), base64.b64decode(rec.get("body", ""))

    def put(self, key: str, status: int, body: bytes) -> None:
        rec = {"t": self._clock(), "status": status, "url": key, "body": base64.b64encode(body).decode("ascii")}
        self._mem[key] = rec
        path = self._path(key)
        if self.write and path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, rec)


class State:
    def __init__(self, data_dir: str | os.PathLike, *, write: bool = True, today: Callable[[], date] | None = None) -> None:
        self.path = expand(data_dir) / STATE_NAME
        self.write = write
        self._today = today or date.today
        self.data: dict[str, dict[str, Any]] = {"bios": {}, "albums": {}}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for kind in ("bios", "albums"):
                        if isinstance(loaded.get(kind), dict):
                            self.data[kind] = loaded[kind]
            except (OSError, json.JSONDecodeError):
                pass

    def due(self, kind: str, key: str) -> bool:
        rec = self.data[kind].get(key)
        if not rec or rec.get("status") != "skipped":
            return True
        nxt = str(rec.get("next_try") or "")
        return not nxt or nxt <= self._today().isoformat()

    def get(self, kind: str, key: str) -> dict[str, Any]:
        return dict(self.data[kind].get(key) or {})

    def skipped(self, kind: str, key: str, reason: str, retry_days: int) -> None:
        prev = self.data[kind].get(key) or {}
        self.data[kind][key] = {
            "status": "skipped",
            "reason": reason,
            "attempts": int(prev.get("attempts", 0)) + 1,
            "last_try": self._today().isoformat(),
            "next_try": (self._today() + timedelta(days=max(0, retry_days))).isoformat(),
        }

    def wrote(self, kind: str, key: str, slug: str, writer: str, keys: list[str]) -> None:
        self.data[kind][key] = {
            "status": "wrote",
            "slug": slug,
            "writer": writer,
            "keys": keys,
            "date": self._today().isoformat(),
        }

    def save(self) -> None:
        if not self.write:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, self.data)
