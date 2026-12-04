"""capstan-sys display verbs for always-on (dimmed idle) mode.

Capstan owns the verbs. They may be missing on a given build, so
every call is allowed to fail: the feature then stays off. This module
never writes brightness or backlight, and never calls power.

  capstan-sys display status          -> JSON {mode, level, dim_level}
  capstan-sys display mode active|dim|off
  capstan-sys display idle-dim <0-100>

Call these only on idle or user events, never from a test without a
mocked runner.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable, Mapping
from typing import Any

MODES = ("active", "dim", "off")
Runner = Callable[..., subprocess.CompletedProcess]

# idle-dim 0 means "do not dim on idle; keep the normal off behaviour".
# A positive value is the backlight percentage capstan-sys should use in dim mode.
DEFAULT_DIM_LEVEL = 20


def parse_status(raw: str | Mapping[str, Any] | None) -> dict[str, Any] | None:
    if isinstance(raw, Mapping):
        data = dict(raw)
    else:
        text = (raw or "").strip()
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict):
        return None
    mode = str(data.get("mode") or "").strip().lower()
    if mode not in MODES:
        return None
    try:
        level = int(data.get("level") or 0)
    except (TypeError, ValueError):
        level = 0
    try:
        dim_level = int(data.get("dim_level") or 0)
    except (TypeError, ValueError):
        dim_level = 0
    return {"mode": mode, "level": max(0, min(100, level)), "dim_level": max(0, min(100, dim_level))}


def _run(argv: list[str], runner: Runner | None = None) -> subprocess.CompletedProcess:
    run = runner or subprocess.run
    return run(argv, check=False, capture_output=True, text=True, timeout=5)


def display_status(runner: Runner | None = None) -> dict[str, Any] | None:
    """Return the status object, or None if the verb is missing or failed."""
    if runner is None and shutil.which("capstan-sys") is None:
        return None
    try:
        proc = _run(["capstan-sys", "display", "status"], runner)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return parse_status(proc.stdout or "")


def display_mode(mode: str, runner: Runner | None = None) -> bool:
    want = (mode or "").strip().lower()
    if want not in MODES:
        return False
    try:
        proc = _run(["capstan-sys", "display", "mode", want], runner)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def display_idle_dim(level: int, runner: Runner | None = None) -> bool:
    n = max(0, min(100, int(level)))
    try:
        proc = _run(["capstan-sys", "display", "idle-dim", str(n)], runner)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        return False
    return proc.returncode == 0
