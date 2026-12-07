"""Shared cover-art cache key and thread-safe LRU container.

Library covers are content-addressed and immutable, so their cache key is
``(path, size)`` with zero filesystem syscalls per draw frame.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any


def art_cache_key(path: str, size: int) -> tuple:
    """Return the cache key for *(path, size)* with zero stat() on immutable covers."""
    return (path, int(size))


class ArtCache:
    """Thread-safe bounded LRU cache for decoded Cairo surfaces."""

    def __init__(self, maxsize: int = 96) -> None:
        self.maxsize = max(1, int(maxsize))
        self.lock = threading.Lock()
        self._items: OrderedDict[tuple, Any] = OrderedDict()

    def get(self, key: tuple, default: Any = None) -> tuple[bool, Any]:
        with self.lock:
            if key in self._items:
                self._items.move_to_end(key)
                return True, self._items[key]
            return False, default

    def put(self, key: tuple, value: Any) -> None:
        with self.lock:
            while len(self._items) >= self.maxsize:
                self._items.popitem(last=False)
            self._items[key] = value

    def clear(self) -> None:
        with self.lock:
            self._items.clear()

    def __len__(self) -> int:
        with self.lock:
            return len(self._items)
