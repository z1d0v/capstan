"""Cairo drawing for the library view: tabs, album grid with A–Z rail,
artists list, artist page, album page, playlist page, and the mini player.

Same rules as the player: lowercase labels (sentence case in list-style
themes, case.py), cream text, gold as the only
accent (active tab gold and slightly bolder, never underlined), thin solid
lines, no '...' anywhere. Every tappable thing is recorded in st.lib.hits
while drawing, so taps land exactly on what is shown.
"""
from __future__ import annotations


from capstan_ui.typography import PAGE_CONTENT_DY, T
from capstan_ui import icons as theme_icons
from capstan_ui import look

import math
from typing import Any

from capstan_library.formats import UNSUPPORTED_NOTE
from capstan_ui.theme import to_hex
from capstan_ui.style import strip_ellipsis
from capstan_ui.style import (
    BORDER_THIN,
    DARK_BAR,
    FG,
    FULL_BG,
    GOLD,
    GOLD_TEXT,
    on_accent,
    MUTED,
    RED,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    STROKE,
    TEAL_BORDER,
    TILE_BG,
    assert_no_ellipsis,
    set_source,
)

from . import empty as E
from . import layout as L
from .case import ui
from .library import LETTERS, MORE, SORTS, TOP_TITLE, count_label, fit_bio, sub_line
from .model import EMPTY_VALUE, UIState, fmt_time
from .pages import SCREEN_ALBUM, SCREEN_ARTIST, SCREEN_LIBRARY, SCREEN_PLAYLIST, SCREEN_SEARCH, SCREEN_TITLES
from capstan_ui.display_trim import display_name, track_titles
from .render import META_SPACING, PARA_SPACING, SEMI, TITLE_SPACING, line_advance, line_height, _chrome, _fit, _hline, _layout, _para, _pango, _text, _width, load_art
from capstan_ui import config as _config

DIM = MUTED
TABS_Y = L.TITLE_Y + PAGE_CONTENT_DY

from . import geometry_library as G  # noqa: E402
from .geometry_library import (  # noqa: E402, F401 (re-exported for callers of render_library)
    CONTENT_TOP,
    GRID_COLS,
    GRID_GAP,
    PL_COVER,
    _body_line_h,
    album_cell_h,
    artist_line_ys,
    artist_row_h,
    content_bottom,
    grid_labels,
    playlist_cell_h,
    rail_letter_at,
    rail_ring_radius,
    rail_width,
)

# Taller mini-player: title/body type, bigger art, sits above the home indicator.
# When nothing is playing the box is hidden and lists extend to the tab bar.
MINI_H = L.MINI_H
MINI = L.MINI
CONTENT_BOTTOM = MINI[1] - SPACE_M


RAIL_W = 36
GRID_W = L.INNER_W - RAIL_W - 12
COVER = (GRID_W - GRID_GAP * (GRID_COLS - 1)) // GRID_COLS


ARTIST_ROW_H = 96  # updated in _apply_library_metrics
ARTIST_THUMB = 64
PAGE_TOP = L.TITLE_Y + PAGE_CONTENT_DY
# Album and playlist pages: round play + outline shuffle in the details column, bottom
# aligned with the cover. 88 design px = 44 logical px hit targets.
ALBUM_BTN_HIT = 88
ALBUM_PLAY_D = 88
ALBUM_BTN_GAP = SPACE_M


def _hit(st: UIState, rid: str, r: tuple[float, float, float, float]) -> None:
    x, y, w, h = r
    top, bottom = st.lib.clip
    if y + h < top or y > bottom:
        return
    y0, y1 = max(y, top), min(y + h, bottom)
    st.lib.hits.append((rid, (x, y0, w, y1 - y0)))


_ICON_CACHE: dict[tuple[str, int], Any] = {}
_WRAP_CACHE: dict[tuple, tuple[str, ...]] = {}


def theme_icon(name: str) -> str:
    """Resolved theme PNG for a contract icon, including tokyo-night fallback.
    The painter recolours it with a theme token, so inherited glyphs are safe."""
    try:
        from capstan_ui import icons

        p = icons.path_for(name)
        return str(p) if p is not None else ""
    except Exception:
        return ""


def _paint_icon(cr, path: str, cx: float, cy: float, size: float, alpha: float = 1.0) -> bool:
    import cairo

    key = (path, int(size))
    if key not in _ICON_CACHE:
        try:
            src = cairo.ImageSurface.create_from_png(path)
            n = max(1, int(size))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
            c = cairo.Context(surf)
            c.scale(n / max(1, src.get_width()), n / max(1, src.get_height()))
            c.set_source_surface(src, 0, 0)
            c.paint()
            _ICON_CACHE[key] = surf
        except Exception:
            _ICON_CACHE[key] = None
    surf = _ICON_CACHE[key]
    if surf is None:
        return False
    cr.set_source_surface(surf, cx - size / 2, cy - size / 2)
    cr.paint_with_alpha(alpha)
    return True


