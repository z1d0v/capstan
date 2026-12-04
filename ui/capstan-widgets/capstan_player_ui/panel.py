"""Is the panel off? For the player UI's live work (the spectrum page).

Source: /run/capstan/screen, written atomically (tmp + rename) by capstan-input on every panel change: "on" or
"off". Only an explicit "off" counts as off; a missing or odd file is "on", so a desktop or a system without
capstan-input keeps the spectrum. Overrides: CAPSTAN_SCREEN_STATE (the file), else CAPSTAN_RUN_DIR/screen.

PanelWatch follows the file with a GIO directory monitor (inotify: no polling and no timer while the panel is
off) and calls on_change(off) only when the state flips. No GTK import here.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from capstan_ui import config as _config

DEFAULT_RUN_DIR = "/run/capstan"
SCREEN_NAME = "screen"


def screen_path() -> Path:
    raw = (_config.get("CAPSTAN_SCREEN_STATE") or "").strip()
    if raw:
        return Path(raw)
    run = (_config.get("CAPSTAN_RUN_DIR") or "").strip() or DEFAULT_RUN_DIR
    return Path(run) / SCREEN_NAME


def read_off(path: Path | None = None) -> bool:
    """True only when the screen file says off (any case, whitespace stripped)."""
    try:
        raw = (path or screen_path()).read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    return raw.strip().lower() == "off"


class PanelWatch:
    def __init__(self, on_change: Callable[[bool], None], path: Path | None = None,
                 reader: Callable[[Path], bool] = read_off) -> None:
        self.path = Path(path) if path is not None else screen_path()
        self.on_change = on_change
        self.reader = reader
        self.off = reader(self.path)
        self._mon = None

    def start(self) -> bool:
        """Watch the file's directory (the file is replaced by rename, so a file monitor would go stale)."""
        try:
            from gi.repository import Gio

            self._mon = Gio.File.new_for_path(str(self.path.parent)).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None)
            self._mon.connect("changed", self._on_dir)
        except Exception:
            self._mon = None
            return False
        self.refresh()     # anything that changed before the monitor was in place
        return True

    def stop(self) -> None:
        if self._mon is not None:
            self._mon.cancel()
            self._mon = None

    def _on_dir(self, _mon, file, other, _event) -> None:  # noqa: ANN001
        names = {os.path.basename(f.get_path() or "") for f in (file, other) if f is not None}
        if self.path.name in names:
            self.refresh()

    def refresh(self) -> bool:
        """Re-read the file; True (and on_change) when the state flipped."""
        off = self.reader(self.path)
        if off == self.off:
            return False
        self.off = off
        self.on_change(off)
        return True
