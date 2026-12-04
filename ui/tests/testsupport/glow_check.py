"""Subprocess helper for test_covermatch.GlowTests (keeps the theme switch
out of the test process). Prints one JSON line.

For both modes and every cover, TONE v3 with V3_GLOW on:
  * the glow tile is cached with the colour and the glow is actually painted;
  * every background pixel (fill + glow) keeps each text role's contrast
    target (covercolor.glow_targets), measured on the 8-bit rendered pixels;
  * the header band (title, W mark) is identical with the glow on and off;
  * the Capstan brand mark: draw_capstan_mark calls and every full-alpha logo pixel identical
    with cover match + glow versus cover match off."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import cairo

theme_dir, covers = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
os.environ["CAPSTAN_CACHE_DIR"] = tempfile.mkdtemp(prefix="glow-check-")

from capstan_ui import covercolor as CC  # noqa: E402
from capstan_ui import style, theme
from capstan_player_ui import render  # noqa: E402
from capstan_player_ui.model import UIState  # noqa: E402
from capstan_widgets.data import NowPlaying  # noqa: E402

calls: list = []
real_w = render.draw_capstan_mark


def spy(cr, x, y, size, fill=None):  # noqa: ANN001
    calls.append((x, y, size, None if fill is None else tuple(fill)[:3]))
    real_w(cr, x, y, size, fill)


render.draw_capstan_mark = spy


def state(cover, value, on):  # noqa: ANN001
    st = UIState(np=NowPlaying(status="Playing", playing=True, title="Glow", artist="Check", album="Cover"))
    st.art_path = str(cover)
    st.cover_match = on
    st.cover_fade.set(value if on else None, time.monotonic(), animate=False)
    return st


def frame(st):  # noqa: ANN001
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    calls.clear()
    render.draw_screen(cairo.Context(surf), st)
    surf.flush()
    return bytes(surf.get_data()), list(calls)


def background(st, glow: bool):  # noqa: ANN001
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
    with render._CoverPalette(render.cover_palette_for(st)):
        render._COVER_GLOW = render._glow_for(st) if glow else None
        painted = render._COVER_GLOW is not None
        try:
            render._paint_full_bg(cairo.Context(surf))
        finally:
            render._COVER_GLOW = None
    surf.flush()
    return bytes(surf.get_data()), surf.get_stride(), painted


def logo_mask(call):  # noqa: ANN001
    x, y, size, _fill = call
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    real_w(cairo.Context(surf), x, y, size, (1, 1, 1))
    surf.flush()
    d = bytes(surf.get_data())
    return [i for i in range(3, len(d), 4) if d[i] == 255]


out = {"checked": 0, "glow_painted": 0, "glow_px": 0, "worst": 99.0, "logo_px": 0, "failures": []}
CC.TONE = "v3"
CC.V3_GLOW = True
for mode in ("dark", "bright"):
    os.environ["CAPSTAN_THEME_MODE"] = mode
    os.environ["CAPSTAN_THEME_DIR"] = str(theme_dir)
    style.retheme(theme.reload(theme_dir))
    if hasattr(render, "_retheme"):
        render._retheme()
    for cv in covers:
        value = CC.cover_color(str(cv))
        if value is None:
            continue
        out["checked"] += 1
        tag = f"{mode}/{cv.name}"
        if CC.glow_lookup(str(cv)) is None:
            out["failures"].append(f"{tag}: no glow tile cached with the colour")
            continue
        st = state(cv, value, True)
        flat, stride, _p = background(st, False)
        glow, _s, painted = background(st, True)
        if not painted:
            out["failures"].append(f"{tag}: glow not painted")
            continue
        out["glow_painted"] += 1
        head = int((float(render.L.TITLE_Y) + float(render.L.W_SIZE) + 8.0)) * stride
        if glow[:head] != flat[:head]:
            out["failures"].append(f"{tag}: glow reaches the header band")
        targets = CC.glow_targets(value, mode == "dark")
        seen = {}
        for i in range(head, len(glow), 4):
            if glow[i:i + 3] != flat[i:i + 3]:
                seen[glow[i:i + 3]] = 1
        out["glow_px"] = max(out["glow_px"], len(seen))
        for px in seen:
            c = (px[2] / 255.0, px[1] / 255.0, px[0] / 255.0)   # BGRx
            for role, t in targets:
                r = CC.contrast(role, c) / t
                out["worst"] = min(out["worst"], r)
                if r < 0.999:
                    out["failures"].append(f"{tag}: role {CC.to_hex(role)} {CC.contrast(role, c):.2f} < {t:.2f}")
                    break
        on, on_calls = frame(st)
        off, off_calls = frame(state(cv, None, False))
        if not render.L.HEADER_W:   # 2026-11-23: no header W on player-ui pages
            out["no_header_w"] = True
            if on_calls or off_calls:
                out["failures"].append(f"{tag}: header W drawn")
            continue
        if not off_calls or on_calls != off_calls:
            out["failures"].append(f"{tag}: draw_capstan_mark {on_calls} != {off_calls}")
            continue
        idx = logo_mask(off_calls[0])
        out["logo_px"] = max(out["logo_px"], len(idx))
        bad = sum(1 for i in idx if on[i - 3:i + 1] != off[i - 3:i + 1])
        if bad:
            out["failures"].append(f"{tag}: {bad} logo pixels differ")
out["failures"] = out["failures"][:20]
print(json.dumps(out))