def draw_glyph(cr, name: str, cx: float, cy: float, size: float, color=None) -> None:
    """Thin-line vector icon in a theme color: album (disc), artist (head and
    shoulders), search (magnifier). Used when the theme ships no icon."""
    color = DIM if color is None else color
    cr.new_path()
    set_source(cr, color)
    cr.set_line_width(max(BORDER_THIN, STROKE))
    r = size / 2
    if name == "album":
        cr.arc(cx, cy, r * 0.92, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy, r * 0.22, 0, 2 * math.pi)
        cr.fill()
    elif name == "artist":
        cr.arc(cx, cy - r * 0.32, r * 0.34, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(cx, cy + r * 0.95, r * 0.72, math.pi * 1.12, math.pi * 1.88)
        cr.stroke()
    elif name == "search":
        cr.arc(cx - r * 0.18, cy - r * 0.18, r * 0.55, 0, 2 * math.pi)
        cr.stroke()
        cr.move_to(cx + r * 0.22, cy + r * 0.22)
        cr.line_to(cx + r * 0.8, cy + r * 0.8)
        cr.stroke()
    cr.new_path()


def _frames() -> bool:
    try:
        from capstan_ui import look

        return look.frames()
    except Exception:
        return True


def placeholder(cr, x: float, y: float, size: float, kind: str = "album") -> None:
    """Themed stand-in for missing cover art: the theme background token with
    the theme's own album, artist, track or playlist icon when it ships one,
    otherwise the quiet outline glyph in the muted text token. Calm on
    purpose: no text, no accent. A frameless theme ([look] frames = false)
    gets a softly filled tile instead, so a missing cover still reads as a
    square in a covers-only grid."""
    cx, cy = x + size / 2, y + size / 2
    name = kind if kind in ("album", "artist", "track", "playlist") else "album"
    if not _frames():
        from capstan_ui import look

        set_source(cr, look.group_fill())
        cr.rectangle(x, y, size, size)
        cr.fill()
        theme_icons.paint(cr, name, cx, cy, max(16.0, size * 0.26), DIM, fit="ink")
        return
    set_source(cr, FULL_BG)
    cr.rectangle(x, y, size, size)
    cr.fill()
    theme_icons.paint(cr, name, cx, cy, max(16.0, size * 0.42), DIM, fit="ink")


def _cover(cr, path: str, x: float, y: float, size: float, frame: bool = True, kind: str = "album") -> None:
    # Decoded once at its size in screen pixels and copied 1:1 on a whole
    # pixel (no per-frame resampling under the window's 1.333 scale).
    from .pixels import blit, pixel_scale

    p = pixel_scale(cr)
    n = max(1, int(round(size * p))) if p > 0 else int(size)
    surf = load_art(path, n) if path else None
    if surf is not None and p > 0:
        cr.save()
        blit(cr, surf, x, y, p)
        cr.restore()
    elif surf is not None:
        cr.set_source_surface(surf, x, y)
        cr.paint()
    else:
        placeholder(cr, x, y, size, kind)
    if frame:
        cr.new_path()
        set_source(cr, GOLD if surf is not None else TEAL_BORDER)
        cr.set_line_width(BORDER_THIN)
        cr.rectangle(x + 0.5, y + 0.5, size - 1, size - 1)
        cr.stroke()


def _mosaic(cr, arts: list[str], x: float, y: float, size: float) -> None:
    half = (size - 2) / 2
    for i in range(4):
        cx = x + (i % 2) * (half + 2)
        cy = y + (i // 2) * (half + 2)
        _cover(cr, arts[i] if i < len(arts) else "", cx, cy, half)


def _wrap_lines(text: str, size: int, max_w: float, max_lines: int, weight: int = 400) -> list[str]:
    """Word-wrap into at most max_lines; the last line is shortened by words."""
    key = (text, size, max_w, max_lines, weight)
    hit = _WRAP_CACHE.get(key)
    if hit is not None:
        return list(hit)
    words = strip_ellipsis(text).split()
    lines: list[str] = []
    cur = ""
    for i, w in enumerate(words):
        trial = f"{cur} {w}".strip()
        if _width(trial, size, weight) <= max_w + 0.5 or not cur:
            cur = trial
            continue
        lines.append(cur)
        cur = w
        if len(lines) == max_lines - 1:
            cur = " ".join(words[i:])
            break
    if cur:
        lines.append(_fit(cur, size, max_w, weight) if len(lines) == max_lines - 1 or _width(cur, size, weight) > max_w else cur)
    out = lines[:max_lines]
    assert_no_ellipsis(out, "library")
    _WRAP_CACHE[key] = tuple(out)
    return out


# --- shared pieces ---------------------------------------------------------------

# Mini-player button: only its horizontal position moves. By default its ink right
# edge is aligned with the time's ink right edge on the row below (computed from
# the font, so it holds across themes and sizes).
# Title, time and bar never depend on
# it; only a long, ellipsised album line is cut so it stops before the button.
MINI_BTN_ALIGN = _config.get("CAPSTAN_MINI_ALIGN", "total-center")   # right | total-center
MINI_BTN_INK_CX = {"pause": -0.5, "play": 0.5}       # ink centre, px from the icon centre
MINI_BTN_REF_TOTAL = "9:08"   # reference total-time text the button is centred on
MINI_BTN_HIT = 88.0        # touch target, design px
MINI_BTN_ICON_W = 22.0     # painted ink width of the pause glyph (hit box / album clamp)
MINI_BTN_INK_RIGHT = {"pause": 10.0, "play": 12.0}   # last ink pixel, px right of the icon centre (the triangle sits further right)


def _mini_player(cr, st: UIState) -> None:
    """Paint the mini player. Hidden entirely when no current track is loaded.

    A paused track that is still current still shows the box.
    """
    if not st.has_track:
        return
    x, y, w, h = MINI
    cr.new_path()
    if _frames():
        set_source(cr, TEAL_BORDER)
        cr.set_line_width(BORDER_THIN)
        cr.rectangle(x + 0.5, y + 0.5, w - 1, h - 1)
        cr.stroke()
    else:  # [look] frames = false: one softly filled rounded bar, no outline
        from capstan_ui import look
        from capstan_ui.style import draw_round_rect

        draw_round_rect(cr, x, y, w, h, mini_radius())
        set_source(cr, look.group_fill())
        cr.fill()
    np = st.np
    art = st.art_path
    ins = mini_inset()
    inset = ins
    art_s = h - inset * 2
    if _frames():
        _cover(cr, art, x + inset, y + inset, art_s, frame=False)
    else:
        # rounded cover, concentric with the bar: bar radius = cover radius + inset
        from capstan_ui.style import draw_round_rect

        cr.save()
        draw_round_rect(cr, x + inset, y + inset, art_s, art_s, mini_cover_radius())
        cr.clip()
        _cover(cr, art, x + inset, y + inset, art_s, frame=False)
        cr.restore()
    tx = x + inset + art_s + 16
    icon_x = x + w - inset - 14.0 if not _frames() else x + w - 40   # modern: pause inset = cover inset
    title = _fit(np.display_title or EMPTY_VALUE, T.title, icon_x - tx - 20, SEMI)
    _text(cr, tx, y + inset + 6, title, T.title, FG, SEMI)
    # Button: ink right edge on the time's ink right edge (right bearing taken from "0",
    # so it doesn't jiggle with the last digit).
    from capstan_ui.text import text_ink
    tm = f"{fmt_time(np.position_s)} / {fmt_time(round(np.duration_s or 0))}"
    tw = _width(tm, T.body)
    bar_w = icon_x - tx - tw - 30
    _zx, _zy, _zw, _zh = text_ink("0", T.body)
    time_ink_right = tx + bar_w + 12 + tw - (_width("0", T.body) - (_zx + _zw)) - 1.0   # -1: glyph ink is inclusive of its last pixel
    name = "pause" if st.audio.shows_playing(np.status, np.playing) else "play"
    if MINI_BTN_ALIGN == "total-center":
        # FIXED position: centre of a standard "M:SS" total ("9:08") whose right edge sits where the
        # time text ends (icon_x - 18, independent of the track length), so it never moves.
        ref = MINI_BTN_REF_TOTAL
        t0 = (icon_x - 18.0) - _width(ref, T.body)
        _tx, _ty, _tw, _th = text_ink(ref, T.body)
        btn_x = t0 + _tx + _tw / 2 - MINI_BTN_INK_CX[name]
    else:
        btn_x = time_ink_right - 1.0 - MINI_BTN_INK_RIGHT[name]
    album_w = min(icon_x - tx - 20, btn_x - MINI_BTN_ICON_W / 2 - 16 - tx)   # album row shares the button's row
    second = ui(st.audio.message) if (st.audio.message and np.status != "Playing") else (np.display_album or "")
    if second:
        _text(cr, tx, y + inset + 6 + T.title + 8, _fit(second, T.body, album_w), T.body, DIM)
    by = y + h - 22
    _hline(cr, tx, by, bar_w, DARK_BAR, 1.0, 2)
    if np.duration_s:
        _hline(cr, tx, by, max(1.0, bar_w * max(0.0, min(1.0, np.position_s / np.duration_s))), GOLD, 1.0, 2)
    # Centre the digits' ink on the bar line: a fixed "by - 9" sat the
    # bigger pad-theme type (body 24) on the card's bottom border.
    _ix, iy, _iw, ih = text_ink(tm, T.body)
    _text(cr, tx + bar_w + 12, by - (iy + ih / 2), tm, T.body, DIM)
    cy = y + h / 2
    theme_icons.paint(cr, name, btn_x, cy, 28, GOLD, fit="ink",
                      nudge=(0.08 if name == "play" else 0.0))
    hy = min(max(cy - MINI_BTN_HIT / 2, y), y + h - MINI_BTN_HIT)
    st.lib.hits.append(("mini-play", (btn_x + MINI_BTN_ICON_W / 2 - MINI_BTN_HIT, hy, MINI_BTN_HIT, MINI_BTN_HIT)))
    st.lib.hits.append(("mini", MINI))


def mini_inset() -> float:
    """Cover inset from the bar's left / top / bottom edge (design px). The
    pause button's right inset matches it on frameless themes."""
    return 10.0 if _frames() else 14.0


def mini_cover_radius() -> float:
    from capstan_ui import theme as _th

    return float(_th.current().metric("radius_small")) * 0.6   # 8.4 on modern


def mini_radius() -> float:
    """Frameless bar corner: cover radius + inset, so the corners are concentric."""
    return mini_cover_radius() + mini_inset()


def mini_rect() -> tuple[float, float, float, float]:
    return MINI


STREAM_TABS = ("albums", "playlists", "tracks")
STREAM_SERVICES = (("tidal", "TIDAL"), ("qobuz", "Qobuz"))


def _service_control(cr, st: UIState) -> None:
    """'TIDAL | Qobuz' right-aligned on the tabs row in Streaming mode (same slot as Artist | Title)."""
    out = []
    x = L.RIGHT
    for svc, label in reversed(STREAM_SERVICES):
        w = _width(label, T.body, SEMI)
        x -= w
        out.append((svc, label, (x, TABS_Y + 3, w, 26)))
        x -= 29
    rects = list(reversed(out))
    for i, (svc, label, (rx, ry, rw, rh)) in enumerate(rects):
        on = svc == st.streaming.service
        tw = _width(label, T.body, SEMI if on else 400)
        _text(cr, rx + (rw - tw), ry, label, T.body, GOLD_TEXT if on else DIM, SEMI if on else 400)
        st.lib.hits.append((f"svc:{svc}", (rx - 12, TABS_Y - 10, rw + 24, 46)))
        if i < len(rects) - 1:
            _hline(cr, rx + rw + 14, ry + 3, 1, TEAL_BORDER, 1.0, 20)


def _tabs(cr, st: UIState) -> None:
    if getattr(st, "streaming", None) is not None and st.streaming.is_streaming:
        x = L.LEFT
        for tab in STREAM_TABS:
            on = tab == st.streaming.tab
            label = ui(tab)
            w = _width(label, T.body, SEMI if on else 400)
            _text(cr, x, TABS_Y, label, T.body, GOLD_TEXT if on else DIM, SEMI if on else 400)
            st.lib.hits.append((f"stab:{tab}", (x - 10, TABS_Y - 10, w + 20, 46)))
            x += w + SPACE_M + 8
        _service_control(cr, st)
        return
    x = L.LEFT
    for tab in ("albums", "artists", "playlists"):
        on = tab == st.lib.tab
        label = ui(tab)
        w = _width(label, T.body, SEMI if on else 400)
        _text(cr, x, TABS_Y, label, T.body, GOLD_TEXT if on else DIM, SEMI if on else 400)
        st.lib.hits.append((f"tab:{tab}", (x - 10, TABS_Y - 10, w + 20, 46)))
        x += w + SPACE_L + 12
    if st.lib.tab == "albums" and st.lib.albums:
        _sort_control(cr, st)


SORT_SIZE = 17


def sort_control_rects() -> list[tuple[str, tuple[float, float, float, float]]]:
    """(sort, rect) for the albums-tab sort control, right-aligned on the tabs row."""
    out = []
    x = L.RIGHT
    for sort in reversed(SORTS):
        w = _width(ui(sort), T.body, SEMI)
        x -= w
        out.append((sort, (x, TABS_Y + 3, w, 26)))
        x -= 29  # gap with the thin divider in the middle
    return list(reversed(out))


def _sort_control(cr, st: UIState) -> None:
    """ "artist | title": the active one gold and slightly bolder, never underlined."""
    rects = sort_control_rects()
    for i, (sort, (x, y, w, h)) in enumerate(rects):
        on = sort == st.lib.sort
        label = ui(sort)
        tw = _width(label, T.body, SEMI if on else 400)
        _text(cr, x + (w - tw), y, label, T.body, GOLD_TEXT if on else DIM, SEMI if on else 400)
        st.lib.hits.append((f"sort:{sort}", (x - 12, TABS_Y - 10, w + 24, 46)))
        if i < len(rects) - 1:
            _hline(cr, x + w + 14, y + 3, 1, TEAL_BORDER, 1.0, 20)


SEARCH_ICON = 30


def search_icon_center() -> tuple[float, float]:
    from capstan_ui.header import SEARCH_ICON as _SZ, layout_header_right, status_battery

    pack = layout_header_right(
        "library", battery=status_battery(), show_search=True, search_size=_SZ,
        left=L.LEFT, right=L.RIGHT, title_y=L.TITLE_Y, w_size=L.W_SIZE, show_w=L.HEADER_W,
    )
    if pack.search_center is not None:
        return pack.search_center
    return L.RIGHT - L.W_SIZE - 40, L.TITLE_Y + 16


def _search_button(cr, st: UIState) -> None:
    cx, cy = search_icon_center()
    theme_icons.paint(cr, "search", cx, cy, SEARCH_ICON, FG, fit="ink")
    sw, sh = theme_icons.painted_size("search", SEARCH_ICON, fit="ink")
    from capstan_ui.header import clip_right, ink_gap_mid

    # Search and W targets meet at the midpoint of their ink gap (no overlap).
    ink_r = cx + sw / 2
    # Without the header W (2026-11-23) search is the rightmost item: no clip.
    mid = ink_gap_mid(ink_r, L.w_ink_left()) if L.HEADER_W else float("inf")
    st.lib.hits.append(("search", clip_right((cx - max(32, sw / 2 + 8), 14, max(64, sw + 16), 64), mid)))
    if L.HEADER_W:
        st.lib.hits = [(r, L.w_hit(ink_r) if r == "home-w" else b) for r, b in st.lib.hits]


def _apply_library_metrics(has_mini: bool = True) -> None:
    """Recompute rail, grid and the content bottom when the theme or dock moves
    (geometry_library computes them; the painters here read the mirrored names)."""
    global RAIL_W, GRID_W, COVER, MINI, MINI_H, CONTENT_BOTTOM, ARTIST_ROW_H
    MINI = L.MINI
    MINI_H = L.MINI_H
    G.apply_library_metrics(has_mini)
    ARTIST_ROW_H, CONTENT_BOTTOM, RAIL_W, GRID_W, COVER = G.ARTIST_ROW_H, G.CONTENT_BOTTOM, G.RAIL_W, G.GRID_W, G.COVER


def _rail(cr, st: UIState) -> None:
    present = st.lib.letters_present()
    x0 = L.RIGHT - RAIL_W
    top, bottom = CONTENT_TOP, CONTENT_BOTTOM
    step = (bottom - top) / len(LETTERS)
    for i, ch in enumerate(LETTERS):
        cy = top + step * (i + 0.5)
        active = ch == st.lib.rail_letter
        cx = x0 + RAIL_W / 2
        if active:
            cr.new_path()
            set_source(cr, GOLD)
            cr.set_line_width(BORDER_THIN)
            cr.arc(cx, cy, rail_ring_radius(), 0, 2 * math.pi)
            cr.stroke()
        # Center the letter on cy using body ink, not a caption-era offset.
        from capstan_ui.text import text_ink
        ix, iy, iw, ih = text_ink(ch, T.body, weight=(SEMI if active else 400))
        _text(cr, cx - iw / 2 - ix, cy - ih / 2 - iy, ch, T.body, GOLD_TEXT if active else DIM, SEMI if active else 400,
              1.0 if (ch in present or active) else 0.4)
    st.lib.hits.append(("rail", (x0 - 8, top, RAIL_W + 16, bottom - top)))
    if st.lib.rail_letter:
        # The shared HUD (capstan_ui.hud): opaque panel, 10 px around the ink,
        # so the letter reads over any cover (overlay-20261123).
        from capstan_ui import hud

        gx = L.LEFT + GRID_W / 2
        hud.paint_text(cr, st.lib.rail_letter, T.display, gx, (top + bottom) / 2, color=GOLD_TEXT,
                       weight=SEMI, square=True)


def _scroll_view(cr, st: UIState, key: str, top: float, bottom: float, content_h: float) -> float:
    from . import listview

    content_h = listview.extent(content_h, bottom - top)   # bottom inset: the last row scrolls clear
    st.lib.content_h[key] = content_h
    st.lib.view_h[key] = bottom - top
    off = st.lib.clamp_scroll(key, st.lib.scroll.get(key, 0.0))
    st.lib.scroll[key] = off
    st.lib.clip = (top, bottom)
    cr.save()
    cr.rectangle(L.PANEL[0] + 2, top, L.PANEL[2] - 4, bottom - top)
    cr.clip()
    # rubber band past an edge: the content is translated, scroll stays clamped
    return off + st.lib.overscroll.get(key, 0.0)


PULL_SPINNER_R = 12.0
PULL_SPINNER_MIN_GAP = 6.0    # no indicator in a sliver of a gap
PULL_TEXT_GAP = 12.0          # ring to text
SCAN_BAR_H = 2.0


def _ptr_arc(cr, cx, cy, r, start, sweep, color, alpha=1.0, width=None):
    cr.set_line_width(width or 2 * BORDER_THIN)
    cr.set_line_cap(1)  # round
    set_source(cr, color, alpha)
    cr.arc(cx, cy, r, start, start + sweep)
    cr.stroke()


def _ptr_glyph(cr, cx, cy, r, ok: bool, p: float, color) -> None:
    """Check (ok) or cross, drawn in progressively (p 0..1) inside a ring of radius r."""
    if ok:
        pts = [(-0.42 * r, 0.04 * r), (-0.10 * r, 0.38 * r), (0.46 * r, -0.34 * r)]
        segs = [pts[:2], pts[1:]]
    else:
        k = 0.36 * r
        segs = [[(-k, -k), (k, k)], [(k, -k), (-k, k)]]
    lens = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segs]
    left = max(0.0, min(1.0, p)) * sum(lens)
    cr.set_line_width(2 * BORDER_THIN)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    set_source(cr, color)
    for (a, b), ln in zip(segs, lens):
        if left <= 0:
            break
        f = min(1.0, left / ln) if ln else 1.0
        cr.move_to(cx + a[0], cy + a[1])
        cr.line_to(cx + a[0] + (b[0] - a[0]) * f, cy + a[1] + (b[1] - a[1]) * f)
        cr.stroke()
        left -= ln


def pull_indicator(cr, st: UIState, cx: float, cy: float, gap: float) -> None:
    """The pull-to-refresh indicator centred at (cx, cy) in a gap `gap` px tall:
    circle drawn in by the pull, spinner while scanning, check / cross + text."""
    from capstan_ui import hud
    from . import ptr
    from .libctl import PULL_REFRESH_PX
    from capstan_ui.scroll import rubber_band_inverse, ease_out_cubic
    from capstan_ui.text import show_text, text_ink

    lib = st.lib
    now = lib.ptr_now
    r = max(1.0, min(PULL_SPINNER_R, gap / 2 - 2))
    full = 2 * math.pi
    top = -math.pi / 2
    phase = lib.ptr_phase
    fade = min(1.0, gap / ptr.HOLD_PX)   # text fades with the closing gap
    if phase == "":
        frac = min(1.0, rubber_band_inverse(gap) / PULL_REFRESH_PX)
        armed = lib.refresh_armed
        _ptr_arc(cr, cx, cy, r, 0, full, MUTED, 0.35)
        _ptr_arc(cr, cx, cy, r, top, full * max(0.02, frac), GOLD if armed else MUTED)
        return
    t = now - lib.ptr_start
    if phase in ("hold", "close") and not lib.ptr_text:
        # released at the full ring: it opens into a turning 3/4 arc
        e = ease_out_cubic(t / 0.2)
        sweep = full - (full - ptr.SPIN_SWEEP) * e
        _ptr_arc(cr, cx, cy, r, 0, full, MUTED, 0.35)
        _ptr_arc(cr, cx, cy, r, top + t * full * ptr.SPIN_REV_S, sweep, GOLD)
        return
    # result (and its closing): ring + glyph, text fading in beside it
    u = (now - lib.ptr_t0) / ptr.MORPH_S if phase == "result" else 1.0
    e = ease_out_cubic(u)
    col = GOLD if lib.ptr_ok else RED
    size = T.small
    ix, iy, iw, ih = text_ink(lib.ptr_text, size)
    group = 2 * PULL_SPINNER_R + PULL_TEXT_GAP + iw
    gx = cx - group / 2 * e          # ring slides left as the text appears
    rx = gx + PULL_SPINNER_R if e > 0 else cx
    _ptr_arc(cr, rx, cy, r, 0, full, MUTED, 0.35)
    spin_start = lib.ptr_spin0 * (1.0 - e)
    _ptr_arc(cr, rx, cy, r, top + spin_start, ptr.SPIN_SWEEP + (full - ptr.SPIN_SWEEP) * e, col)
    _ptr_glyph(cr, rx, cy, r, lib.ptr_ok, (u - 0.2) / 0.8 if phase == "result" else 1.0, col)
    if e > 0.02:
        ox = rx + PULL_SPINNER_R + PULL_TEXT_GAP - ix
        oy = cy - ih / 2 - iy
        cr.push_group()
        set_source(cr, hud.style().text)
        show_text(cr, ox, oy, lib.ptr_text, size)
        cr.pop_group_to_source()
        cr.paint_with_alpha(e * fade)


def _pull_overlay(cr, st: UIState) -> None:
    """Library tabs: the pull-to-refresh indicator in the stretched / held gap
    above the list, and the thin progress bar for scans nobody pulled."""
    import time

    if st.nav.screen != SCREEN_LIBRARY:
        return
    lib = st.lib

    gap = -lib.overscroll.get(lib.tab, 0.0)
    now = time.monotonic()
    mine = (not lib.ptr_phase) or lib.ptr_tab == lib.tab
    if gap >= PULL_SPINNER_MIN_GAP and mine:
        cx = L.LEFT + (L.INNER_W - (RAIL_W if lib.tab in ("albums", "artists") else 0)) / 2
        cy = CONTENT_TOP + gap / 2
        cr.save()
        cr.rectangle(L.PANEL[0] + 2, CONTENT_TOP, L.PANEL[2] - 4, gap)
        cr.clip()
        pull_indicator(cr, st, cx, cy, gap)
        cr.restore()
    done, total, running = lib.scan
    if running and not (lib.ptr_phase and lib.ptr_tab):
        y = CONTENT_TOP - 6 - SCAN_BAR_H
        w = L.INNER_W
        set_source(cr, MUTED, 0.25)
        cr.rectangle(L.LEFT, y, w, SCAN_BAR_H)
        cr.fill()
        set_source(cr, GOLD)
        if total > 0:
            f = max(0.0, min(1.0, done / total))
            cr.rectangle(L.LEFT, y, max(SCAN_BAR_H, w * f), SCAN_BAR_H)
        else:   # walking the folders: total not known yet, a short sliding segment
            seg = w * 0.12
            cr.rectangle(L.LEFT + (now * 0.5 % 1.0) * (w - seg), y, seg, SCAN_BAR_H)
        cr.fill()


def _line_fits(y: float, line_h: float, bottom: float | None = None) -> bool:
    """True when a text line's box sits fully above the content-area clip."""
    if bottom is None:
        bottom = CONTENT_BOTTOM
    return y + line_h <= bottom + 0.5


def _fade_content_bottom(cr, bottom: float | None = None) -> None:
    """Fade the last `listview.fade_h()` px of the content area into the page
    so a row is never cut by a hard line above the mini-player (shared token
    and painter: capstan_player_ui.listview)."""
    from . import listview

    listview.paint_fade(cr, CONTENT_BOTTOM if bottom is None else bottom)


def _mask_mini_gap(cr, bottom: float | None = None) -> None:
    """Keep the reserved gap above the mini-player clear of leftover glyphs."""
    y0, y1 = (CONTENT_BOTTOM if bottom is None else bottom), MINI[1]
    if y1 <= y0:
        return
    cr.rectangle(L.PANEL[0] + 2, y0, L.PANEL[2] - 4, y1 - y0)
    set_source(cr, TILE_BG if _frames() else FULL_BG)
    cr.fill()


def _empty(cr, msg: str, sub: str = "", top: float = CONTENT_TOP, bottom: float = CONTENT_BOTTOM) -> None:
    msg, sub = ui(msg), ui(sub)   # empty-state copy (a quoted query keeps its case)
    msg, sub = _fit(msg, T.body, L.INNER_W), _fit(sub, T.body, L.INNER_W) if sub else ""
    cy = (top + bottom) / 2 - 30
    _text(cr, L.LEFT + (L.INNER_W - _width(msg, T.body)) / 2, cy, msg, T.body, FG)
    if sub:
        _text(cr, L.LEFT + (L.INNER_W - _width(sub, T.body)) / 2, cy + 38, sub, T.body, DIM)


# --- tabs ------------------------------------------------------------------------


def _library_empty_copy(st: UIState) -> tuple[str, str]:
    """Empty-tab copy: "no tracks indexed yet" only once the player service
    answered with an empty index; before the first answer (a frame cached
    while hidden, a service still starting) it is "library not ready yet"."""
    lib = st.lib
    return E.LIBRARY_EMPTY if (lib.loaded and lib.available) else E.LIBRARY_UNAVAILABLE


def draw_albums(cr, st: UIState) -> None:
    albums = st.lib.albums
    if not albums:
        _empty(cr, *_library_empty_copy(st))
        return
    rows = math.ceil(len(albums) / GRID_COLS)
    ch = album_cell_h()
    framed = _frames()
    off = _scroll_view(cr, st, "albums", CONTENT_TOP, CONTENT_BOTTOM, rows * ch)
    for i, a in enumerate(albums):
        r, c = divmod(i, GRID_COLS)
        x = L.LEFT + c * (COVER + GRID_GAP)
        y = CONTENT_TOP + r * ch - off
        if y > CONTENT_BOTTOM or y + ch < CONTENT_TOP:
            continue
        _cover(cr, a.get("art") or "", x, y, COVER, frame=framed)
        _hit(st, f"album:{i}", (x, y, COVER, COVER))
    cr.restore()
    _rail(cr, st)


def draw_artists(cr, st: UIState) -> None:
    artists = st.lib.artists
    if not artists:
        _empty(cr, *_library_empty_copy(st))
        return
    off = _scroll_view(cr, st, "artists", CONTENT_TOP, CONTENT_BOTTOM, len(artists) * ARTIST_ROW_H)
    right = L.RIGHT - RAIL_W - 12
    for i, a in enumerate(artists):
        y = CONTENT_TOP + i * ARTIST_ROW_H - off
        if y > CONTENT_BOTTOM or y + ARTIST_ROW_H < CONTENT_TOP:
            continue
        albums = a.get("albums") or []
        n_thumbs = min(len(albums), 4)
        thumbs_w = n_thumbs * (ARTIST_THUMB + 6)
        name_w = right - L.LEFT - thumbs_w - 16
        line_h = _body_line_h()
        name_dy, count_dy = artist_line_ys()
        if _line_fits(y + name_dy, line_h):
            _text(cr, L.LEFT, y + name_dy, _fit(a.get("name") or "", T.body, name_w, SEMI), T.body, FG, SEMI)
        if _line_fits(y + count_dy, line_h):
            _text(cr, L.LEFT, y + count_dy, count_label(len(albums), "album", "albums"), T.body, DIM)
        _hit(st, f"artist:{i}", (L.LEFT, y, name_w + 8, ARTIST_ROW_H))
        tx = right - ARTIST_THUMB
        for j in range(n_thumbs):
            al = albums[j]
            _cover(cr, al.get("art") or "", tx, y + 12, ARTIST_THUMB)
            _hit(st, f"artist-album:{i}:{j}", (tx - 3, y + 6, ARTIST_THUMB + 6, ARTIST_THUMB + 12))
            tx -= ARTIST_THUMB + 6
    cr.restore()
    _rail(cr, st)


def draw_playlists(cr, st: UIState) -> None:
    pls = st.lib.playlists
    if not pls:
        _empty(cr, *E.NO_PLAYLISTS)
        return
    rows = math.ceil(len(pls) / 2)
    ch = playlist_cell_h()
    off = _scroll_view(cr, st, "playlists", CONTENT_TOP, CONTENT_BOTTOM, rows * ch)
    col_w = L.INNER_W / 2
    for i, p in enumerate(pls):
        r, c = divmod(i, 2)
        x = L.LEFT + c * col_w
        y = CONTENT_TOP + r * ch - off
        if y > CONTENT_BOTTOM or y + ch < CONTENT_TOP:
            continue
        _mosaic(cr, p.get("arts") or [], x, y, PL_COVER)
        line_h = _body_line_h()
        name_y = y + PL_COVER + 12
        count_y = name_y + line_h + 6
        if _line_fits(name_y, line_h):
            _text(cr, x, name_y, _fit(p.get("name") or "", T.body, col_w - 20, SEMI), T.body, FG, SEMI)
        if _line_fits(count_y, line_h):
            _text(cr, x, count_y, count_label(int(p.get("count") or 0), "track", "tracks"), T.body, DIM)
        _hit(st, f"playlist:{i}", (x, y, col_w - 12, ch - SPACE_L))
    cr.restore()


# --- pages -----------------------------------------------------------------------

def _baseline(cr, text: str, size: int, weight: int = 400) -> float:
    """Distance from a _text() y (layout top) to the first line's baseline."""
    from .render import _pango
    Pango, _ = _pango()
    return _layout(cr, text, size, weight).get_baseline() / Pango.SCALE


def _ink_mid(cr, text: str, size: int, weight: int = 400) -> float:
    """Distance from a _text() y (layout top) to the vertical centre of the ink."""
    ink = _layout(cr, text, size, weight).get_pixel_extents()[0]
    return ink.y + ink.height / 2.0


def album_track_size() -> int:
    """Album track-list type: one +4 step above body (the names read small at
    body), Modern's in every theme and control style (the 0.8.0 layout template)."""
    return int(T.body) + 4


def album_row_h(cr=None) -> float:
    """Track row pitch: at least 46 px and >= 1.3 x the track line height."""
    if cr is None:
        import cairo
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 4, 4))
    return float(max(46, math.ceil(line_height(cr, album_track_size(), SEMI) * 1.3)))


