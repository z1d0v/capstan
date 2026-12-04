"""Small helpers for GLib callbacks and for errors that must not crash the UI.

once(fn)      an idle/timeout callback that runs fn and returns False, so the
              source is removed. A bare method passed to idle_add returns None,
              which PyGObject also treats as "remove"; this makes it explicit.
log_once(...) for the few places that must swallow an error (a GTK, D-Bus or
              IPC boundary, where a failure must not take the shell down):
              logs the first occurrence per place and error type to stderr.
"""
from __future__ import annotations

import sys
from typing import Any, Callable

_SEEN: set[tuple[str, str]] = set()


def once(fn: Callable[..., Any], *args: Any) -> Callable[[], bool]:
    """A GLib source callback that calls fn(*args) once and removes itself."""

    def run() -> bool:
        fn(*args)
        return False

    return run


def log_once(where: str, exc: BaseException) -> bool:
    """Log `where: ErrorType: message` the first time; later repeats are silent.
    Returns True when it logged."""
    key = (where, type(exc).__name__)
    if key in _SEEN:
        return False
    _SEEN.add(key)
    print(f"capstan: {where}: {type(exc).__name__}: {exc}", file=sys.stderr)
    return True


def _reset() -> None:
    """Tests only."""
    _SEEN.clear()
