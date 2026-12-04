"""Wi-Fi and Bluetooth auto turn-off (capstan-radio-autooff): read the switches, flip one, mark a radio in use.

The daemon (root) publishes the switches in /run/capstan/radio-autooff.json:
  {"available": true, "idle_min": 10, "wifi": {"auto_off": true, ...}, "bluetooth": {"auto_off": false, ...}}
A missing file means the package isn't installed (or its daemon never ran): the rows are omitted.
A switch goes through `capstan-radio-autooff set wifi|bluetooth on|off` (it re-runs itself with sudo -n; the
capstan group may). Showing a radio's page touches /run/capstan/radio-hold/<radio>.settings, which the daemon
counts as use, so the radio doesn't turn itself off while its page is looked at. Nothing here ever switches a
radio on.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

STATUS_NAME = "radio-autooff.json"
HOLD_DIR_NAME = "radio-hold"
CLI = "capstan-radio-autooff"
RADIOS = ("wifi", "bluetooth")
DEFAULT_IDLE_MIN = 10

Runner = Callable[..., subprocess.CompletedProcess]


def status_path() -> Path:
    from .sources import run_dir

    return run_dir() / STATUS_NAME


def hold_dir() -> Path:
    from .sources import run_dir

    return run_dir() / HOLD_DIR_NAME


def read_status(path: str | Path | None = None) -> dict[str, Any]:
    """{"available": True, "idle_min": 10, "wifi": bool, "bluetooth": bool}, or {} when unavailable."""
    try:
        raw = json.loads(Path(path or status_path()).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or not raw.get("available"):
        return {}
    out: dict[str, Any] = {"available": True}
    try:
        out["idle_min"] = max(1, int(round(float(raw.get("idle_min") or DEFAULT_IDLE_MIN))))
    except (TypeError, ValueError):
        out["idle_min"] = DEFAULT_IDLE_MIN
    for radio in RADIOS:
        block = raw.get(radio)
        if isinstance(block, dict) and isinstance(block.get("auto_off"), bool):
            out[radio] = block["auto_off"]
    return out


def set_auto_off(radio: str, on: bool, runner: Runner | None = None) -> dict[str, Any]:
    """Flip one switch. Returns the CLI's JSON reply, or {"ok": False, "error": ...}."""
    if radio not in RADIOS:
        return {"ok": False, "error": f"unknown radio {radio!r}"}
    run = runner or subprocess.run
    try:
        r = run([CLI, "set", radio, "on" if on else "off"], check=False, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or r.stdout or f"exit {r.returncode}").strip()[-200:]}
    try:
        reply = json.loads(r.stdout or "{}")
    except ValueError:
        reply = {}
    return reply if isinstance(reply, dict) else {"ok": True}


def touch_hold(radio: str, directory: str | Path | None = None) -> bool:
    """Mark `radio` as in use right now (the daemon counts a hold younger than 120 s as use)."""
    if radio not in RADIOS:
        return False
    d = Path(directory) if directory else hold_dir()
    if not d.is_dir():
        return False   # the daemon makes the directory; without it there is nothing to tell
    path = d / f"{radio}.settings"
    try:
        tmp = d / f"{radio}.settings.tmp{os.getpid()}"
        tmp.write_text("")
        os.replace(tmp, path)
        return True
    except OSError:
        return False
