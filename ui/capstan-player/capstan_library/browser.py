"""Library browser queries on top of the capstan_library SQLite index.

Mirrors the widgets player rules: album-grid sort (title default, or
artist), A–Z jump to the first entry with that letter, and the artist
page Top 5 (play counts, then curated 'start with' picks spread across
albums). Navigation and hit-testing live in the widgets browser; this
module is the index-backed catalog side. US English. No ellipsis.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Iterable

from .index import LibraryIndex

SORT_ARTIST = "artist"
SORT_TITLE = "title"
DEFAULT_SORT = SORT_TITLE
# Album grid order in the library view (artist | title control). Default is
# title, then artist. A saved choice in library-ui.json still wins.
ALBUM_GRID_SORT = SORT_TITLE
TOP_N = 5


def fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).casefold().strip()


_LEADING_THE = re.compile(r"^the\s+(?=\S)", re.IGNORECASE)


def sort_name(text: str) -> str:
    """Sort key for names and titles: accent- and case-folded, a leading
    "The " ignored ("The Beatles" files under B, "The Girl In The Other
    Room" under G). A name that is only "The" keeps it."""
    folded = fold(text)
    return _LEADING_THE.sub("", folded, count=1) if folded else folded


def sort_letter(text: str) -> str:
    """A-Z rail letter: the first character of the sort key (leading "The "
    ignored, accents folded); digits and symbols give "#" (after Z)."""
    key = sort_name(text).upper()
    return key[0] if key and "A" <= key[0] <= "Z" else "#"


def _year_key(year) -> int:
    m = re.match(r"\s*(\d{4})", str(year or ""))
    return int(m.group(1)) if m else 9999


def album_sort_key(album: dict, sort: str = DEFAULT_SORT) -> tuple:
    """artist: artist, then year, then title. title: title, then artist, then year.
    Entries without a letter ("#": digits, symbols) go after Z, like the artists list."""
    from capstan_ui.display_trim import display_name

    artist = sort_name(album.get("artist") or "")
    title = sort_name(display_name(album.get("title") or "", kind="album"))
    year = _year_key(album.get("year"))
    if sort == SORT_TITLE:
        return (sort_letter(title) == "#", title, artist, year)
    return (sort_letter(artist) == "#", artist, year, title)


def sort_albums(albums: Iterable[dict], sort: str = DEFAULT_SORT) -> list[dict]:
    """Album grid order plus each entry's rail letter for that order."""
    sort = sort if sort in (SORT_ARTIST, SORT_TITLE) else DEFAULT_SORT
    out = []
    for a in sorted(albums, key=lambda a: album_sort_key(a, sort)):
        rec = dict(a)
        from capstan_ui.display_trim import display_name

        letter_src = (
            display_name(rec.get("title") or "", kind="album") if sort == SORT_TITLE else rec.get("artist")
        )
        rec["letter"] = sort_letter(letter_src)
        out.append(rec)
    return out


def letter_of(text: str) -> str:
    for ch in fold(text).upper():
        if "A" <= ch <= "Z":
            return ch
    return "#"


def first_index_for_letter(keys: Iterable[str], letter: str) -> int | None:
    keys = list(keys)
    letter = (letter or "").upper()[:1]
    if not letter or not keys:
        return None
    for i, k in enumerate(keys):
        if k == letter:
            return i
    for i, k in enumerate(keys):
        if k != "#" and k > letter:
            return i
    return len(keys) - 1


def fmt_duration(seconds: float | int | None) -> str:
    s = int(round(float(seconds or 0)))
    if s <= 0:
        return ""
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


_START = re.compile(r"\bstart with\b(.*?)(?:\.(?:\s|$)|$)", re.IGNORECASE | re.DOTALL)


def curated_titles(album_title: str, track_titles: list[str], paragraphs) -> list[str]:
    text = " ".join(paragraphs) if isinstance(paragraphs, list) else (paragraphs or "")
    m = _START.search(text)
    phrase = m.group(1) if m else ""
    if not phrase:
        return []
    low = fold(phrase)
    hits: list[tuple[int, str]] = []
    for t in track_titles:
        pos = low.find(fold(t))
        if t and pos >= 0:
            hits.append((pos, t))
    m2 = re.search(r"\bthe title (?:song|track)\b", phrase, re.IGNORECASE)
    if m2:
        for t in track_titles:
            if fold(t) == fold(album_title):
                hits.append((m2.start(), t))
                break
    seen, out = set(), []
    for _pos, t in sorted(hits):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def top_tracks(
    albums: list[dict[str, Any]],
    tracks_of: Callable[[dict[str, Any]], list[dict[str, Any]]],
    plays_of: Callable[[dict[str, Any]], dict[str, Any]],
    notes_of: Callable[[dict[str, Any]], list[str] | str],
    n: int = TOP_N,
) -> list[dict[str, Any]]:
    """Played first (count desc, recency desc), then curated picks, then openers."""
    per_album, curated, pool = [], [], []
    for al in albums:
        trs = tracks_of(al)
        per_album.append(trs)
        pool.extend((al, t) for t in trs)
        names = curated_titles(al.get("title") or al.get("name") or "", [t.get("title") or "" for t in trs], notes_of(al))
        curated.append([t for name in names for t in trs if t.get("title") == name])

    def rec(al, t, why, p=None):
        p = p or plays_of(t)
        return {
            "title": t.get("title") or "",
            "album": al.get("title") or al.get("name") or "",
            "track": t,
            "duration": fmt_duration(t.get("duration_s")),
            "plays": int(p.get("play_count") or 0),
            "last_played": int(p.get("last_played") or 0),
            "why": why,
        }

    out = []
    played = [rec(al, t, "plays") for al, t in pool if int(plays_of(t).get("play_count") or 0) > 0]
    played.sort(key=lambda r: (-r["plays"], -r["last_played"], fold(r["title"])))
    out.extend(played[:n])
    used = {id(r["track"]) for r in out}

    def spread(lists, why):
        depth = max((len(x) for x in lists), default=0)
        for i in range(depth):
            for ai, lst in enumerate(lists):
                if len(out) >= n:
                    return
                if i < len(lst) and id(lst[i]) not in used:
                    used.add(id(lst[i]))
                    out.append(rec(albums[ai], lst[i], why))

    if len(out) < n:
        spread(curated, "curated")
    if len(out) < n:
        spread(per_album, "album")
    return out[:n]


class IndexBrowser:
    """Thin browse facade over a LibraryIndex."""

    def __init__(self, index: LibraryIndex, notes: Callable[[str, str], dict] | None = None) -> None:
        self.index = index
        self.notes = notes
        self.sort = DEFAULT_SORT

    def set_sort(self, sort: str) -> None:
        if sort not in (SORT_ARTIST, SORT_TITLE):
            raise ValueError(f"unknown sort {sort!r}")
        self.sort = sort

    def artists(self) -> list[dict[str, Any]]:
        return self.index.list_artists()

    def albums(self, artist: str | None = None) -> list[dict[str, Any]]:
        return sort_albums(self.index.list_albums(sort=self.sort, artist=artist), self.sort)

    def tracks(self, artist: str | None = None, album: str | None = None) -> list[dict[str, Any]]:
        return self.index.list_tracks(artist=artist, album=album)

    def jump(self, letter: str, kind: str = "albums") -> int | None:
        if kind == "artists":
            keys = [sort_letter(a["name"]) for a in self.artists()]
        else:
            rows = self.albums()
            keys = [r.get("letter") or sort_letter(r["title"] if self.sort == SORT_TITLE else r["artist"]) for r in rows]
        return first_index_for_letter(keys, letter)

    def top5(self, artist: str, plays: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        albums = self.index.list_albums(sort=SORT_ARTIST, artist=artist)
        plays = self.index.plays_map() if plays is None else plays

        def plays_of(t):
            return plays.get(t.get("path") or "", {"play_count": 0, "last_played": 0})

        def notes_of(al):
            if not self.notes:
                return []
            rec = self.notes(al.get("artist") or "", al.get("name") or al.get("title") or "")
            return (rec or {}).get("paragraphs") or (rec or {}).get("notes") or []

        return top_tracks(
            albums,
            lambda al: self.index.list_tracks(artist=al.get("artist"), album=al.get("name")),
            plays_of,
            notes_of,
        )
