"""Measure the visible (ink) gaps of the volume HUD from a render."""
from __future__ import annotations

import cairo

S = 4  # render scale: 0.25 px resolution
THRESH = 24


def render(osd, look, view, scale=S):
    w, h = osd.panel_size(view)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * scale, h * scale)
    cr = cairo.Context(surf)
    cr.scale(scale, scale)
    osd.draw_volume_hud(cr, view, w, h, look=look)
    surf.flush()
    return surf, w, h


def _dev(look, thresh=THRESH):
    p = tuple(round(c * 255) for c in look.panel[:3])
    def f(data, stride, x, y):
        o = y * stride + 4 * x
        return max(abs(data[o + 2] - p[0]), abs(data[o + 1] - p[1]), abs(data[o] - p[2])) > thresh
    return f


def _runs(flags):
    out, start = [], None
    for i, v in enumerate(flags + [False]):
        if v and start is None:
            start = i
        if not v and start is not None:
            out.append((start, i)); start = None
    return out


def measure(osd, look, view, scale=S):
    """Gaps in design px: dict top, bottom, left, right (+ tag_top, tag_below for BT)."""
    surf, w, h = render(osd, look, view, scale)
    data, stride = surf.get_data(), surf.get_stride()
    dev = _dev(look, 6)      # panel-vs-track contrast is low in dark themes
    ink = _dev(look, THRESH)
    W, H = w * scale, h * scale
    cx = W // 2
    col = _runs([dev(data, stride, cx, y) for y in range(H)])
    # col[0] is the panel border at the very top; col[-1]... number is below the track.
    res = {}
    first = 1 if col and col[0][0] == 0 else 0
    px, py, pw, ph = osd.volume_pill_rect(w, h)
    # Track top: measured at the centre column; for the BT variant the tag
    # covers that column, so the track rect is used.
    res["top"] = (py if view.bt else col[first][0] / scale)
    track_top = int(round(py * scale))
    # Ink rows in the central columns; the rounded border band at the panel
    # bottom/top is excluded by ignoring the outer 7 px.
    band = range(cx - 12 * scale, cx + 12 * scale)
    lim_lo, lim_hi = 7 * scale, H - 7 * scale
    rows = [lim_lo <= y < lim_hi and any(ink(data, stride, x, y) for x in band) for y in range(H)]
    rr = _runs(rows)
    below = [r for r in rr if r[0] >= track_top + ph * scale]
    res["bottom"] = (H - below[-1][1]) / scale if below else None
    # sides: scan the row through the track centre
    y = int((py + ph / 2) * scale)
    row = _runs([dev(data, stride, x, y) for x in range(W)])
    res["left"] = row[1][0] / scale
    res["right"] = (W - row[-2][1]) / scale
    if view.bt:
        tag = [r for r in rr if r[1] <= track_top]
        # tag ink rows sit between the border band and the track top
        res["tag_top"] = tag[0][0] / scale if tag else None
        res["tag_below"] = (track_top - tag[-1][1]) / scale if tag else None
    return res
