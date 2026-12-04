"""Small JSON preference files under ~/.config/capstan-player.

Shared by homeprefs and playerprefs: where the file lives (an environment
override, else XDG_CONFIG_HOME or ~/.config), a read that treats a missing
or broken file as empty, and an atomic write (tmp + rename) so file watchers
never see half a file. What gets written stays with each caller.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def config_path(env_var: str, file_name: str) -> Path:
    override = (os.environ.get(env_var) or "").strip()
    if override:
        return Path(os.path.expanduser(override))
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "capstan-player" / file_name


def read_json(target: Path) -> Any:
    """The parsed file, or {} when it is missing or unreadable."""
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(target: Path, data: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
