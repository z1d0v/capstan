"""Reusable Gio.File directory-based file watcher with missing-parent fallback.

Replaces the duplicated ~35-line `_watch_stream()` / directory-monitor blocks
across capstan-player-ui, capstan-shell, and capstan-settings.

Watches ``directory`` for any basename in ``names``. If ``directory`` does not
exist yet (e.g. ``$XDG_RUNTIME_DIR/capstan-stream`` before the daemon starts),
watches ``directory.parent`` until ``directory`` appears, then seamlessly
upgrades to monitoring ``directory`` itself. Zero polling in either state.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable


class DirFileWatcher:
    """Event-driven watcher for one or more files inside a runtime directory."""

    def __init__(
        self,
        directory: str | Path,
        names: Iterable[str],
        on_change: Callable[[], None],
        *,
        gio=None,  # noqa: ANN001
        watch_moves: bool = False,
        on_dir_appeared: Callable[[], None] | None = None,
    ) -> None:
        self.directory = Path(directory)
        self.names = frozenset(names)
        self.on_change = on_change
        self.on_dir_appeared = on_dir_appeared or on_change
        self._watch_moves = watch_moves
        self._gio = gio
        self._mon = None
        self._parent_mon = None

    def start(self) -> bool:
        """Attach the Gio monitor. Returns True if a monitor is active."""
        Gio = self._gio
        if Gio is None:
            try:
                from gi.repository import Gio as _Gio

                Gio = _Gio
            except Exception:
                return False
        self._gio = Gio
        if self.directory.is_dir():
            return self._attach_dir()
        parent = self.directory.parent
        if not parent.is_dir():
            return False
        try:
            pmon = Gio.File.new_for_path(str(parent)).monitor_directory(
                Gio.FileMonitorFlags.NONE, None,
            )
        except Exception:
            return False

        def _on_parent(_m, child, _other, _ev) -> None:  # noqa: ANN001
            if child is None or child.get_basename() != self.directory.name or not self.directory.is_dir():
                return
            try:
                self._attach_dir()
                if self._parent_mon is not None:
                    self._parent_mon.cancel()
            finally:
                self._parent_mon = None
            self.on_dir_appeared()

        pmon.connect("changed", _on_parent)
        self._parent_mon = pmon
        return True

    def _attach_dir(self) -> bool:
        Gio = self._gio
        if Gio is None:
            return False
        flags = Gio.FileMonitorFlags.WATCH_MOVES if self._watch_moves else Gio.FileMonitorFlags.NONE
        try:
            mon = Gio.File.new_for_path(str(self.directory)).monitor_directory(flags, None)
        except Exception:
            return False

        def _on_changed(_m, f, other, _ev) -> None:  # noqa: ANN001
            hit = {x.get_basename() for x in (f, other) if x is not None}
            if hit & self.names:
                self.on_change()

        mon.connect("changed", _on_changed)
        self._mon = mon
        return True

    def cancel(self) -> None:
        for attr in ("_mon", "_parent_mon"):
            mon = getattr(self, attr, None)
            if mon is not None:
                try:
                    mon.cancel()
                except Exception:
                    pass
                setattr(self, attr, None)
