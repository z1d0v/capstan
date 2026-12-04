"""Pre-rendered scroll strip (tile cache) for the library lists.

While a list scrolls, a frame is no longer "draw everything in Python": the
list content is rendered once, with the EXISTING draw functions, into tiles
of TILE_H screen pixels, and a frame copies 2-3 tiles at a whole-pixel
offset (pixman memcpy path), then the bottom fade. The app damages only the
list rectangle while scrolling, so the header, rail, mini player and dock are
not repainted.

Lists covered: library albums / artists / playlists tabs, album page,
playlist page, search results. (The player queue is not covered yet; it
culls rows and benefits from the layout and title caches.)

Rules:
* Tiles are built by build_step(), which the app calls from a low-priority
  idle source only while no finger is down and no fling runs. A frame never
  builds a tile: if a needed tile is missing, draw() returns False and the
  normal full draw runs (correct, just slower).
* Hit-testing is identical to the full draw: list hit rects are recorded
  once per content (probe draw, scroll 0, no clipping) with the same
  clipping rule as render_library._hit applied per frame; the rest of the
  hits come from the last full draw, in the same order.
* Invalidation: the signature covers screen/tab/sort, data content (a
  digest computed when the list object changes), theme, window scale,
  content bottom (mini player shown or not), now-playing file and search
  highlight; invalidate() is called on theme change.
* Visual: identical except that a text line crossing the bottom edge is
  clipped under the fade instead of being hidden.
All of this runs on the GTK main thread only (it patches render module
globals for the duration of a tile build).
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

import cairo

from . import layout as L
from . import render_library as RL
from .pages import SCREEN_ALBUM, SCREEN_LIBRARY, SCREEN_PLAYLIST, SCREEN_SEARCH
from .pixels import blit, pixel_scale, snap
from capstan_ui import config as _config

TILE_H = 512                    # screen pixels
MAX_BYTES = 48 * 1024 * 1024    # tile budget; beyond it, keep tiles near the view
SLACK = 2.0                     # design px of damage rounding tolerated around the list
_GEN = [0]                      # bumped by invalidate()


def invalidate() -> None:
    """Drop every cached strip (theme change, scale change...)."""
    _GEN[0] += 1


@contextmanager
def _patched(*pairs):
    """_patched((module, {"name": value}), ...) for the duration of a build."""
    saved = []
    try:
        for mod, attrs in pairs:
            for k, v in attrs.items():
                saved.append((mod, k, getattr(mod, k)))
                setattr(mod, k, v)
        yield
    finally:
        for mod, k, v in reversed(saved):
            setattr(mod, k, v)


def _digest(items: Any, fields: tuple[str, ...]) -> str:
    h = hashlib.blake2b(digest_size=12)
    for it in items or []:
        if isinstance(it, dict):
            for f in fields:
                h.update(repr(it.get(f)).encode("utf-8", "replace"))
                h.update(b"\x1f")
        h.update(b"\x1e")
    return h.hexdigest()


# (id, len, first field) -> (the list itself, its digest). The entry holds the
# list so its id cannot be reused by a different list while the entry lives; a
# freed list whose address was recycled used to return the old list's digest.
_DIGESTS: dict[tuple[int, int, str], tuple[Any, str]] = {}


def _content_key(obj: Any, fields: tuple[str, ...]) -> str:
    key = (id(obj), len(obj or []), fields[0] if fields else "")
    hit = _DIGESTS.get(key)
    if hit is not None and hit[0] is obj:
        return hit[1]
    if len(_DIGESTS) > 64:
        _DIGESTS.clear()
    d = _digest(obj, fields)
    _DIGESTS[key] = (obj, d)
    return d


# ------------------------------------------------------------------ list specs

class Spec:
    """Where a list lives on screen and how to draw only its content."""

    def __init__(self, kind: str, key: str, top: float, bottom: float, x0: float, x1: float,
                 rail: bool, sig: tuple):
        self.kind, self.key, self.top, self.bottom = kind, key, top, bottom
        self.x0, self.x1, self.rail, self.sig = x0, x1, rail, sig

    def rect(self) -> tuple[float, float, float, float]:
        return (self.x0, self.top, self.x1 - self.x0, self.bottom - self.top)


_ALBUM_FIELDS = ("title", "artist", "art", "letter", "year")
_ARTIST_FIELDS = ("name", "letter", "albums")
_PL_FIELDS = ("name", "count", "arts")
_TRACK_FIELDS = ("title", "artist", "album", "file", "path", "track_no", "duration_s", "playable")


def spec_for(st) -> Spec | None:
    """The cacheable list on the current screen, or None (overlay, toast,
    rail drag, keyboard up, empty list...)."""
    nav = st.nav
    if getattr(nav, "overlay", "") or st.toast or getattr(st, "help_topic", ""):
        return None
    lib = st.lib
    RL._apply_library_metrics(has_mini=st.has_track)
    # list content starts at L.LEFT (the gold highlight frame at LEFT-10.5); stay clear
    # of the panel border's antialiased inner pixels
    panel_x0 = max(L.PANEL[0] + 4, L.LEFT - 16)
    panel_x1 = min(L.PANEL[0] + L.PANEL[2] - 4, L.RIGHT + 16)
    base = (_GEN[0], _theme_key(), nav.screen, RL.CONTENT_BOTTOM, st.has_track, L.W, L.H)
    if nav.screen == SCREEN_LIBRARY:
        if lib.rail_letter:
            return None
        tab = lib.tab
        if tab == "albums" and lib.albums:
            return Spec("albums", "albums", RL.CONTENT_TOP, RL.CONTENT_BOTTOM, panel_x0,
                        L.RIGHT - RL.RAIL_W - 6, True,
                        base + (tab, lib.sort, _content_key(lib.albums, _ALBUM_FIELDS)))
        if tab == "artists" and lib.artists:
            return Spec("artists", "artists", RL.CONTENT_TOP, RL.CONTENT_BOTTOM, panel_x0,
                        L.RIGHT - RL.RAIL_W - 6, True,
                        base + (tab, _content_key(lib.artists, _ARTIST_FIELDS)))
        if tab == "playlists" and lib.playlists:
            return Spec("playlists", "playlists", RL.CONTENT_TOP, RL.CONTENT_BOTTOM, panel_x0, panel_x1, False,
                        base + (tab, _content_key(lib.playlists, _PL_FIELDS)))
        return None
    if nav.screen == SCREEN_ALBUM:
        a = lib.album or {}
        if not a.get("tracks_list") or a.get("scroll_to_highlight"):
            return None
        return Spec("album", "album", RL.PAGE_TOP, RL.CONTENT_BOTTOM, panel_x0, panel_x1, False,
                    base + (id(a), a.get("highlight") or "", round(RL.search_pick_alpha(a), 2), st.file or "", a.get("title"), a.get("art"),
                            _content_key(a.get("tracks_list"), _TRACK_FIELDS), repr(a.get("notes"))))
    if nav.screen == SCREEN_PLAYLIST:
        p = lib.playlist or {}
        if not p.get("tracks"):
            return None
        return Spec("playlist", "playlist", RL.PAGE_TOP, RL.CONTENT_BOTTOM, panel_x0, panel_x1, False,
                    base + (id(p), st.file or "", p.get("name"), repr(p.get("arts")),
                            _content_key(p.get("tracks"), _TRACK_FIELDS)))
    if nav.screen == SCREEN_SEARCH:
        se = st.search
        if se.focused or not se.query.strip():
            return None
        from . import render_search as RS

        results = se.results(lib.artists, lib.albums)
        if not any(results.values()):
            return None
        sig = repr([(k, [(h.get("kind"), h.get("index"), h.get("label"), h.get("sub")) for h in v])
                    for k, v in results.items()])
        return Spec("search", "search", RS.RESULTS_TOP, RS.results_bottom(st), panel_x0, panel_x1, False,
                    base + (se.query, se.expanded, st.file or "", hashlib.blake2b(sig.encode(), digest_size=12).hexdigest(),
                            _content_key(lib.albums, ("art",)), len(getattr(se, "tracks", []) or [])))
    return None


def _draw_list(spec: Spec, cr, st, list_bottom: float) -> None:
    """Run the real content draw for `spec` (callers patch _scroll_view etc.)."""
    if spec.kind == "albums":
        RL.draw_albums(cr, st)
    elif spec.kind == "artists":
        RL.draw_artists(cr, st)
    elif spec.kind == "playlists":
        RL.draw_playlists(cr, st)
    elif spec.kind == "album":
        RL.draw_album_page(cr, st)
    elif spec.kind == "playlist":
        RL.draw_playlist_page(cr, st)
    elif spec.kind == "search":
        from . import render_search as RS

        results = st.search.results(st.lib.artists, st.lib.albums)
        RS._draw_results(cr, st, results, list_bottom)


def _list_patches(spec: Spec, sv: Callable, bottom: float, rl_extra: dict | None = None,
                  rs_extra: dict | None = None):
    from . import render_search as RS

    rl = {"_scroll_view": sv, "_rail": lambda *a, **k: None, "CONTENT_BOTTOM": bottom}
    rl.update(rl_extra or {})
    rs = {"_scroll_view": sv}
    rs.update(rs_extra or {})
    return ((RL, rl), (RS, rs))


# ------------------------------------------------------------------ the cache

class Strip:
    def __init__(self, spec: Spec, p: float):
        self.spec, self.p = spec, p
        self.sig = spec.sig + (round(p, 6),)
        self.content_h: float | None = None
        self.hits: list[tuple[str, tuple[float, float, float, float], bool]] = []
        self.tiles: dict[int, cairo.ImageSurface] = {}
        self.font_options: cairo.FontOptions | None = None
        # whole pixels inside the list clip, so the panel border is never painted over
        self.px0 = int(math.ceil(spec.x0 * p - 1e-6))
        self.px1 = int(math.floor(spec.x1 * p + 1e-6))
        self.ptop = int(round(spec.top * p))

    @property
    def tile_w(self) -> int:
        return self.px1 - self.px0

    def n_tiles(self) -> int:
        if self.content_h is None:
            return 0
        return max(1, int(math.ceil(self.content_h * self.p / TILE_H)))

    def tile_bytes(self) -> int:
        return self.tile_w * TILE_H * 4

    def complete_for(self, off: float) -> bool:
        if self.content_h is None:
            return False
        for i in self.visible_tiles(off):
            if i not in self.tiles:
                return False
        return True

    def visible_tiles(self, off: float) -> range:
        o = int(round(off * self.p))
        vh = int(round(self.spec.bottom * self.p)) - self.ptop
        return range(max(0, o // TILE_H), min(self.n_tiles() - 1, (o + vh - 1) // TILE_H) + 1)


class ListCache:
    """One strip at a time (the list on screen)."""

    def __init__(self) -> None:

        # CAPSTAN_UI_TILES=0: always draw lists directly (A/B testing, bug hunts)
        self.enabled = _config.get("CAPSTAN_UI_TILES", "1") not in ("0", "off", "no")
        self.strip: Strip | None = None
        self.prefix: list | None = None   # hits drawn before the list in the last full draw
        self.suffix: list | None = None   # ... and after it
        self.composed = 0                 # counters (tests, frame log)
        self.full = 0

    # -------------------------------------------------- state
    def _current(self, st, p: float) -> Strip | None:
        spec = spec_for(st)
        if spec is None or p <= 0:
            return None
        sig = spec.sig + (round(p, 6),)
        if self.strip is None or self.strip.sig != sig:
            self.strip = Strip(spec, p)
            self.prefix = self.suffix = None
        else:
            self.strip.spec = spec  # same content; refresh geometry objects
        return self.strip

    def viewport(self, st) -> tuple[float, float, float, float] | None:
        """List rectangle (design px) when the next scroll frame can be composed."""
        s = self.strip
        if s is None or self.prefix is None:
            return None
        spec = spec_for(st)
        if spec is None or spec.sig + (round(s.p, 6),) != s.sig:
            return None
        if not s.complete_for(st.lib.scroll.get(spec.key, 0.0) + st.lib.overscroll.get(spec.key, 0.0)):
            return None
        return spec.rect()

    def disable(self) -> None:
        self.enabled, self.strip, self.prefix, self.suffix = False, None, None, None

    def needs_build(self, st, p: float) -> bool:
        if not self.enabled:
            return False
        s = self._current(st, p)
        if s is None:
            return False
        if s.content_h is None:
            return True
        want = self._wanted(s, st.lib.scroll.get(s.spec.key, 0.0))
        return any(i not in s.tiles for i in want)

    def _wanted(self, s: Strip, off: float) -> list[int]:
        """Tiles to keep, nearest to the view first, within the byte budget."""
        n = s.n_tiles()
        cap = max(4, MAX_BYTES // max(1, s.tile_bytes()))
        vis = s.visible_tiles(off)
        mid = (vis.start + vis.stop - 1) / 2 if len(vis) else 0
        order = sorted(range(n), key=lambda i: (abs(i - mid), i))
        return order[:cap]

    # -------------------------------------------------- building (idle only)
    def build_step(self, st, p: float) -> bool:
        """Do one unit of work. Returns True while more work remains."""
        s = self._current(st, p)
        if s is None:
            return False
        if s.content_h is None:
            self._probe(s, st)
            return True
        off = st.lib.scroll.get(s.spec.key, 0.0)
        want = self._wanted(s, off)
        for i in list(s.tiles):
            if i not in want:
                del s.tiles[i]
        for i in want:
            if i not in s.tiles:
                s.tiles[i] = self._render_tile(s, st, i)
                return any(j not in s.tiles for j in want)
        return False

    def build_all(self, st, p: float) -> None:
        """Synchronous build (tests, benchmarks). The app uses build_step from idle."""
        while self.build_step(st, p):
            pass

    def _probe(self, s: Strip, st) -> None:
        """Content height and every list hit rect, in content coordinates."""
        spec = s.spec
        lib = st.lib
        saved = (list(lib.hits), lib.clip, dict(lib.scroll), dict(lib.view_h), dict(lib.content_h))
        lib.hits = []
        captured: dict[str, float] = {}

        def sv(cr, st_, key, top, bottom, content_h):
            from . import listview

            content_h = listview.extent(content_h, spec.bottom - spec.top)   # bottom inset (as _scroll_view)
            captured["h"] = content_h
            st_.lib.content_h[key] = content_h
            st_.lib.clip = (-1e12, 1e12)
            cr.save()
            return 0.0

        def hit(st_, rid, r):
            st_.lib.hits.append((rid, tuple(r), True))

        from . import render as R

        surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
        cr = cairo.Context(surf)
        noop = lambda *a, **k: None

        def text(_cr, _x, _y, t, size, color=None, weight=400, alpha=1.0):
            return R._width(t, size, weight)

        def marked(_cr, _x, _y, t, _q, size, _color, weight=400):
            return R._width(t, size, weight)

        big = 1e12
        stubs = {"_hit": hit, "_cover": noop, "_mosaic": noop, "_text": text}
        try:
            with _patched(*_list_patches(spec, sv, big, stubs,
                                         {"_hit": hit, "_cover": noop, "_thumb": noop, "_text": text,
                                          "marked": marked})):
                _draw_list(spec, cr, st, big)
        finally:
            raw = lib.hits
            lib.hits, lib.clip = saved[0], saved[1]
            lib.scroll.clear(); lib.scroll.update(saved[2])
            lib.view_h.clear(); lib.view_h.update(saved[3])
            lib.content_h.clear(); lib.content_h.update(saved[4])
        top = spec.top
        s.hits = [(h[0], (h[1][0], h[1][1] - top, h[1][2], h[1][3]), len(h) == 3) for h in raw]
        s.content_h = float(captured.get("h", 0.0))

    def _render_tile(self, s: Strip, st, i: int) -> cairo.ImageSurface:
        spec, p = s.spec, s.p
        lib = st.lib
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, s.tile_w, TILE_H)
        cr = cairo.Context(surf)
        if s.font_options is not None:
            cr.set_font_options(s.font_options)
        cr.set_source_rgb(*_panel_rgb())
        cr.paint()
        # tile pixel = p * y_design - ptop (with scroll = i*TILE_H/p): exactly where
        # the full draw would put it at that scroll offset, minus the viewport top.
        cr.translate(-s.px0, -s.ptop)
        cr.scale(p, p)
        off = i * TILE_H / p
        span = TILE_H / p
        top = spec.top
        saved = (list(lib.hits), lib.clip, dict(lib.scroll), dict(lib.view_h), dict(lib.content_h))

        def sv(c, st_, key, t, b, content_h):
            st_.lib.content_h[key] = content_h
            st_.lib.clip = (t, t + span)
            c.save()
            # exactly the tile's pixel rows (top*p is not whole): no half-covered seam rows
            c.rectangle(L.PANEL[0] + 2, s.ptop / p, L.PANEL[2] - 4, span)
            c.clip()
            return off

        # Culling bottom one cell past the tile so items straddling it are drawn whole.
        cull_bottom = top + span + max(RL.album_cell_h(), RL.playlist_cell_h(), 120.0)
        try:
            with _patched(*_list_patches(spec, sv, cull_bottom)):
                _draw_list(spec, cr, st, cull_bottom)
        finally:
            lib.hits, lib.clip = saved[0], saved[1]
            lib.scroll.clear(); lib.scroll.update(saved[2])
            lib.view_h.clear(); lib.view_h.update(saved[3])
            lib.content_h.clear(); lib.content_h.update(saved[4])
        surf.flush()
        return surf

    # -------------------------------------------------- frames
    def draw(self, cr, st) -> bool:
        """Compose the frame if possible. Returns False -> caller does the normal draw."""
        ok = self.enabled and self._draw(cr, st)
        if not ok:
            self.prefix = self.suffix = None  # the next scroll frame needs a full (path B) draw first
        return ok

    def _draw(self, cr, st) -> bool:
        p = pixel_scale(cr)
        s = self._current(st, p)
        if s is None or s.content_h is None:
            return False
        if s.font_options is None:
            fo = cr.get_target().get_font_options()
            fo.merge(cr.get_font_options())
            s.font_options = fo
        spec = s.spec
        off = self._bookkeep(st, s)  # same side effects the real draw has
        if not s.complete_for(off + st.lib.overscroll.get(spec.key, 0.0)):
            return False
        x1, y1, x2, y2 = cr.clip_extents()
        vx, vy, vw, vh = spec.rect()
        # the app damages the list rect rounded out to logical pixels (1.5 design px on
        # the AM2); the slack outside the list is unchanged chrome kept by GTK.
        tol = SLACK
        inside = x1 >= vx - tol and y1 >= vy - tol and x2 <= vx + vw + tol and y2 <= vy + vh + tol
        if inside and self.prefix is not None:
            # GTK hands us the damaged rect with undefined contents: the slack around
            # the list (< SLACK design px, plain panel background on every list
            # screen, see tests) is painted too, then the tiles.
            cr.save()
            cr.set_source_rgb(*_panel_rgb())
            cr.rectangle(x1, y1, x2 - x1, y2 - y1)
            cr.fill()
            cr.restore()
            self._compose_list(cr, st, s)
            RL._pull_overlay(cr, st)   # pull-to-refresh spinner in the stretched gap
            RL._fade_content_bottom(cr)
            st.lib.hits = self.prefix + self._list_hits(s, st) + self.suffix
            self.composed += 1
            return True
        self._full_with_tiles(cr, st, s)
        self.full += 1
        return True

    def _bookkeep(self, st, s: Strip) -> float:
        """Same side effects as render_library._scroll_view."""
        spec, lib = s.spec, st.lib
        lib.content_h[spec.key] = s.content_h
        lib.view_h[spec.key] = spec.bottom - spec.top
        off = lib.clamp_scroll(spec.key, lib.scroll.get(spec.key, 0.0))
        lib.scroll[spec.key] = off
        lib.clip = (spec.top, spec.bottom)
        return off

    def _compose_list(self, cr, st, s: Strip) -> None:
        # overscroll (rubber band / bounce) is a pure translation of the tiles
        off = self._bookkeep(st, s) + st.lib.overscroll.get(s.spec.key, 0.0)
        spec, p = s.spec, s.p
        o = int(round(off * p))
        pbot = int(round(spec.bottom * p))
        cr.save()
        # the viewport in whole pixels, then the visible tiles at whole pixels
        cx, cy = snap(cr, s.px0 / p, s.ptop / p, p)
        cr.rectangle(cx, cy, s.tile_w / p, (pbot - s.ptop) / p)
        cr.clip()
        for i in s.visible_tiles(off):
            blit(cr, s.tiles[i], s.px0 / p, (s.ptop + i * TILE_H - o) / p, p)
        cr.restore()

    def _list_hits(self, s: Strip, st) -> list:
        off = st.lib.scroll.get(s.spec.key, 0.0) + st.lib.overscroll.get(s.spec.key, 0.0)
        top, bottom = s.spec.top, s.spec.bottom
        dy = top - off
        out = []
        for rid, (x, y, w, h), clipped in s.hits:
            y += dy
            if clipped:  # render_library._hit
                if y + h < top or y > bottom:
                    continue
                y0, y1 = max(y, top), min(y + h, bottom)
                out.append((rid, (x, y0, w, y1 - y0)))
            else:
                out.append((rid, (x, y, w, h)))
        return out

    def _full_with_tiles(self, cr, st, s: Strip) -> None:
        """The normal draw_screen, with the list content replaced by the tiles."""
        from . import render as R
        from . import render_search as RS

        spec = s.spec
        mark: dict[str, int] = {}

        def blit_list(cr_, st_, *rest):
            mark["start"] = len(st_.lib.hits)
            self._compose_list(cr_, st_, s)
            st_.lib.hits.extend(self._list_hits(s, st_))
            mark["end"] = len(st_.lib.hits)
            if spec.rail:
                RL._rail(cr_, st_)

        name = {"albums": "draw_albums", "artists": "draw_artists", "playlists": "draw_playlists",
                "album": "draw_album_page", "playlist": "draw_playlist_page"}.get(spec.kind)
        pairs = ((RL, {name: blit_list}),) if name else ((RS, {"_draw_results": blit_list}),)
        with _patched(*pairs):
            R.draw_screen(cr, st)
        if "start" in mark:
            hits = st.lib.hits
            self.prefix, self.suffix = hits[: mark["start"]], hits[mark["end"]:]
        else:
            self.prefix = self.suffix = None


def _panel_rgb() -> tuple[float, float, float]:
    """The colour under the lists, as _chrome paints it: TILE_BG over FULL_BG
    inside the panel, or the bare page (FULL_BG) for a frameless theme
    ([look] frames = false, e.g. modern). The tiles used the panel grey on
    every theme, so on modern each cached repaint (a pressed row, a scroll,
    a full repaint) showed a grey rectangle on the black page."""
    from capstan_ui import style

    t, f = style.TILE_BG, style.FULL_BG
    if not _frames():
        return tuple(f[k] for k in range(3))  # type: ignore[return-value]
    a = t[3] if len(t) > 3 else 1.0
    return tuple(t[k] * a + f[k] * (1.0 - a) for k in range(3))  # type: ignore[return-value]


def _frames() -> bool:
    try:
        from capstan_ui import look

        return bool(look.frames())
    except Exception:
        return True


def _theme_key() -> tuple:
    from capstan_ui import style

    return (tuple(style.TILE_BG), tuple(style.FULL_BG), tuple(style.FG), tuple(style.GOLD), repr(style.MUTED),
            _frames())