def album_number_w() -> float:
    """Track-number column: 36 px, wider if a two-digit number needs it."""
    return max(36.0, _width("00", album_track_size(), SEMI) + 10)


PLAYING_BARS = (0.55, 1.0, 0.75)   # static equaliser marker: bar heights as a share of its box


def draw_playing_icon(cr, x: float, baseline: float, size: float, color) -> tuple[float, float]:  # noqa: ANN001
    """The playing-track marker (approved 2026-11-22): a small static
    equaliser, three bars standing on the text baseline, the same while playing
    or paused (no animation). Returns its (width, height)."""
    h = round(size * 0.72)
    bw = max(3.0, round(size * 0.16))
    gap = max(2.0, round(bw * 0.6))
    cr.save()
    cr.new_path()
    set_source(cr, color)
    for i, k in enumerate(PLAYING_BARS):
        bh = max(2.0, round(h * k))
        cr.rectangle(x + i * (bw + gap), baseline - bh, bw, bh)
    cr.fill()
    cr.restore()
    return 3 * bw + 2 * gap, h


def _row_right(cr, t: dict[str, Any], y: float, current: bool = False, baseline: float | None = None,
               size: int | None = None) -> float:
    """Duration (or the unsupported note) at the right edge of a track row.

    With baseline (the row title's baseline, design px) the text sits on
    that same baseline. The smaller duration type drawn from the title's
    top y used to float above the title line, so on a tall face the times
    read as belonging to the neighbouring row."""
    ok = t.get("playable", True)
    dur = fmt_time(round(t.get("duration_s") or 0)) if ok else ui(UNSUPPORTED_NOTE)
    if size is None or not ok:
        from capstan_ui.typography import T as _T
        size = int(_T.small)   # small-label role (was a fixed 16 / 14 px that ignored text_size)
    dw = _width(dur, size)
    ty = (baseline - _baseline(cr, dur, size)) if baseline is not None else y + (0 if ok else 2)
    _text(cr, L.RIGHT - dw, ty, dur, size, GOLD_TEXT if current else DIM)
    return dw


