"""Shared player mode state (`library` vs `streaming`) between Quick Settings and Player UI.

Stored in `$XDG_RUNTIME_DIR/capstan/player-mode.json` (tmpfs; resets cleanly to
`library` on reboot so cold boot is always offline-first). Overridable via
`CAPSTAN_PLAYER_MODE_FILE` for tests.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from . import config as _config

MODES = ("library", "streaming")
SERVICES = ("tidal", "qobuz")


def _runtime_dir() -> Path:
    xdg = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    return Path(xdg) if xdg else Path("/run/user") / str(os.getuid())


def mode_path() -> Path:
    env = (_config.get("CAPSTAN_PLAYER_MODE_FILE") or "").strip()
    if env:
        return Path(env)
    return _runtime_dir() / "capstan" / "player-mode.json"


def stream_sock_path() -> Path:
    env = (_config.get("CAPSTAN_STREAM_SOCK") or "").strip()
    if env:
        return Path(env)
    return _runtime_dir() / "capstan-stream" / "stream.sock"


def streaming_available() -> bool:
    """True when the optional capstan-stream daemon socket is present."""
    try:
        p = stream_sock_path()
        return p.exists() or p.is_socket()
    except OSError:
        return False


def load(path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else mode_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except (OSError, json.JSONDecodeError):
        raw = {}
    mode = str(raw.get("mode") or "library").strip().lower()
    if mode not in MODES:
        mode = "library"
    svc = str(raw.get("service") or "tidal").strip().lower()
    if svc not in SERVICES:
        svc = "tidal"
    return {"mode": mode, "service": svc, "ts": float(raw.get("ts") or 0.0)}


def save(mode: str, service: str | None = None, path: str | os.PathLike | None = None) -> dict[str, Any]:
    target = Path(path) if path else mode_path()
    cur = load(target)
    m = str(mode or "library").strip().lower()
    if m not in MODES:
        m = "library"
    s = str(service).strip().lower() if service is not None else cur["service"]
    if s not in SERVICES:
        s = cur["service"]
    data = {"mode": m, "service": s, "ts": time.time()}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except OSError:
        pass
    return data
