"""Read-only data layer for the Linux home widgets.

Library stats reads ~/.local/share/capstan-player/stats.json (written by the
player after every scan). Now-playing reads MPRIS, including the custom
org.capstan.Player interface. This module does not write the index
and never touches music files.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable
from capstan_ui import config as _config
from capstan_ui.nowplaying import (
    IFACE_CAPSTAN as IFACE_CAPSTAN,
    IFACE_PLAYER as IFACE_PLAYER,
    NowPlaying as NowPlaying,
    _meta_str as _meta_str,
    _variant_value as _variant_value,
    with_fetched_position as with_fetched_position,
)

DEFAULT_STATS = os.path.expanduser("~/.local/share/capstan-player/stats.json")
MPRIS_BUS = "org.mpris.MediaPlayer2.capstan"
MPRIS_PATH = "/org/mpris/MediaPlayer2"
IFACE_PROPS = "org.freedesktop.DBus.Properties"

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


def stats_path() -> str:
    return _config.get("CAPSTAN_STATS") or DEFAULT_STATS


def load_stats(path: str | None = None) -> dict[str, Any] | None:
    p = Path(path or stats_path())
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def validate_stats(stats: dict[str, Any] | None) -> list[str]:
    if not isinstance(stats, dict):
        return ["stats is not an object"]
    fails = [f"missing {k}" for k in REQUIRED_STATS_KEYS if k not in stats]
    if stats.get("version") not in (1, "1"):
        fails.append(f"unexpected version {stats.get('version')!r}")
    return fails


_WATCH_UNSET = object()


class StatsWatcher:
    """GFileMonitor/inotify wrapper. Calls on_change(stats) when the file changes.

    Tests can call notify() directly without Gio. The monitor is event-driven
    and does not poll.
    """

    def __init__(
        self,
        path: str | None = None,
        on_change: Callable[[dict[str, Any] | None], None] | None = None,
    ) -> None:
        self.path = path or stats_path()
        self.on_change = on_change
        self._monitor = None
        self._last: Any = _WATCH_UNSET

    def load(self) -> dict[str, Any] | None:
        return load_stats(self.path)

    def notify(self) -> dict[str, Any] | None:
        data = self.load()
        if data == self._last:
            return data
        self._last = data
        if self.on_change:
            self.on_change(data)
        return data

    def start(self) -> None:
        try:
            from gi.repository import Gio
        except ImportError:
            return
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        gfile = Gio.File.new_for_path(str(path))
        # Watch the directory so a replace (atomic write) is visible even
        # if the file did not exist when the monitor started.
        directory = Gio.File.new_for_path(str(path.parent))
        try:
            mon = directory.monitor_directory(Gio.FileMonitorFlags.NONE, None)
        except Exception:
            mon = gfile.monitor_file(Gio.FileMonitorFlags.NONE, None)
        self._monitor = mon
        mon.connect("changed", self._on_gio)

    def _on_gio(self, monitor, file, other, event) -> None:  # noqa: ANN001
        try:
            from gi.repository import Gio
        except ImportError:
            return
        name = ""
        try:
            name = file.get_basename() if file is not None else ""
        except Exception:
            name = ""
        interesting = {
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.CHANGED,
            Gio.FileMonitorEvent.MOVED,
            Gio.FileMonitorEvent.RENAMED,
            Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
        }
        if event not in interesting:
            return
        if name and name != Path(self.path).name and not name.startswith("."):
            return
        self.notify()

    def stop(self) -> None:
        if self._monitor is not None:
            try:
                self._monitor.cancel()
            except Exception:
                pass
            self._monitor = None
