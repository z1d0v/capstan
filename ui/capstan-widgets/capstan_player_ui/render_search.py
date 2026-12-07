"""Cairo drawing for the search screen (capstan-player-ui).

Field at the top (thin solid frame, gold while it has focus, a blinking
2 px accent caret: capstan_player_ui.caret),
then either recent searches, or results grouped as artists / albums /
tracks (at most five each, then "show all"), or a calm "no matches" line.
Matched letters are set in the accent only: gold, same weight, never
underlined. Results end above capstan-osk while the field has focus.
Nothing here plays: taps only open artist and album pages.
"""
from __future__ import annotations

from capstan_ui.typography import T

import math
from typing import Any

from capstan_ui.style import ACCENT, BORDER_THIN, FG, GOLD, GOLD_TEXT, STROKE, TEAL_BORDER, set_source
from capstan_ui.theme import to_hex

from . import empty as E
from . import layout as L
from .case import ui
from .library import count_label, sub_line
from .model import UIState
from .render import SEMI, _fit, _hline, _layout, _pango, _text, _width
from . import render_library as _lib
from .render_library import (
    _cover,
    _empty,
    _hit,
    _scroll_view,
)
from .search import highlight, visible
from . import caret

FIELD_Y = 92
FIELD_H = 72
RESULTS_TOP = FIELD_Y + FIELD_H + 22
HEAD_H = 46
ROW_H = 84
THUMB = 60
MORE_H = 56
RECENT_H = 62
CLEAR_W = 56


def _dim():
    from . import render_library

    return render_library.DIM


def results_bottom(st: UIState) -> float:
    if st.search.focused:
        return L.H - L.osk_design_h(st.scale or None) - 12
    return _lib.content_bottom(st.has_track)


def marked(cr, x: float, y: float, text: str, query: str, size: int, color, weight: int = 400) -> float:
    """One line with the query's letters in the accent (no underline, same weight)."""
    from gi.repository import GLib

    Pango, PangoCairo = _pango()
    spans = highlight(query, text)
    lay = _layout(cr, text, size, weight)
    if spans:
        gold = to_hex(GOLD_TEXT)
        parts, at = [], 0
        for a, b in spans:
            parts.append(GLib.markup_escape_text(text[at:a]))
            parts.append(f"<span foreground='{gold}' underline='none'>{GLib.markup_escape_text(text[a:b])}</span>")
            at = b
        parts.append(GLib.markup_escape_text(text[at:]))
        lay.set_markup("".join(parts), -1)
    set_source(cr, color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, lay)
    return float(lay.get_pixel_extents()[1].width)


