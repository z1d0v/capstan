"""Library search: pure Python (no GTK, no D-Bus, never plays anything).

Search as you type over artists, albums and tracks, case- and
accent-insensitive ("emiliana" finds Emilíana Torrini, "cancao" finds
Canção). Every query word has to match; short words (one or two letters)
only match at the start of a word. Results come back grouped and ranked:

  0  the name starts with the whole query
  1  every word starts a word in the name
  2  every word is inside the name
  3  every word starts a word in the name or a secondary field
     (an album's artist, a track's artist or album)
  4  every word is inside one of those fields

then A to Z (a leading "The " ignored). Each hit carries the matched
character spans of what is shown so the drawing code can set them in the
accent (gold, no underline).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any


def sort_name(name: str) -> str:
    """capstan_library.browser.sort_name, imported on first use: the browser
    pulls in the index and sqlite3, which the first player frame never needs
    (startup 2026-11-23)."""
    from capstan_library.browser import sort_name as real

    globals()["sort_name"] = real
    return real(name)


SECTIONS = ("artists", "albums", "tracks")
SECTION_LIMIT = 5
MIN_INNER = 3  # words shorter than this only match at a word start
_APOS = {"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u2013": "-", "\u2014": "-"}

Span = tuple[int, int]


@lru_cache(maxsize=8192)
def fold_map(text: str) -> tuple[str, tuple[int, ...]]:
    """(folded text, original index of every folded character)."""
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text or ""):
        ch = _APOS.get(ch, ch)
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        for c in base.casefold():
            out.append(c)
            idx.append(i)
    return "".join(out), tuple(idx)


def fold(text: str) -> str:
    return fold_map(text)[0]


def tokens(query: str) -> list[str]:
    return fold(" ".join((query or "").split())).split()


def _word_start(s: str, i: int) -> bool:
    return i == 0 or not s[i - 1].isalnum()


def _find(folded: str, tok: str) -> tuple[int, bool]:
    """(position, at_word_start) of the best occurrence, or (-1, False)."""
    first = -1
    i = folded.find(tok)
    while i >= 0:
        if _word_start(folded, i):
            return i, True
        if first < 0:
            first = i
        i = folded.find(tok, i + 1)
    if first >= 0 and len(tok) >= MIN_INNER:
        return first, False
    return -1, False


def _spans(text: str, hits: list[tuple[int, int]]) -> list[Span]:
    """Folded (pos, len) hits -> merged original-character spans."""
    _f, idx = fold_map(text)
    raw = sorted((idx[p], idx[p + n - 1] + 1) for p, n in hits if n > 0)
    out: list[Span] = []
    for a, b in raw:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def match(query: str, primary: str, secondary: tuple[str, ...] = ()) -> tuple[int, list[list[Span]]] | None:
    """Rank tier and spans per field ([primary, *secondary]), or None."""
    toks = tokens(query)
    if not toks:
        return None
    fields = (primary or "",) + tuple(s or "" for s in secondary)
    folded = [fold(f) for f in fields]
    hits: list[list[tuple[int, int]]] = [[] for _ in fields]
    in_primary = True
    prim_starts = True
    all_starts = True
    for tok in toks:
        pos, start = _find(folded[0], tok)
        if pos >= 0:
            hits[0].append((pos, len(tok)))
            prim_starts = prim_starts and start
            continue
        in_primary = False
        for k in range(1, len(fields)):
            pos, start = _find(folded[k], tok)
            if pos >= 0:
                hits[k].append((pos, len(tok)))
                all_starts = all_starts and start
                break
        else:
            return None
    q = " ".join(toks)
    p0 = folded[0]
    if p0.startswith(q) or sort_name(primary).startswith(q):
        tier = 0
        if p0.startswith(q):
            hits[0] = [(0, len(q))]  # one span for the whole prefix
    elif in_primary and prim_starts:
        tier = 1
    elif in_primary:
        tier = 2
    elif all_starts and prim_starts:  # every word at a word start, wherever it matched
        tier = 3
    else:
        tier = 4
    return tier, [_spans(f, h) for f, h in zip(fields, hits)]


def run(query: str, artists: list[dict[str, Any]], albums: list[dict[str, Any]],
        tracks: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Full ranked lists per section. Each hit: index into its source list,
    label, sub, spans for both, and the tier."""
    out: dict[str, list[dict[str, Any]]] = {s: [] for s in SECTIONS}
    if not tokens(query):
        return out
    for i, a in enumerate(artists or []):
        name = a.get("name") or ""
        m = match(query, name)
        if m:
            out["artists"].append({"kind": "artist", "index": i, "label": name, "spans": m[1][0],
                                   "sub": "", "sub_spans": [], "tier": m[0], "key": sort_name(name)})
    from capstan_ui.display_trim import display_name, track_titles

    for i, a in enumerate(albums or []):
        title, artist = a.get("title") or "", a.get("artist") or ""
        shown = display_name(title, kind="album")
        m = match(query, shown, (artist, title))
        if m:
            out["albums"].append({"kind": "album", "index": i, "label": shown, "spans": m[1][0],
                                  "sub": artist, "sub_spans": m[1][1], "tier": m[0],
                                  "key": sort_name(shown) + "\x00" + sort_name(artist)})
    shown_titles = track_titles(list(tracks or []))
    for i, t in enumerate(tracks or []):
        title, artist, album = t.get("title") or "", t.get("artist") or "", t.get("album") or ""
        shown = shown_titles[i]
        shown_album = display_name(album, kind="album")
        m = match(query, shown, (artist, shown_album, title, album))
        if m:
            out["tracks"].append({"kind": "track", "index": i, "label": shown, "spans": m[1][0],
                                  "artist": artist, "artist_spans": m[1][1],
                                  "album": shown_album, "album_spans": m[1][2], "tier": m[0],
                                  "key": sort_name(shown) + "\x00" + sort_name(artist)})
    for s in SECTIONS:
        out[s].sort(key=lambda h: (h["tier"], h["key"]))
    return out