def _bio_height(paras: list[str], width: float) -> float:
    import cairo

    surf = cairo.ImageSurface(cairo.FORMAT_A8, 4, 4)
    cr = cairo.Context(surf)
    h = 0.0
    for i, p in enumerate(paras):
        text = p + (f" {MORE}" if i == len(paras) - 1 else "")
        h += _para(cr, 0, 0, text, T.body, width, FG, PARA_SPACING, draw=False) + 14
    return h


def _bio_block(cr, x: float, y: float, paras: list[str], width: float, more: bool) -> float:
    Pango, PangoCairo = _pango()
    from gi.repository import GLib

    cy = y
    for i, p in enumerate(paras):
        last = i == len(paras) - 1
        lay = _layout(cr, p, T.body, 400, width=width, spacing=PARA_SPACING)
        if last and more:
            lay.set_markup(f"{GLib.markup_escape_text(p)} <span foreground='{to_hex(GOLD_TEXT)}' "
                           f"weight='600'>{MORE}</span>", -1)
        set_source(cr, FG)
        cr.move_to(x, cy)
        PangoCairo.show_layout(cr, lay)
        cy += lay.get_pixel_extents()[1].height + 14
    return cy - y


def artist_layout_heights(n_albums: int) -> tuple[float, float]:
    """(albums block height, top-5 block height) for the bio budget."""
    rows = max(1, math.ceil(n_albums / GRID_COLS)) if n_albums else 0
    albums_h = rows * (COVER + SPACE_S + 2 * _body_line_h() + SPACE_M)
    top_h = 36 + 5 * 58
    return albums_h, top_h


