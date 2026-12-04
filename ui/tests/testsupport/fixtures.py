"""The synthetic Music tree built by tests/make_fixtures.py."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

MUSIC = Path(__file__).resolve().parents[1] / "Music"


def ensure_fixtures() -> None:
    if not (MUSIC / "Mirel Davanzo").exists():
        subprocess.check_call([sys.executable, str(Path(__file__).resolve().parents[1] / "make_fixtures.py")])
