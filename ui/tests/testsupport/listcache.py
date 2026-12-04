"""List-cache fixtures: a populated UI state and device-scale surfaces."""
from __future__ import annotations

import cairo
from capstan_player_ui import layout as L
from capstan_player_ui import render
from capstan_player_ui.model import UIState
from capstan_player_ui.pages import SCREEN_ALBUM, SCREEN_LIBRARY, SCREEN_PLAYLIST, SCREEN_SEARCH
from capstan_ui.style import set_source

P_DEVICE = 2 * 480 / 720  # AM2: GTK buffer scale 2, window 480 logical px for 720 design px


def _albums(n=40):
    return [{"title": f"Album {i:02d} Blue", "artist": f"Artist {i % 7}", "art": "", "letter": "A",
             "year": str(1960 + i)} for i in range(n)]


def _tracks(n, prefix="t"):
    return [{"title": f"Song {k} blue", "artist": "Mirel", "album": "Kind", "file": f"{prefix}{k}.flac",
             "track_no": k + 1, "duration_s": 200 + k, "playable": True} for k in range(n)]


def state(kind: str) -> UIState:
    st = UIState()
    st.lib.loaded = st.lib.available = True
    st.lib.albums = _albums()
    st.lib.artists = [{"name": f"Artist {i}", "letter": "A", "albums": st.lib.albums[i:i + 3]} for i in range(30)]
    st.lib.playlists = [{"name": f"List {i}", "count": i, "arts": []} for i in range(14)]
    if kind in ("albums", "artists", "playlists"):
        st.nav.screen, st.lib.tab = SCREEN_LIBRARY, kind
    elif kind == "album":
        st.nav.screen = SCREEN_ALBUM
        st.lib.album = {"title": "Kiln of Blue", "artist": "Mirel Davanzo", "art": "", "tracks_list": _tracks(60),
                        "notes": {"facts": "1959"}, "year": "1959"}
        st.file = "t3.flac"
    elif kind == "playlist":
        st.nav.screen = SCREEN_PLAYLIST
        st.lib.playlist = {"name": "Late Night", "count": 50, "arts": [], "tracks": _tracks(50, "p")}
        st.file = "p2.flac"
    elif kind == "search":
        st.nav.screen = SCREEN_SEARCH
        st.search.tracks = _tracks(40, "s")
        st.search.tracks_loaded = True
        st.search.query, st.search.expanded = "blue", "tracks"
    return st


def surface_ctx(p):
    w, h = int(round(L.W * p)), int(round(L.H * p))
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    cr = cairo.Context(s)
    cr.scale(p, p)
    set_source(cr, render.FULL_BG)
    cr.paint()
    return s, cr


def full(st, p):
    s, cr = surface_ctx(p)
    render.draw_screen(cr, st)
    return s, list(st.lib.hits)