def draw_artist(cr, st: UIState) -> None:
    a = st.lib.artist or {}
    bio = a.get("bio") or {}
    name = a.get("name") or ""
    albums = a.get("albums") or []
    top = a.get("top") or []
    iw = L.INNER_W
    albums_h, top_h = artist_layout_heights(len(albums))
    head_h = 44 + (30 if bio.get("facts") else 8)
    paras = list(bio.get("paragraphs") or [])
    budget = CONTENT_BOTTOM - PAGE_TOP - head_h - albums_h - top_h - 2 * SPACE_L
    if st.lib.bio_expanded:
        shown, cut = paras, False
    else:
        shown, cut = fit_bio(paras, lambda ps: _bio_height(ps, iw), max(budget, 60))
    bio_h = _bio_height(shown, iw) if shown else (34 if not paras else 0)
    content_h = head_h + bio_h + SPACE_S + albums_h + top_h + SPACE_L
    off = _scroll_view(cr, st, "artist", PAGE_TOP, CONTENT_BOTTOM, content_h)
    y = PAGE_TOP - off
    for line in _wrap_lines(name, T.title, iw, 2, SEMI)[:1]:
        _text(cr, L.LEFT, y, line, T.title, FG, SEMI)
    y += 44
    if bio.get("facts"):
        _text(cr, L.LEFT, y, _fit(bio["facts"], T.body, iw), T.body, DIM)
        y += 30
    else:
        y += 8
    if shown:
        h = _bio_block(cr, L.LEFT, y, shown, iw, cut)
        if cut or st.lib.bio_expanded:
            _hit(st, "bio", (L.LEFT, y, iw, h))
        y += h
    elif not paras:
        _text(cr, L.LEFT, y, ui(E.NO_BIO), T.body, DIM)
        y += 34
    y += SPACE_S
    for j, al in enumerate(albums):
        r, c = divmod(j, GRID_COLS)
        x = L.LEFT + c * (COVER + GRID_GAP)
        yy = y + r * (COVER + SPACE_S + 2 * _body_line_h() + SPACE_M)
        _cover(cr, al.get("art") or "", x, yy, COVER)
        ty = yy + COVER + 8
        for line in _wrap_lines(display_name(al.get("title") or "", kind="album"), T.body, COVER, 2, SEMI):
            _text(cr, x, ty, line, T.body, FG, SEMI)
            ty += _body_line_h()
        _hit(st, f"page-album:{j}", (x, yy, COVER, COVER + 46))
    y += albums_h + SPACE_S
    if top:
        _text(cr, L.LEFT, y, ui(TOP_TITLE), T.body, GOLD_TEXT, SEMI)
        y += 36
    top_names = track_titles(top[:5])
    for k, t in enumerate(top[:5]):
        ok = t.get("playable", True)
        dw = _row_right(cr, t, y, baseline=y + _baseline(cr, "Ag", T.body, SEMI))
        _text(cr, L.LEFT, y, _fit(top_names[k], T.body, iw - dw - 20, SEMI), T.body, FG if ok else DIM, SEMI)
        _text(cr, L.LEFT, y + 25, _fit(display_name(t.get("album") or "", kind="album"), T.body, iw - dw - 20), T.body, DIM)
        _hit(st, f"top:{k}", (L.LEFT, y - 6, iw, 54))
        y += 58
    cr.restore()


