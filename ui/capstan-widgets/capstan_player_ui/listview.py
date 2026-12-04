"""Scrolling list <-> mini-player transition: the one shared helper (rows100p-20261123).

Every scrolling page of the player app (library tabs, artist / album / playlist
pages, search results, vinyl, and the Sound, Phase and Preset list pages) uses
the same three rules, all from this module:

1. **Clip edge.** Content is clipped at `render_library.content_bottom(has_track)`:
   one gap (`mini_gap(SPACE_M)`) above the mini-player's top edge, or above the
   dock when nothing is playing. No row is ever drawn under the mini-player.
2. **Fade.** The last `fade_h()` px above the clip edge fade into the page
   background (`paint_fade`), so a row is never cut mid-glyph by a hard line.
   Token: optional theme `[capstan] list_fade_h` (design px, 8..64), default 32.
3. **Bottom inset.** A list that is longer than its view gets `inset()` (= the fade
   height) of blank space after its last row (`extent`), so the last row can be
   scrolled fully clear of the fade and the mini-player. A list that fits with
   its inset does not scroll.

The mini-player itself is not touched here (`finish` only calls the existing
painter), so its title, album, time, progress bar and play/pause stay put.
`Body` is the scroll container the list-skin pages (Sound, Phase, Preset) use:
the layout stays in page coordinates, drawing is translated, and the hits
are shifted and clipped to the view.
"""
from __future__ import annotations


FADE_H = 32.0           # design px; theme [capstan] list_fade_h overrides
FADE_MIN, FADE_MAX = 8.0, 64.0


def fade_h() -> float:
    """Height of the bottom fade, design px (also the bottom inset)."""
    v = None
    try:
        from capstan_ui import theme

        v = theme.current().token("capstan", "list_fade_h")
    except Exception:
        v = None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(max(FADE_MIN, min(FADE_MAX, v)))
    return FADE_H


def inset() -> float:
    """Blank space after the last row of a scrolling list, design px."""
    return fade_h()


def extent(content_h: float, view_h: float) -> float:
    """Scrollable content height: `content_h` plus the bottom inset, but only
    when the list does not already fit above the fade (a list that fits as is
    keeps its own height and does not scroll)."""
    content_h = float(content_h)
    if content_h + inset() > float(view_h) + 0.01:
        return content_h + inset()
    return content_h


def view_bottom(st) -> float:
    """Clip edge of every scrolling list on this screen (see module doc)."""
    from . import render_library as RL

    return float(RL.content_bottom(bool(st.has_track)))


def paint_fade(cr, bottom: float | None = None) -> None:
    """Fade the last `fade_h()` px above `bottom` into the page background."""
    import cairo

    from . import layout as L
    from . import render_library as RL

    if bottom is None:
        bottom = RL.CONTENT_BOTTOM
    fade = fade_h()
    y0 = float(bottom) - fade
    base = RL.TILE_BG if RL._frames() else RL.FULL_BG   # frameless: no panel fill to fade into
    r, g, b = base[0], base[1], base[2]
    a = base[3] if len(base) > 3 else 1.0
    pat = cairo.LinearGradient(0, y0, 0, bottom)
    pat.add_color_stop_rgba(0.0, r, g, b, 0.0)
    pat.add_color_stop_rgba(1.0, r, g, b, a)
    cr.save()
    cr.rectangle(L.PANEL[0] + 2, y0, L.PANEL[2] - 4, fade)
    cr.clip()
    cr.set_source(pat)
    cr.paint()
    cr.restore()


def finish(cr, st, *, fade: bool = True) -> None:
    """End of a scrolling page: fade at the clip edge, then the mini-player
    (when a track is loaded) exactly where it always is."""
    from . import render_library as RL

    bottom = view_bottom(st)
    if fade:
        paint_fade(cr, bottom)
    if st.has_track:
        RL._mask_mini_gap(cr, bottom)
        RL._mini_player(cr, st)


class Body:
    """Scrolling body of a list-skin page (fixed header, scrolling rows).

    Usage in a draw function, after the header is painted::

        body = Body(st, "phase", top=geo["content_top"], content_end=lay["bottom"])
        body.enter(cr)
        ...paint rows, append hits to st.lib.hits...
        body.leave(cr)          # restores the clip, shifts + clips the new hits
        listview.finish(cr, st)
    """

    def __init__(self, st, key: str, *, top: float, content_end: float) -> None:
        self.st, self.key = st, key
        self.top = float(top)
        self.bottom = max(self.top, view_bottom(st))
        lib = st.lib
        view_h = self.bottom - self.top
        lib.content_h[key] = extent(float(content_end) - self.top, view_h)
        lib.view_h[key] = view_h
        lib.scroll[key] = lib.clamp_scroll(key, lib.scroll.get(key, 0.0))
        self.scroll = lib.scroll[key]
        self.off = self.scroll + lib.overscroll.get(key, 0.0)   # rubber band: a pure translation
        self.scrollable = lib.content_h[key] > view_h + 0.01
        self._mark = len(lib.hits)

    def enter(self, cr) -> None:
        from . import layout as L

        self._mark = len(self.st.lib.hits)
        cr.save()
        cr.rectangle(L.PANEL[0] + 2, self.top, L.PANEL[2] - 4, self.bottom - self.top)
        cr.clip()
        cr.translate(0.0, -self.off)

    def leave(self, cr) -> None:
        cr.restore()
        hits = self.st.lib.hits
        moved = self.place(hits[self._mark:])
        del hits[self._mark:]
        hits.extend(moved)

    def place(self, hits) -> list[tuple[str, tuple[float, float, float, float]]]:
        """Page-coordinate hits -> screen hits: shifted by the scroll offset
        and cut to the view, so nothing under the header, the fade or the
        mini-player is tappable."""
        return clip_hits([(rid, (x, y - self.off, w, h)) for rid, (x, y, w, h) in hits], self.top, self.bottom)


def clip_hits(hits, top: float, bottom: float) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Cut screen-coordinate hit rects to [top, bottom]; drop what is outside."""
    out: list[tuple[str, tuple[float, float, float, float]]] = []
    for rid, (x, y, w, h) in hits:
        y0, y1 = max(y, top), min(y + h, bottom)
        if y1 - y0 >= 1.0:
            out.append((rid, (x, y0, w, y1 - y0)))
    return out


__all__ = ["Body", "FADE_H", "clip_hits", "extent", "fade_h", "finish", "inset", "paint_fade", "view_bottom"]
