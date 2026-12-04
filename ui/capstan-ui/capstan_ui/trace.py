"""Diagnostic trace for the player UI (regress-20261123), off by default.

CAPSTAN_TRACE=1 in the environment of capstan-player-ui prints one line per
touch (begin / end / fired / cancel / long-press), per draw (screen, damaged
area, ms) and per play-state change (with its source) to stderr, which the
user service sends to the journal:

  capstan-trace: <kind> t=<monotonic ms> key=value ...

Values are short UI facts only (screen, hit id, album title, coordinates);
nothing from the network or the radio settings is ever logged. With the
variable unset every call returns at once.
"""
from __future__ import annotations

import sys
import time
from capstan_ui import config as _config

_ON: bool | None = None


def enabled() -> bool:
    global _ON
    if _ON is None:
        _ON = _config.get("CAPSTAN_TRACE", "").strip().lower() in ("1", "true", "yes", "on")
    return _ON


def set_enabled(value: bool | None) -> None:
    """Tests: force on/off (None: read the environment again)."""
    global _ON
    _ON = value


def _fmt(v) -> str:  # noqa: ANN001
    if isinstance(v, float):
        return f"{v:.1f}"
    if isinstance(v, (tuple, list)):
        return ",".join(_fmt(x) for x in v)
    s = "" if v is None else str(v)
    s = s.replace("\n", " ")
    if len(s) > 60:
        s = s[:59] + "~"
    return f'"{s}"' if (" " in s or not s) else s


def log(kind: str, **fields) -> str:
    """Write one trace line; returns it ("" when off)."""
    if not enabled():
        return ""
    line = f"capstan-trace: {kind} t={time.monotonic() * 1000.0:.1f}"
    for k, v in fields.items():
        line += f" {k}={_fmt(v)}"
    try:
        print(line, file=sys.stderr, flush=True)
    except Exception:
        pass
    return line