def _fact_lines(facts: str, size: int, max_w: float, max_lines: int) -> list[str]:
    """'1959 · Columbia · 30th Street Studio, ...' one segment per line
    break; segments that don't fit are dropped whole, never cut."""
    segs = [p.strip() for p in strip_ellipsis(facts).split("·") if p.strip()]
    lines: list[str] = []
    cur = ""
    for seg in segs:
        trial = f"{cur}  ·  {seg}" if cur else seg
        if _width(trial, size) <= max_w + 0.5:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        if len(lines) >= max_lines:
            break
        cur = seg if _width(seg, size) <= max_w + 0.5 else ""
        if not cur:
            wrapped = _wrap_lines(seg, size, max_w, max_lines - len(lines))
            # only a segment that fits whole on its wrapped lines is kept: a
            # long location cut to its first words ("Chicago Recording") misleads
            if " ".join(wrapped).split() == seg.split():
                lines.extend(wrapped)
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines[:max_lines]


def album_meta_bottom(y0: float, cover: float = 300) -> float:
    """Lowest y the album title/artist/fact lines may reach: the button row
    (bottom-aligned with the cover) always keeps its 88 px plus a gap."""
    return y0 + cover - ALBUM_BTN_HIT - SPACE_M


def _album_details(cr, a: dict[str, Any], notes: dict[str, Any], rx: float, rw: float,
                   y0: float, bottom: float) -> float:
    """Title, artist and fact lines, clamped so nothing reaches the buttons.

    Lines step by the font's real line height. The title gets up to 3 lines
    but never so many that the artist line can't follow; fact segments that
    don't fit whole (a long recording location) are dropped, never cut or
    ellipsized. Returns the y below the last drawn line."""
    ty = y0 + 4
    t_step = line_advance(cr, T.title, SEMI, TITLE_SPACING)
    b_step = line_advance(cr, T.body, 400, META_SPACING)
    body_h = _body_line_h()
    n_title = 1  # the last title line needs its ink height, then the artist line
    while n_title < 3 and ty + (n_title + 1) * t_step + 4 + body_h <= bottom + 0.5:
        n_title += 1
    for line in _wrap_lines(display_name(a.get("title") or "", kind="album"), T.title, rw, n_title, SEMI):
        _text(cr, rx, ty, line, T.title, FG, SEMI)
        ty += t_step
    ty += 4
    if ty + body_h <= bottom + 0.5:
        _text(cr, rx, ty, _fit(a.get("artist") or "", T.body, rw), T.body, FG)
        ty += b_step
    facts = notes.get("facts") or a.get("year") or ""
    n_facts = 0
    while ty + n_facts * b_step + body_h <= bottom + 0.5 and n_facts < 4:
        n_facts += 1
    if facts and n_facts:
        for line in _fact_lines(facts, T.body, rw, n_facts):
            _text(cr, rx, ty, line, T.body, DIM)
            ty += b_step
    return ty


def header_list_gap() -> float:
    """Gap from the art's bottom to the track list."""
    return float(SPACE_L)


def cover_button_rects(rx: float, bottom: float, rw: float | None = None) -> dict[str, tuple[float, float, float, float]]:
    """Hit boxes (design px, 88 = 44 logical) of the header play and shuffle:
    centred as a pair in the details column (rx, rw), bottom-aligned with the
    art's bottom edge."""
    hit = ALBUM_BTN_HIT
    top = bottom - hit
    rw = float(rw if rw is not None else L.RIGHT - rx)
    group = hit + ALBUM_BTN_GAP + hit
    x0 = rx + max(0.0, (rw - group) / 2)
    return {"play": (x0, top, hit, hit), "shuffle": (x0 + hit + ALBUM_BTN_GAP, top, hit, hit)}


def _cover_buttons(cr, st: UIState, rx: float, bottom: float, rw: float | None = None) -> None:
    """Shared album/playlist header buttons: an accent-filled round play and a
    bare shuffle icon (no circle or outline, like the player's next/prev),
    both with 44 logical px hit areas. Hit ids stay bar-play / bar-shuffle,
    so the controller paths are unchanged."""
    rects = cover_button_rects(rx, bottom, rw)
    px, py, pw, ph = rects["play"]
    cx, cy = px + pw / 2, py + ph / 2
    cr.new_path()
    set_source(cr, GOLD)
    cr.arc(cx, cy, ALBUM_PLAY_D / 2, 0, 2 * math.pi)
    cr.fill()
    # optical centre: a play triangle reads centred a little right of its box
    theme_icons.paint(cr, "play", cx + 3, cy, 30, on_accent(FULL_BG), fit="ink")
    sx, sy, sw, sh = rects["shuffle"]
    theme_icons.paint(cr, "shuffle", sx + sw / 2, sy + sh / 2, 34, GOLD, fit="ink")
    _hit(st, "bar-play", rects["play"])
    _hit(st, "bar-shuffle", rects["shuffle"])


def search_pick_alpha(album: dict) -> float:
    """Opacity of the search-pick frame on an album page (presstime): 1 for
    2 s after the album opened from search, then a short fade to 0."""
    from capstan_ui import presstime

    if not album.get("highlight"):
        return 0.0
    return presstime.pick_frame_alpha(album.get("highlight_t0"), presstime.now())


def draw_album_page(cr, st: UIState) -> None:
    a = st.lib.album or {}
    tracks = a.get("tracks_list") or []
    notes = a.get("notes") or {}
    cover = 300
    rx = L.LEFT + cover + SPACE_L
    rw = L.RIGHT - rx
    tsize = album_track_size()
    row_h = album_row_h(cr)
    list_top = PAGE_TOP + cover + header_list_gap()  # no pad bar under the cover any more
    content_h = (list_top - PAGE_TOP) + len(tracks) * row_h + SPACE_M
    mark = a.get("highlight") or ""
    hi = next((k for k, t in enumerate(tracks) if mark and mark in (t.get("path"), t.get("file"))), -1)
    if hi >= 0 and a.pop("scroll_to_highlight", False):
        # from search: bring the track into view (two rows of context above it)
        st.lib.scroll["album"] = max(0.0, (list_top - PAGE_TOP) + (hi - 2) * row_h)
    pick_alpha = search_pick_alpha(a) if hi >= 0 else 0.0
    if pick_alpha <= 0.0:
        hi = -1   # the search-pick frame has faded (2 s, then SEARCH_PICK_FADE_MS)
    off = _scroll_view(cr, st, "album", PAGE_TOP, CONTENT_BOTTOM, content_h)
    y0 = PAGE_TOP - off
    _cover(cr, a.get("art") or "", L.LEFT, y0, cover)
    _album_details(cr, a, notes, rx, rw, y0, y0 + cover - ALBUM_BTN_HIT - SPACE_M)
    _cover_buttons(cr, st, rx, y0 + cover, rw)
    cur = f"stream:{st.stream.track_id}" if getattr(st.stream, "active", False) and a.get("_stream") else st.file
    y = list_top - off
    iw = L.INNER_W
    vis_lo, vis_hi = st.lib.clip
    names = track_titles(tracks)
    for k, t in enumerate(tracks):
        if y + row_h < vis_lo or y - row_h > vis_hi:  # off-screen row: skip (hits are clipped anyway)
            y += row_h
            continue
        current = bool(cur) and t.get("file") == cur
        ok = t.get("playable", True)
        weight = SEMI if (current or k == hi) else 400
        # Row box: the text line centred in the row pitch (46 px rows with
        # body text kept the old y - 12 top).
        rtop = y - 1 - (row_h - line_height(cr, tsize, weight)) / 2
        if k == hi:  # the track picked in search: thin gold frame, no fill, no underline; fades after 2 s
            cr.new_path()
            set_source(cr, GOLD, pick_alpha)
            cr.set_line_width(BORDER_THIN)
            cr.rectangle(L.LEFT - 10.5, rtop + 0.5, iw + 21, row_h - 3)
            cr.stroke()
        # Number, title and duration share the title's baseline and size. The title is cut by whole words before the
        # time column.
        base = y - 1 + _baseline(cr, "Ag", tsize, weight)
        if current:   # the playing track: static equaliser marker in the number column
            draw_playing_icon(cr, L.LEFT, base, tsize, GOLD_TEXT)
        else:
            _text(cr, L.LEFT, y - 1, str(t.get("track_no") or k + 1), tsize, DIM, weight)
        dw = _row_right(cr, t, y, current, baseline=base, size=tsize)
        color = GOLD_TEXT if current else (FG if ok else DIM)
        nw = album_number_w()
        _text(cr, L.LEFT + nw, y - 1, _fit(names[k], tsize, iw - nw - dw - 16, weight), tsize, color, weight)
        _hit(st, f"track:{k}", (L.LEFT, rtop, iw, row_h))
        y += row_h
    cr.restore()


