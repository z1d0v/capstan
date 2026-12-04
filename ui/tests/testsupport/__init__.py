"""Shared helpers for the Capstan UI test suite.

Theme loaders and fixture TOML, fakes for the system services the UI talks
to, pixel and layout probes, and the paths of trees that may sit beside this
one (see ``paths``). Nothing here is a test; unittest discovery skips this
package because its modules are not named ``test_*.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path

_UI_ROOT = Path(__file__).resolve().parents[2]
for _pkg in ("capstan-ui", "capstan-player", "capstan-widgets", "capstan-shell", "capstan-settings"):
    _p = str(_UI_ROOT / _pkg)
    if _p not in sys.path:
        sys.path.append(_p)
