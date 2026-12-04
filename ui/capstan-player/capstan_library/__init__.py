"""Shared library index for capstan-player. The player is the only writer."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "DEFAULT_ART_CACHE",
    "DEFAULT_DB",
    "DEFAULT_STATS",
    "LibraryIndex",
    "art_hash",
    "load_stats",
    "refuse_write",
    "thumb_path",
    "validate_stats",
]

# Keep package import cheap: index (and thumbs) load on first use, so a
# notes-only import does not pull in the library database.
_LAZY = {
    "LibraryIndex": (".index", "LibraryIndex"),
    "load_stats": (".index", "load_stats"),
    "validate_stats": (".index", "validate_stats"),
    "DEFAULT_DB": (".paths", "DEFAULT_DB"),
    "DEFAULT_STATS": (".paths", "DEFAULT_STATS"),
    "DEFAULT_ART_CACHE": (".paths", "DEFAULT_ART_CACHE"),
    "refuse_write": (".paths", "refuse_write"),
    "thumb_path": (".thumbs", "thumb_path"),
    "art_hash": (".thumbs", "art_hash"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(target[0], __name__), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
