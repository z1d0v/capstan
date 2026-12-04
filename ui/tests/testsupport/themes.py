"""Throw-away theme trees for tests: TOML fixtures and context managers that load them."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from capstan_ui import style, theme

from testsupport.paths import dev_theme, repo_packages, shipped_theme

PAD_TOML = """
[theme]
id = "pad-test"
name = "pad-test"
[layout]
control_style = "pads"
type_offset = 4
button_style = "bezel"
"""


TOGGLE_TOML = """
[theme]
id = "toggle-test"
name = "toggle-test"
[layout]
control_style = "toggle"
type_offset = 0
button_style = "bezel"
"""


@contextmanager
def load_toml(text: str):
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR")
    old = {k: os.environ.get(k) for k in keys}
    td = tempfile.TemporaryDirectory()
    root = Path(td.name) / "theme"
    root.mkdir()
    (root / "theme.toml").write_text(text)
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    try:
        style.retheme(theme.reload(root))
        yield theme.current()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())
        td.cleanup()


PLEX_DIR = repo_packages() / "capstan-theme-midnight-gold" / "theme" / "fonts"


DEJAVU_TOML = """
[theme]
id = "dejavu-test"
name = "dejavu-test"
[layout]
control_style = "toggle"
type_offset = 0
"""


PLEX_TOML = """
[theme]
id = "plex-test"
name = "plex-test"
[layout]
control_style = "pads"
type_offset = 4
[fonts]
family = "IBM Plex Sans"
body_weight = 400
title_weight = 500
content_weight = 300
"""


@contextmanager
def themed(text: str, fonts: Path | None = None):
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR", "CAPSTAN_THEME_CACHE")
    old = {k: os.environ.get(k) for k in keys}
    td = tempfile.TemporaryDirectory()
    root = Path(td.name) / "theme"
    root.mkdir()
    (root / "theme.toml").write_text(text)
    if fonts is not None and fonts.is_dir():
        shutil.copytree(fonts, root / "fonts")
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    os.environ["CAPSTAN_THEMES_DIR"] = td.name
    os.environ["CAPSTAN_THEME_CACHE"] = "off"
    try:
        th = theme.reload(root)
        theme.register_fonts(th)
        style.retheme(th)
        from capstan_player_ui import render
        render._LINE_H_CACHE.clear()
        render._LAYOUT_CACHE.clear()
        yield th
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())
        td.cleanup()


# Shipped themes from the combined repo when it is next to this tree, else fixtures.
EXTRA_ROOTS = [repo_packages()]


THEME_IDS = ("midnight-gold", "boxed-toggle", "tokyo-night")   # boxed-toggle: tests/fixtures


def theme_dirs() -> list[Path]:
    out = []
    for tid in THEME_IDS:
        found = None
        for root in EXTRA_ROOTS:
            for sub in ("theme", "files"):
                cand = root / f"capstan-theme-{tid}" / sub
                if (cand / "theme.toml").is_file():
                    found = cand
                    break
            if found:
                break
        found = found or shipped_theme(tid)
        if found is not None and found.is_dir():
            out.append(found)
    return out


@contextmanager
def theme_dir(root: Path):
    keys = ("CAPSTAN_THEME_DIR", "CAPSTAN_THEMES_DIR")
    old = {k: os.environ.get(k) for k in keys}
    os.environ["CAPSTAN_THEME_DIR"] = str(root)
    os.environ["CAPSTAN_THEMES_DIR"] = str(root.parent)
    try:
        style.retheme(theme.reload(root))
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        style.retheme(theme.reload())


LIST = PAD_TOML + 'text_size = "small"\nsettings_style = "list"\n[fonts]\ncontent_weight = 300\n'


MODERN = dev_theme("modern")


@contextmanager
def modern(size: str = "medium", bump: int = 3):
    """The real modern theme (Inter) at a text size + bump; skipped if absent."""
    import re
    import shutil
    import tempfile

    from capstan_ui import style, theme
    if not (MODERN / "theme.toml").is_file():
        raise unittest.SkipTest("modern theme not on this box")
    td = tempfile.TemporaryDirectory()
    dst = Path(td.name) / "modern"
    shutil.copytree(MODERN, dst, symlinks=True)
    t = (dst / "theme.toml").read_text()
    t = re.sub(r'^text_size\s*=\s*"[^"]*"', f'text_size = "{size}"', t, count=1, flags=re.M)
    t = re.sub(r'^\[layout\]\s*$', f'[layout]\ntype_bump = {bump}', t, count=1, flags=re.M)
    (dst / "theme.toml").write_text(t)
    old = os.environ.get("CAPSTAN_THEME_DIR")
    os.environ["CAPSTAN_THEME_DIR"] = str(dst)
    try:
        th = theme.reload(dst)
        theme.register_fonts(th)
        style.retheme(th)
        yield th
    finally:
        if old is None:
            os.environ.pop("CAPSTAN_THEME_DIR", None)
        else:
            os.environ["CAPSTAN_THEME_DIR"] = old
        style.retheme(theme.reload())
        td.cleanup()
