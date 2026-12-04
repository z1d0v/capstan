"""Read-only view of /run/capstan/bluetooth.json (capstan-bt-codec).

Keys used: connected (bool), codec ("LDAC", "aptX-HD", "aptX", "AAC", "SBC", ...
or null), name, device. Never writes. $CAPSTAN_BLUETOOTH_STATUS overrides the path.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping
from capstan_ui import config as _config

DEFAULT_PATH = Path("/run/capstan/bluetooth.json")


def status_path() -> Path:
    raw = _config.get("CAPSTAN_BLUETOOTH_STATUS")
    if raw:
        return Path(raw).expanduser()
    run = _config.get("CAPSTAN_RUN_DIR")
    return Path(run).expanduser() / "bluetooth.json" if run else DEFAULT_PATH


def codec_label(raw: Any) -> str:
    """Display name for a codec: 'aptX-HD' -> 'aptX HD'; '' when missing / unknown."""
    s = str(raw or "").strip()
    if not s or s.lower() in {"none", "null", "unknown", "?"}:
        return ""
    return s.replace("-", " ").replace("_", " ")


def parse_codec(data: Any) -> str:
    """Codec label of a bluetooth.json object; '' unless a device is connected (when stated)."""
    if not isinstance(data, Mapping):
        return ""
    if data.get("connected") is False:
        return ""
    return codec_label(data.get("codec"))


def load_codec(path: str | os.PathLike | None = None) -> str:
    try:
        return parse_codec(json.loads(Path(path or status_path()).read_text(encoding="utf-8")))
    except (OSError, ValueError, UnicodeDecodeError, TypeError):
        return ""
