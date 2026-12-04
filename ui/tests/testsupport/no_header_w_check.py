"""Subprocess helper for test_header_w (keeps the theme switch out
of the test process). argv: theme_dir mode. Prints one JSON line."""
from __future__ import annotations

import json
import os
import sys
import tempfile

import cairo

theme_dir, mode = sys.argv[1], sys.argv[2]
os.environ["CAPSTAN_THEME_DIR"] = theme_dir
os.environ["CAPSTAN_THEME_MODE"] = mode
os.environ["CAPSTAN_CACHE_DIR"] = tempfile.mkdtemp(prefix="nohw-")

from capstan_ui import style, theme
from capstan_player_ui import render  # noqa: E402
from capstan_player_ui import pages as P  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402

style.retheme(theme.reload(theme_dir))
if hasattr(render, "_retheme"):
    render._retheme()

calls: list = []
real_w = render.draw_capstan_mark


def spy(cr, x, y, size, fill=None):  # noqa: ANN001
    calls.append((P.__name__, x, y, size))
    real_w(cr, x, y, size, fill)


render.draw_capstan_mark = spy
SCREENS = [s for s in (
    "SCREEN_PLAYER", "SCREEN_LIBRARY", "SCREEN_ALBUM", "SCREEN_SEARCH", "SCREEN_QUEUE",
    "SCREEN_SOUND", "SCREEN_EQ", "SCREEN_EQ_PRESETS", "SCREEN_PHASE", "SCREEN_VINYL",
) if hasattr(P, s)]
out = {"screens": 0, "failures": [], "header_ink": 0}
for name in SCREENS:
    st = UIState()
    st.nav.screen = getattr(P, name)
    st.lib.available = True
    st.lib.albums = [{"artist": "A", "title": "T", "letter": "A", "art": ""}]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    calls.clear()
    try:
        render.draw_screen(cairo.Context(surf), st)
    except Exception as e:  # noqa: BLE001
        out["failures"].append(f"{name}: {type(e).__name__}: {e}")
        continue
    out["screens"] += 1
    if calls:
        out["failures"].append(f"{name}: draw_capstan_mark called {calls}")
    if any(r == "home-w" for r, _b in st.lib.hits):
        out["failures"].append(f"{name}: home-w hit present")
print(json.dumps(out))