def _field(cr, st: UIState) -> None:
    se = st.search
    x, y, w, h = L.LEFT, FIELD_Y, L.INNER_W, FIELD_H
    cr.new_path()
    set_source(cr, GOLD if se.focused else TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.rectangle(x + 0.5, y + 0.5, w - 1, h - 1)
    cr.stroke()
    ix = x + 34
    from capstan_ui import icons as theme_icons
    theme_icons.paint(cr, "search", ix, y + h / 2, 28, _dim(), fit="ink")
    tx = x + 62
    right = x + w - (CLEAR_W + 8 if se.query else 16)
    shown = se.query
    while shown and _width(shown, T.title) > right - tx - 6:
        shown = shown[1:]  # an input keeps its end in view while typing
    tw = _text(cr, tx, y + (h - 30) / 2, shown, T.title, FG) if shown else 0.0
    if not shown:
        hint = (
            f"search {'Qobuz' if st.streaming.service == 'qobuz' else 'TIDAL'}"
            if getattr(st, "streaming", None) and st.streaming.is_streaming
            else E.SEARCH_HINT
        )
        _text(cr, tx, y + (h - 28) / 2, _fit(ui(hint), T.body, right - tx), T.body, _dim())
    se.caret_rect = caret_rect(st, tx + tw + 2)
    if caret.is_on(se):
        cx, cy, cw, ch = se.caret_rect
        _hline(cr, cx, cy, cw, ACCENT, 1.0, ch)
    if se.query:
        st.lib.hits.append(("search-clear", (x + w - CLEAR_W - 4, y, CLEAR_W + 4, h)))
        cx, cy = x + w - CLEAR_W / 2 - 6, y + h / 2
        cr.new_path()
        set_source(cr, FG)
        cr.set_line_width(STROKE)
        for dx in (-1, 1):
            cr.move_to(cx - 9, cy - 9 * dx)
            cr.line_to(cx + 9, cy + 9 * dx)
        cr.stroke()
    st.lib.hits.append(("search-field", (x, y, w, h)))


def caret_rect(st: UIState, x: float) -> tuple[float, float, float, float]:
    """The caret: 2 px wide, the full line height of the field text (T.title),
    top-aligned with that text."""
    from capstan_ui.text import text_size

    line_h = float(text_size("Ag", T.title)[1])
    y = FIELD_Y + (FIELD_H - 30) / 2
    return (float(round(x)), float(round(y)), float(caret.WIDTH), float(round(line_h)))


def paint_caret(cr, st: UIState) -> bool:
    """Repaint only the caret rectangle (blink toggle): the page and panel
    background under it, then the caret if it is in its on phase. False when
    there is no caret rectangle to paint (the caller draws the full screen)."""
    r = st.search.caret_rect
    if not r:
        return False
    from capstan_ui import look
    from capstan_ui.style import RADIUS, TILE_BG, draw_round_rect

    from .render import _paint_full_bg

    x, y, w, h = r
    cr.save()
    cr.rectangle(x, y, w, h)   # never past the caret: the glyphs 2 px to its left stay
    cr.clip()
    _paint_full_bg(cr)
    if look.frames():
        px, py, pw, ph = L.PANEL
        draw_round_rect(cr, px + 1, py + 1, pw - 2, ph - 2, RADIUS)
        set_source(cr, TILE_BG)
        cr.fill()
    if caret.is_on(st.search):
        _hline(cr, x, y, w, ACCENT, 1.0, h)
    cr.restore()
    return True


def _thumb(cr, st: UIState, hit: dict[str, Any], x: float, y: float) -> None:
    lib = st.lib
    if hit["kind"] == "artist":
        albums = lib.artists[hit["index"]].get("albums") or []
        art = next((a.get("art") for a in albums if a.get("art")), "")
        cr.save()
        cr.arc(x + THUMB / 2, y + THUMB / 2, THUMB / 2, 0, 2 * math.pi)
        cr.clip()
        _cover(cr, art or "", x, y, THUMB, frame=False, kind="artist")
        cr.restore()
        cr.new_path()
        set_source(cr, TEAL_BORDER)
        cr.set_line_width(BORDER_THIN)
        cr.arc(x + THUMB / 2, y + THUMB / 2, THUMB / 2 - 0.5, 0, 2 * math.pi)
        cr.stroke()
        return
    if hit["kind"] == "album":
        art = lib.albums[hit["index"]].get("art") or ""
    else:
        art = _album_art(st, st.search.tracks[hit["index"]])
    _cover(cr, art, x, y, THUMB)


def _album_art(st: UIState, t: dict[str, Any]) -> str:
    lib = st.lib
    cache = getattr(lib, "_art_by_album", None)
    if cache is None or cache[0] != (id(lib.albums), len(lib.albums)):
        m = {((a.get("artist") or "").casefold(), (a.get("title") or "").casefold()): a.get("art") or ""
             for a in lib.albums}
        cache = ((id(lib.albums), len(lib.albums)), m)
        lib._art_by_album = cache
    key = ((t.get("album_artist") or t.get("artist") or "").casefold(), (t.get("album") or "").casefold())
    art = cache[1].get(key)
    if art is None:  # album artist not tagged: match on the album title alone
        art = next((v for (_ar, al), v in cache[1].items() if al == key[1]), "")
    return art or ""


def _row(cr, st: UIState, hit: dict[str, Any], y: float) -> None:
    q = st.search.query
    x = L.LEFT
    _thumb(cr, st, hit, x, y + (ROW_H - THUMB) / 2)
    tx = x + THUMB + 18
    tw = L.RIGHT - tx
    label = _fit(hit["label"], T.body, tw, SEMI)
    marked(cr, tx, y + 13, label, q, T.body, FG, SEMI)
    dim = _dim()
    if hit["kind"] == "artist":
        n = len(st.lib.artists[hit["index"]].get("albums") or [])
        _text(cr, tx, y + 43, count_label(n, "album", "albums"), T.body, dim)
    elif hit["kind"] == "album":
        a = st.lib.albums[hit["index"]]
        sub = hit.get("sub") or ""
        year = str(a.get("year") or "")[:4]
        line = sub_line(sub, year, lambda s: _width(s, T.body), tw) if year else _fit(sub, T.body, tw)
        marked(cr, tx, y + 43, line, q, T.body, dim)
    else:
        line = sub_line(hit.get("artist") or "", hit.get("album") or "", lambda s: _width(s, T.body), tw)
        marked(cr, tx, y + 43, line, q, T.body, dim)
    rid = {"artist": "s-artist", "album": "s-album", "track": "s-track"}[hit["kind"]]
    _hit(st, f"{rid}:{hit['index']}", (L.LEFT - 8, y, L.INNER_W + 16, ROW_H))


def _results_height(groups, expanded: str) -> float:
    h = 0.0
    for _s, hits, total in groups:
        h += HEAD_H + len(hits) * ROW_H + (MORE_H if (total > len(hits) and not expanded) else 0) + 16
    return h


def _draw_results(cr, st: UIState, results: dict[str, list[dict[str, Any]]], bottom: float) -> None:
    se = st.search
    groups = visible(results, se.expanded)
    content_h = _results_height(groups, se.expanded)
    off = _scroll_view(cr, st, "search", RESULTS_TOP, bottom, content_h)
    y = RESULTS_TOP - off
    dim = _dim()
    for section, hits, total in groups:
        _text(cr, L.LEFT, y + 8, ui(section), T.body, dim, SEMI)
        n = str(total)
        _text(cr, L.RIGHT - _width(n, T.body), y + 10, n, T.body, dim)
        _hline(cr, L.LEFT, y + HEAD_H - 8, L.INNER_W, TEAL_BORDER, 0.6)
        y += HEAD_H
        for hit in hits:
            if RESULTS_TOP - ROW_H < y < bottom:
                _row(cr, st, hit, y)
            y += ROW_H
        if total > len(hits) and not se.expanded:
            label = f"{ui(E.SEARCH_SHOW_ALL)} {total}"
            _text(cr, L.LEFT, y + 14, label, T.body, GOLD_TEXT, SEMI)
            lw = _width(label, T.body, SEMI)
            cx, cy = L.LEFT + lw + 18, y + 26
            cr.new_path()
            set_source(cr, GOLD)
            cr.set_line_width(STROKE)
            cr.move_to(cx - 3, cy - 7)
            cr.line_to(cx + 4, cy)
            cr.line_to(cx - 3, cy + 7)
            cr.stroke()
            _hit(st, f"show-all:{section}", (L.LEFT - 8, y, L.INNER_W + 16, MORE_H))
            y += MORE_H
        y += 16
    cr.restore()


def _draw_recent(cr, st: UIState, bottom: float) -> None:
    se = st.search
    dim = _dim()
    if not se.recent:
        _empty(cr, *E.SEARCH_NO_RECENT, top=RESULTS_TOP, bottom=bottom)
        return
    y = RESULTS_TOP
    _text(cr, L.LEFT, y + 8, ui(E.SEARCH_RECENT), T.body, dim, SEMI)
    clear = ui(E.SEARCH_CLEAR)
    cw = _width(clear, T.body)
    _text(cr, L.RIGHT - cw, y + 9, clear, T.body, dim)
    st.lib.hits.append(("recent-clear", (L.RIGHT - cw - 16, y, cw + 24, HEAD_H)))
    _hline(cr, L.LEFT, y + HEAD_H - 8, L.INNER_W, TEAL_BORDER, 0.6)
    y += HEAD_H
    for i, q in enumerate(se.recent):
        if y + RECENT_H > bottom:
            break
        _text(cr, L.LEFT, y + 16, _fit(q, T.body, L.INNER_W), T.body, FG)
        _hline(cr, L.LEFT, y + RECENT_H - 1, L.INNER_W, TEAL_BORDER, 0.35)
        st.lib.hits.append((f"recent:{i}", (L.LEFT - 8, y, L.INNER_W + 16, RECENT_H)))
        y += RECENT_H


def _draw_stream_search(cr, st: UIState, bottom: float) -> None:
    sm = st.streaming
    q = st.search.query
    svc = "Qobuz" if sm.service == "qobuz" else "TIDAL"
    if sm.search_loading and not (sm.search_albums or sm.search_tracks):
        _empty(cr, f"searching {svc}", "", top=RESULTS_TOP, bottom=bottom)
        return
    if not (sm.search_albums or sm.search_tracks):
        if sm.error:
            _empty(cr, sm.error, "", top=RESULTS_TOP, bottom=bottom)
        else:
            _empty(cr, E.no_matches(q.strip()), f"on {svc}", top=RESULTS_TOP, bottom=bottom)
        return
    sections: list[tuple[str, str, list[dict[str, Any]]]] = []
    if sm.search_albums:
        sections.append(("albums", "ss-album", sm.search_albums))
    if sm.search_tracks:
        sections.append(("tracks", "ss-track", sm.search_tracks))
    content_h = sum(HEAD_H + len(items) * ROW_H + 16 for _s, _p, items in sections)
    off = _scroll_view(cr, st, "search", RESULTS_TOP, bottom, content_h)
    y = RESULTS_TOP - off
    dim = _dim()
    for sec, prefix, items in sections:
        _text(cr, L.LEFT, y + 8, ui(sec), T.body, dim, SEMI)
        n = str(len(items))
        _text(cr, L.RIGHT - _width(n, T.body), y + 10, n, T.body, dim)
        _hline(cr, L.LEFT, y + HEAD_H - 8, L.INNER_W, TEAL_BORDER, 0.6)
        y += HEAD_H
        for i, item in enumerate(items):
            if RESULTS_TOP - ROW_H < y < bottom:
                _cover(cr, item.get("art") or "", L.LEFT, y + (ROW_H - THUMB) / 2, THUMB)
                tx = L.LEFT + THUMB + 18
                tw = L.RIGHT - tx
                title = _fit(item.get("title") or "", T.body, tw, SEMI)
                marked(cr, tx, y + 13, title, q, T.body, FG, SEMI)
                if prefix == "ss-album":
                    year = str(item.get("year") or "")[:4]
                    sub = sub_line(item.get("artist") or "", year, lambda s: _width(s, T.body), tw) if year else _fit(item.get("artist") or "", T.body, tw)
                else:
                    sub = sub_line(item.get("artist") or "", item.get("album") or "", lambda s: _width(s, T.body), tw)
                if sub:
                    marked(cr, tx, y + 43, sub, q, T.body, dim)
                _hit(st, f"{prefix}:{i}", (L.LEFT - 8, y, L.INNER_W + 16, ROW_H))
            y += ROW_H
        y += 16
    cr.restore()


def draw_search(cr, st: UIState) -> None:
    se = st.search
    _field(cr, st)
    bottom = results_bottom(st)
    st.lib.view_h["search"] = bottom - RESULTS_TOP
    if not se.query.strip():
        _draw_recent(cr, st, bottom)
    elif getattr(st, "streaming", None) and st.streaming.is_streaming:
        _draw_stream_search(cr, st, bottom)
    else:
        results = se.results(st.lib.artists, st.lib.albums)
        if not any(results.values()):
            words = se.query.split()
            while len(words) > 1 and _width(ui(E.no_matches(" ".join(words))), T.body) > L.INNER_W:
                words = words[:-1]  # shorten the query by words, keep both quotes
            _empty(cr, E.no_matches(" ".join(words)), E.SEARCH_SUB, top=RESULTS_TOP, bottom=bottom)
        else:
            _draw_results(cr, st, results, bottom)
    st.lib.clip = (0.0, float(L.H))
    st.lib.hits.append(("results", (L.LEFT, RESULTS_TOP, L.INNER_W, bottom - RESULTS_TOP)))
