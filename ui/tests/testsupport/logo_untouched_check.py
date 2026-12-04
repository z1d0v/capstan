"""Subprocess helper for test_covermatch.BrandMarkTests (keeps the theme
switch out of the test process). Prints one JSON line."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import cairo

theme_dir, covers = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
os.environ["CAPSTAN_CACHE_DIR"] = tempfile.mkdtemp(prefix="logo-check-")

from capstan_ui import covercolor as CC  # noqa: E402
from capstan_ui import style, theme
from capstan_player_ui import render  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402

TONES = sorted(CC.TONES) + ["mode", "v2", "v3"]
calls: list = []
real_w = render.draw_capstan_mark


def spy(cr, x, y, size, fill=None):  # noqa: ANN001
    calls.append((x, y, size, None if fill is None else tuple(fill)[:3]))
    real_w(cr, x, y, size, fill)


render.draw_capstan_mark = spy


def frame(value, on):  # noqa: ANN001
    st = UIState()
    st.cover_match = on
    st.cover_fade.set(value if on else None, 0.0, animate=False)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    calls.clear()
    render.draw_screen(cairo.Context(surf), st)
    surf.flush()
    return bytes(surf.get_data()), list(calls)


def mask(call):  # noqa: ANN001
    x, y, size, _fill = call
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    real_w(cairo.Context(surf), x, y, size, (1, 1, 1))
    surf.flush()
    d = bytes(surf.get_data())
    return [i for i in range(3, len(d), 4) if d[i] == 255]


out = {"checked": 0, "logo_px": 0, "failures": []}
for mode in ("dark", "bright"):
    os.environ["CAPSTAN_THEME_MODE"] = mode
    os.environ["CAPSTAN_THEME_DIR"] = str(theme_dir)
    style.retheme(theme.reload(theme_dir))
    if hasattr(render, "_retheme"):
        render._retheme()
    off, off_calls = frame(None, False)
    if not render.L.HEADER_W:
        # 2026-11-23: no header W on player-ui pages. The check becomes "the
        # logo is never drawn there, cover match on or off".
        out["no_header_w"] = True
        if off_calls:
            out["failures"].append(f"{mode}: header W drawn with cover match off")
        for tone in TONES:
            CC.TONE = tone
            for cv in covers:
                value = CC.cover_color(str(cv))
                if value is None:
                    continue
                _on, on_calls = frame(value, True)
                out["checked"] += 1
                if on_calls:
                    out["failures"].append(f"{mode}/{tone}/{cv.name}: header W drawn")
        continue
    if not off_calls:
        out["failures"].append(f"{mode}: no logo drawn")
        continue
    idx = mask(off_calls[0])
    out["logo_px"] = max(out["logo_px"], len(idx))
    for tone in TONES:
        CC.TONE = tone
        for cv in covers:
            value = CC.cover_color(str(cv))
            if value is None:
                continue
            for t in (1.0, 0.5):  # settled and mid-fade
                on, on_calls = frame(value, True)
                if t < 1.0:
                    st = UIState()
                    st.cover_match = True
                    st.cover_fade.set((0.2, 0.4, 0.8), 0.0, animate=False)
                    st.cover_fade.set(value, 0.0)
                    st.cover_fade.start = __import__("time").monotonic() - st.cover_fade.duration * 0.4
                    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
                    calls.clear()
                    render.draw_screen(cairo.Context(surf), st)
                    surf.flush()
                    on, on_calls = bytes(surf.get_data()), list(calls)
                out["checked"] += 1
                if on_calls != off_calls:
                    out["failures"].append(f"{mode}/{tone}/{cv.name}/t{t}: draw_capstan_mark {on_calls} != {off_calls}")
                    continue
                bad = sum(1 for i in idx if on[i - 3:i + 1] != off[i - 3:i + 1])
                if bad:
                    out["failures"].append(f"{mode}/{tone}/{cv.name}/t{t}: {bad} logo pixels differ")
print(json.dumps(out))