def visible(results: dict[str, list[dict[str, Any]]], expanded: str = "",
            limit: int = SECTION_LIMIT) -> list[tuple[str, list[dict[str, Any]], int]]:
    """(section, hits shown, total) in order. With `expanded` only that
    section, in full; otherwise up to `limit` per section, empty ones left out."""
    if expanded in SECTIONS:
        return [(expanded, list(results.get(expanded) or []), len(results.get(expanded) or []))]
    rows = []
    for s in SECTIONS:
        hits = list(results.get(s) or [])
        if hits:
            rows.append((s, hits[:limit], len(hits)))
    return rows


def total(results: dict[str, list[dict[str, Any]]]) -> int:
    return sum(len(v) for v in results.values())


@dataclass
class SearchState:
    query: str = ""
    focused: bool = False
    expanded: str = ""          # a section shown in full after "show all"
    recent: list[str] = field(default_factory=list)
    tracks: list[dict[str, Any]] = field(default_factory=list)  # GetLibraryTracks
    tracks_loaded: bool = False
    focus_at: float = 0.0       # when the keyboard last came up (presstime.now)
    touched: bool = False       # typed, cleared or picked since then: no idle auto-hide
    caret_at: float = 0.0       # caret blink cycle start (caret.reset: focus, each keypress)
    caret_rect: tuple = ()      # design-px (x, y, w, h) of the caret, set by the last field paint
    _cache_key: tuple = ()
    _cache: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def results(self, artists: list[dict[str, Any]], albums: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        key = (self.query, id(artists), len(artists), id(albums), len(albums), id(self.tracks), len(self.tracks))
        if key != self._cache_key:
            self._cache = run(self.query, artists, albums, self.tracks)
            self._cache_key = key
        return self._cache

    def set_query(self, q: str) -> None:
        q = q[:80]
        if q != self.query:
            self.query = q
            self.expanded = ""


def highlight(query: str, text: str) -> list[Span]:
    """Spans of `text` to set in the accent: every query word where it
    occurs (word start preferred), merged. Used on the text as drawn, so a
    label shortened by words keeps correct spans."""
    toks = tokens(query)
    if not toks or not text:
        return []
    folded = fold(text)
    hits = []
    for tok in toks:
        pos, _start = _find(folded, tok)
        if pos >= 0:
            hits.append((pos, len(tok)))
    q = " ".join(toks)
    if len(toks) > 1 and folded.startswith(q):
        hits.append((0, len(q)))
    return _spans(text, hits)