def _playlist_details(cr, name: str, count: int, rx: float, rw: float, y0: float, bottom: float) -> float:
    """Playlist name (1-2 lines, whole words) and track count, clamped above
    the header buttons like the album details."""
    ty = y0 + 4
    t_step = line_advance(cr, T.title, SEMI, TITLE_SPACING)
    body_h = _body_line_h()
    n = 1
    while n < 2 and ty + (n + 1) * t_step + 4 + body_h <= bottom + 0.5:
        n += 1
    for line in _wrap_lines(name, T.title, rw, n, SEMI):
        _text(cr, rx, ty, line, T.title, FG, SEMI)
        ty += t_step
    if ty + 4 + body_h <= bottom + 0.5:
        _text(cr, rx, ty + 4, count_label(count, "track", "tracks"), T.body, DIM)
        ty += 4 + body_h
    return ty


def draw_playlist_page(cr, st: UIState) -> None:
    p = st.lib.playlist or {}
    tracks = p.get("tracks") or []
    rx = L.LEFT + PL_COVER + SPACE_L
    rw = L.RIGHT - rx
    line = _body_line_h()
    sub_dy = line + 6
    row_h = max(66, int(round(sub_dy + line + 12)))
    list_top = PAGE_TOP + PL_COVER + header_list_gap()  # no pad bar under the art any more
    content_h = (list_top - PAGE_TOP) + len(tracks) * row_h + SPACE_M
    off = _scroll_view(cr, st, "playlist", PAGE_TOP, CONTENT_BOTTOM, content_h)
    y0 = PAGE_TOP - off
    _mosaic(cr, p.get("arts") or [], L.LEFT, y0, PL_COVER)
    _playlist_details(cr, p.get("name") or "", len(tracks), rx, rw, y0, album_meta_bottom(y0, PL_COVER))
    _cover_buttons(cr, st, rx, y0 + PL_COVER, rw)
    y = list_top - off
    iw = L.INNER_W
    cur = f"stream:{st.stream.track_id}" if getattr(st.stream, "active", False) and p.get("_stream") else st.file
    vis_lo, vis_hi = st.lib.clip
    names = track_titles(tracks)
    for k, t in enumerate(tracks):
        if y + row_h < vis_lo or y - row_h > vis_hi:  # off-screen row
            y += row_h
            continue
        current = bool(cur) and t.get("file") == cur
        ok = t.get("playable", True)
        weight = SEMI
        base = y + _baseline(cr, "Ag", T.body, weight)
        dw = _row_right(cr, t, y, current, baseline=base)
        tw = iw - dw - 20
        tx = L.LEFT
        if current:   # the playing track: static equaliser marker before the title
            iw_, _ih = draw_playing_icon(cr, L.LEFT, base, T.body, GOLD_TEXT)
            tx = L.LEFT + iw_ + 12
            tw -= iw_ + 12
        _text(cr, tx, y, _fit(names[k], T.body, tw, weight), T.body,
              GOLD_TEXT if current else (FG if ok else DIM), weight)
        sub = sub_line(t.get("artist") or "", display_name(t.get("album") or "", kind="album"), lambda s: _width(s, T.body), tw)
        if sub:
            _text(cr, L.LEFT, y + sub_dy, sub, T.body, DIM)
        _hit(st, f"pl-track:{k}", (L.LEFT, y - 8, iw, row_h))
        y += row_h
    if not tracks:
        _text(cr, L.LEFT, y, ui(E.PLAYLIST_EMPTY[0]), T.body, FG)
        _text(cr, L.LEFT, y + 30, ui(E.PLAYLIST_EMPTY[1]), T.body, DIM)
    cr.restore()


def library_stats_line(stats: dict | None, max_w: float | None = None) -> str:
    """'32 albums · 451 tracks · 42h' from stats.json; '' without stats. Parts
    are dropped from the right (hours, then tracks) until it fits max_w."""
    if not isinstance(stats, dict) or not stats.get("ok", True):
        return ""
    try:
        albums, tracks = int(stats.get("albums") or 0), int(stats.get("tracks") or 0)
        hours = float(stats.get("hours") or 0.0)
    except (TypeError, ValueError):
        return ""
    if albums <= 0 and tracks <= 0:
        return ""
    dur = f"{round(hours)}h" if hours >= 1 else f"{round(hours * 60)}m"
    parts = [f"{albums} {'album' if albums == 1 else 'albums'}",
             f"{tracks} {'track' if tracks == 1 else 'tracks'}", dur]
    for n in (3, 2, 1):
        line = " · ".join(parts[:n])
        if max_w is None or _width(line, T.body, 400) <= max_w:
            return line
    return ""


def _stream_empty_copy(st: UIState) -> tuple[str, str]:
    sm = st.streaming
    svc_label = "Qobuz" if sm.service == "qobuz" else "TIDAL"
    if sm.wifi_connecting:
        return ("connecting to wi-fi", f"loading {svc_label} once online")
    if sm.loading:
        return (f"loading {svc_label}", "")
    if sm.signed_in(sm.service) is False:
        return (f"not signed in to {svc_label}", "sign in from settings")
    if sm.error:
        return (sm.error, "pull down to refresh")
    return (f"no {sm.tab} in {svc_label}", "use search or pull to refresh")


def draw_stream_albums(cr, st: UIState) -> None:
    albums = st.streaming.albums
    if not albums:
        _empty(cr, *_stream_empty_copy(st))
        return
    rows = math.ceil(len(albums) / GRID_COLS)
    # Full inner width (no A-Z rail in Streaming mode).
    cov = (L.INNER_W - GRID_GAP * (GRID_COLS - 1)) // GRID_COLS
    ch = cov + GRID_GAP
    framed = _frames()
    off = _scroll_view(cr, st, "s-albums", CONTENT_TOP, CONTENT_BOTTOM, rows * ch)
    for i, a in enumerate(albums):
        r, c = divmod(i, GRID_COLS)
        x = L.LEFT + c * (cov + GRID_GAP)
        y = CONTENT_TOP + r * ch - off
        if y > CONTENT_BOTTOM or y + ch < CONTENT_TOP:
            continue
        _cover(cr, a.get("art") or "", x, y, cov, frame=framed)
        _hit(st, f"s-album:{i}", (x, y, cov, cov))
    cr.restore()


def draw_stream_playlists(cr, st: UIState) -> None:
    pls = st.streaming.playlists
    if not pls:
        _empty(cr, *_stream_empty_copy(st))
        return
    rows = math.ceil(len(pls) / 2)
    ch = playlist_cell_h()
    off = _scroll_view(cr, st, "s-playlists", CONTENT_TOP, CONTENT_BOTTOM, rows * ch)
    col_w = L.INNER_W / 2
    for i, p in enumerate(pls):
        r, c = divmod(i, 2)
        x = L.LEFT + c * col_w
        y = CONTENT_TOP + r * ch - off
        if y > CONTENT_BOTTOM or y + ch < CONTENT_TOP:
            continue
        if p.get("art"):
            _cover(cr, p["art"], x, y, PL_COVER, frame=_frames(), kind="playlist")
        else:
            _mosaic(cr, p.get("arts") or [], x, y, PL_COVER)
        line_h = _body_line_h()
        name_y = y + PL_COVER + 12
        count_y = name_y + line_h + 6
        if _line_fits(name_y, line_h):
            _text(cr, x, name_y, _fit(p.get("name") or "", T.body, col_w - 20, SEMI), T.body, FG, SEMI)
        if _line_fits(count_y, line_h):
            _text(cr, x, count_y, count_label(int(p.get("count") or 0), "track", "tracks"), T.body, DIM)
        _hit(st, f"s-playlist:{i}", (x, y, col_w - 12, ch - SPACE_L))
    cr.restore()


