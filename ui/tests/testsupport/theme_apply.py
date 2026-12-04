"""A fake user home and Settings state for the theme-apply tests."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest import mock

from capstan_settings.state import SettingsState
from capstan_settings.themes import parse_record

from testsupport.paths import BOXED_TOGGLE, dev_themes_dir, layout_theme

THEMES = dev_themes_dir()


IDS = ("modern", "midnight-gold", "tokyo-night", BOXED_TOGGLE)


def records(current="modern", flag=True):
    out = []
    for tid in IDS:
        root = layout_theme(tid)
        if (root / "theme.toml").is_file():
            out.append(parse_record({"id": tid, "name": tid, "path": str(root),
                                     "current": flag and tid == current}))
    return out


class Home:
    """A temp HOME with ~/.config/capstan/theme/current -> a theme dir."""

    def __init__(self, tid="modern"):
        self.td = tempfile.TemporaryDirectory()
        self.home = Path(self.td.name)
        st = self.home / ".config/capstan/theme"
        st.mkdir(parents=True)
        (st / "current").symlink_to(THEMES / tid)
        self.patch = mock.patch.dict(os.environ, {"HOME": str(self.home)})

    def __enter__(self):
        self.patch.start()
        for k in ("CAPSTAN_THEME_DIR", "CAPSTAN_THEME_MODE", "CAPSTAN_THEMES_DIR"):
            os.environ.pop(k, None)
        os.environ["CAPSTAN_THEMES_DIR"] = str(THEMES)
        from capstan_ui import theme
        theme.reload()
        return self

    def __exit__(self, *a):
        self.patch.stop()
        from capstan_ui import theme
        theme.reload()
        self.td.cleanup()

    @property
    def stamp(self):
        return self.home / ".config/capstan/theme/reload"


def state(current="modern", flag=True, home=None):
    jobs = []
    st = SettingsState(runner=lambda *a, **k: None, spawn=jobs.append,
                       player_path=str(Path(home.home) / "player.json") if home else None)
    st.themes = records(current, flag)
    st.page = "theme"
    st.jobs = jobs
    return st
