"""Locate shipped theme trees and the capstan-theme CLI without machine paths."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
UI_ROOT = TESTS.parent
REPO_ROOT = UI_ROOT.parent
FIXTURES = TESTS / "fixtures" / "themes"


def shipped_theme(name: str) -> Path | None:
    """Return the directory of a named theme, or None.

    Search order: $CAPSTAN_THEMES_DIR/<name>, the combined Capstan repo
    package tree (../packages/capstan-theme-<name>/theme), then the
    colour/layout fixtures under tests/fixtures/themes.
    """
    env = os.environ.get("CAPSTAN_THEMES_DIR")
    if env:
        p = Path(env) / name
        if p.is_dir():
            return p
    pkg = REPO_ROOT / "packages" / f"capstan-theme-{name}"
    for sub in ("theme", "files"):
        cand = pkg / sub
        if cand.is_dir() and (cand / "theme.toml").is_file():
            return cand
    fx = FIXTURES / name
    if fx.is_dir():
        return fx
    return None


def theme_cli() -> Path | None:
    found = shutil.which("capstan-theme")
    if found:
        return Path(found)
    p = REPO_ROOT / "packages" / "capstan-theme" / "capstan-theme"
    return p if p.is_file() else None


def repo_packages() -> Path:
    """packages/ of the combined Capstan repo: $CAPSTAN_REPO, the tree this
    ui/ sits in (public layout), or a capstan-repo checkout next to the dev
    tree. Returns a path that may not exist (callers skip on that)."""
    env = os.environ.get("CAPSTAN_REPO")
    cands = [Path(env) / "packages"] if env else []
    cands += [REPO_ROOT / "packages", REPO_ROOT.parent / "capstan-repo" / "packages"]
    for c in cands:
        if c.is_dir():
            return c
    return cands[0]


def dev_themes_dir() -> Path:
    """The full theme collection the dev tree renders against (modern,
    Midnight Gold, Tokyo Night, ...): $CAPSTAN_PREVIEW_THEMES, else a themes/
    directory beside this tree that holds theme trees (<name>/theme.toml). May not exist; callers skip on that.
    In the public repo the sibling themes/ is the palette generator, not a theme collection: that one does not
    count (the tests would run against no themes and fail instead of skipping)."""
    env = os.environ.get("CAPSTAN_PREVIEW_THEMES")
    if env:
        return Path(env)
    cand = UI_ROOT.parent / "themes"
    if cand.is_dir() and any(cand.glob("*/theme.toml")):
        return cand
    return cand / "no-theme-trees"


def dev_theme(name: str) -> Path:
    """dev_themes_dir()/<name>; may not exist (check for theme.toml)."""
    return dev_themes_dir() / name


# The boxed / toggle-style layout (square outlined tiles, list switches) is
# covered by this fixture since retro-82 was dropped (0.8.0); Atlas liner is
# the theme that will ship that layout.
BOXED_TOGGLE = "boxed-toggle"


def layout_theme(name: str) -> Path:
    """dev_theme(name) when the dev collection has it, else the test fixture of
    that name (tests/fixtures/themes; e.g. boxed-toggle). May not exist
    (check for theme.toml)."""
    dev = dev_theme(name)
    if (dev / "theme.toml").is_file():
        return dev
    fx = FIXTURES / name
    return fx if (fx / "theme.toml").is_file() else dev


def recipes_dir() -> Path:
    """Package recipes of the system layer: $CAPSTAN_RECIPES, else a recipes/
    directory beside this tree. May not exist; callers skip on that."""
    env = os.environ.get("CAPSTAN_RECIPES")
    return Path(env) if env else UI_ROOT.parent / "recipes"


def capstan_repo() -> Path:
    """Root of the combined Capstan repo (see repo_packages()); may not exist."""
    return repo_packages().parent