def draw_stream_tracks(cr, st: UIState) -> None:
    tracks = st.streaming.tracks
    if not tracks:
        _empty(cr, *_stream_empty_copy(st))
        return
    line = _body_line_h()
    sub_dy = line + 6
    row_h = max(72, int(round(sub_dy + line + 16)))
    off = _scroll_view(cr, st, "s-tracks", CONTENT_TOP, CONTENT_BOTTOM, len(tracks) * row_h + SPACE_M)
    iw = L.INNER_W
    cur_tid = str(getattr(st.stream, "track_id", "") or "") if getattr(st.stream, "active", False) else ""
    y = CONTENT_TOP - off
    vis_lo, vis_hi = st.lib.clip
    for i, t in enumerate(tracks):
        if y + row_h < vis_lo or y - row_h > vis_hi:
            y += row_h
            continue
        current = bool(cur_tid) and str(t.get("id") or "") == cur_tid
        dur = fmt_time(t.get("duration") or t.get("duration_s") or 0) if (t.get("duration") or t.get("duration_s")) else ""
        dw = _width(dur, T.body) + 12 if dur else 0.0
        tw = iw - dw - 8
        _text(cr, L.LEFT, y, _fit(t.get("title") or EMPTY_VALUE, T.body, tw, SEMI), T.body,
              GOLD_TEXT if current else FG, SEMI)
        if dur:
            _text(cr, L.RIGHT - _width(dur, T.body), y, dur, T.body, GOLD_TEXT if current else DIM)
        sub = sub_line(t.get("artist") or "", t.get("album") or "", lambda s: _width(s, T.body), tw)
        if sub:
            _text(cr, L.LEFT, y + sub_dy, sub, T.body, DIM)
        _hit(st, f"s-track:{i}", (L.LEFT, y - 6, iw, row_h))
        y += row_h
    cr.restore()


def _mode_pill_header(cr, st: UIState) -> float:
    """Right-aligned tappable mode switcher pill in the Library/Streaming header when capstan-stream is available.
    Returns the left x edge of the pill (or search button left) so stats never collide."""
    if not getattr(st, "streaming", None) or not st.streaming.available:
        cx, _cy = search_icon_center()
        return cx - 36
    from capstan_ui.style import draw_round_rect
    from capstan_ui.text import text_size

    streaming = st.streaming.is_streaming
    label = ui("library") if streaming else ui("streaming")
    lw, lh = text_size(label, T.small, bold=True)
    th = text_size("Ag", T.title, bold=True)[1]
    pw = lw + 28.0
    ph = 40.0
    px = float(L.RIGHT) - pw
    py = float(L.TITLE_Y) + (th - ph) / 2.0
    draw_round_rect(cr, px, py, pw, ph, ph / 2.0)
    set_source(cr, GOLD if streaming else TEAL_BORDER, 0.18 if streaming else 0.35)
    cr.fill()
    draw_round_rect(cr, px + 0.5, py + 0.5, pw - 1.0, ph - 1.0, ph / 2.0)
    set_source(cr, GOLD if streaming else MUTED, 0.7 if streaming else 0.45)
    cr.set_line_width(BORDER_THIN)
    cr.stroke()
    _text(cr, px + (pw - lw) / 2.0, py + (ph - lh) / 2.0, label, T.small, GOLD_TEXT if streaming else FG, SEMI)
    st.lib.hits.append(("mode:toggle", (px - 8, py - 10, pw + 16, ph + 20)))
    return px - 18.0


def _library_stats_header(cr, st: UIState, right_limit: float | None = None) -> None:
    """Compact stats line on the title row, right of 'library' (look library_stats)."""
    if not look.get("library_stats"):
        return
    from capstan_ui.text import text_size

    cx, _cy = search_icon_center()
    edge = (cx - 36) if right_limit is None else right_limit
    x0 = L.LEFT + _width(ui("library"), T.title, int(T.title_weight)) + 28
    room = edge - x0
    if room < 60:
        return
    line = library_stats_line(getattr(st.lib, "stats", None), room)
    if not line:
        return
    th = text_size("Ag", T.title, bold=True)[1]
    bh = text_size("Ag", T.body)[1]
    _text(cr, x0, L.TITLE_Y + (th - bh) / 2 + 1, line, T.body, DIM, 400)


def draw_library_screen(cr, st: UIState) -> None:
    st.lib.hits = []
    st.lib.clip = (0.0, float(L.H))
    screen = st.nav.screen
    sm = getattr(st, "streaming", None)
    streaming_mode = bool(sm and sm.is_streaming)
    show_mode_pill = bool(screen == SCREEN_LIBRARY and sm and sm.available)
    _apply_library_metrics(has_mini=st.has_track)
    title_str = "streaming" if (screen == SCREEN_LIBRARY and streaming_mode) else SCREEN_TITLES.get(screen, "library")
    _chrome(
        cr, title_str,
        status=not show_mode_pill,
        search=(screen == SCREEN_LIBRARY and not show_mode_pill),
    )
    if L.HEADER_W:
        st.lib.hits.append(("home-w", L.w_hit()))
    st.lib.hits.append(("title", (L.LEFT - 12, 16, 300, 64)))
    if screen == SCREEN_LIBRARY:
        if not show_mode_pill:
            _search_button(cr, st)
        pill_left = _mode_pill_header(cr, st)
        if not streaming_mode:
            _library_stats_header(cr, st, right_limit=pill_left)
        _tabs(cr, st)
        if streaming_mode:
            {"albums": draw_stream_albums, "playlists": draw_stream_playlists,
             "tracks": draw_stream_tracks}.get(st.streaming.tab, draw_stream_albums)(cr, st)
        else:
            {"albums": draw_albums, "artists": draw_artists, "playlists": draw_playlists}[st.lib.tab](cr, st)
        _pull_overlay(cr, st)
    elif screen == SCREEN_ARTIST:
        draw_artist(cr, st)
    elif screen == SCREEN_ALBUM:
        draw_album_page(cr, st)
    elif screen == SCREEN_PLAYLIST:
        draw_playlist_page(cr, st)
    elif screen == SCREEN_SEARCH:
        from .render_search import draw_search

        draw_search(cr, st)
    st.lib.clip = (0.0, float(L.H))
    if screen == SCREEN_SEARCH and st.search.focused:
        return  # the on-screen keyboard covers the mini player
    _fade_content_bottom(cr)
    if st.has_track:
        _mask_mini_gap(cr)
        _mini_player(cr, st)
    if st.toast:
        # The shared HUD (capstan_ui.hud); bottom edge 14 px above the mini player / dock.
        from capstan_ui import hud
        from capstan_ui.text import text_ink

        hs = hud.style()
        t = _fit(ui(st.toast), T.body, L.INNER_W - 2 * hs.pad - 8)
        anchor = MINI[1] if st.has_track else L.DOCK[1]
        ih = text_ink(t, T.body)[3]
        hud.paint_text(cr, t, T.body, L.LEFT + L.INNER_W / 2.0, anchor - 14 - hs.pad - ih / 2.0, st=hs, color=FG)


# Hit ids that are not buttons or rows: sliders, scroll rail, scrims, the seek bar,
# the cover (a large image, not a control) and background areas.
NO_PRESS = ("seek", "box", "rail", "results", "sheet", "overlay-dismiss", "help-scrim", "help",
            "bio", "title", "home-w", "keyboard", "heart-none", "eq-switch")
NO_PRESS_PREFIX = ("band:", "slider:", "eq-curve", "eq-track")


def pressable(rid: str) -> bool:
    return bool(rid) and rid not in NO_PRESS and not rid.startswith(NO_PRESS_PREFIX)


# Hits that never get the pressed wash (INTERACTION.md 3.x exception): the
# Bare / round icon buttons where a rectangular wash reads as a misplaced box
# (especially on light paper themes like Washi).
NO_PRESS_WASH = frozenset({"mini-play", "back", "w", "search", "search-clear"})
CIRCLE_PRESS_WASH = frozenset({"play", "prev", "next", "heart", "plus", "bar-play", "bar-shuffle"})


def press_visible(st: UIState, now: float | None = None) -> bool:
    """Whether the pressed-row wash should be on screen. While a finger is down it
    is; after a track tap commits it stays until that track is the playing one
    (the now-playing mark takes over) or the hand-off deadline passes."""
    lib = st.lib
    if not lib.pressed or lib.pressed_screen != st.nav.screen:
        return False
    if lib.pressed in NO_PRESS_WASH:
        return False
    if not lib.press_file:
        return True
    import time
    if (time.monotonic() if now is None else now) > lib.press_until:
        return False
    return st.file != lib.press_file


def paint_press(cr, st: UIState) -> None:
    """Pressed wash over the touched row: the same faint accent wash as a pressed
    action button, so every theme keeps its own accent. Painted after the list
    (cached tiles or a full draw alike), so it costs one rounded fill."""
    if not press_visible(st):
        return
    from capstan_ui.controls import paint_press_wash

    r = next((r for rid, r in st.lib.hits if rid == st.lib.pressed), None) or st.lib.pressed_rect
    if r is None:
        return
    if st.lib.pressed in CIRCLE_PRESS_WASH:
        paint_press_wash(cr, r, circle=True)
    else:
        paint_press_wash(cr, r)


def _retheme() -> None:
    global DIM
    from capstan_ui import style

    DIM = style.MUTED
    _WRAP_CACHE.clear()
    G.reset_line_cache()
    _apply_library_metrics()

L.on_dock_style_change("render_library", _apply_library_metrics)
_apply_library_metrics()
