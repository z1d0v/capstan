"""Library view state and pure helpers (no GTK).

Tabs albums / artists / playlists (swipe left/right). Album grid with an
A–Z rail and a sort control (artist | title). Default is title, then
artist; artist sort is artist, then year, then title. A leading "The "
is ignored for artists and titles; the rail follows the active sort;
the choice is kept in ~/.local/state/capstan/. Artists list, artist
page, album page and playlist page. All data comes from capstan-player
over org.capstan.Player (library DB + MPD stored playlists); nothing
here invents entries.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from typing import Any, Callable

TABS = ("albums", "artists", "playlists")
SORTS = ("artist", "title")
LETTERS = tuple(string.ascii_uppercase)
MORE = "more"
TOP_TITLE = "top 5"

_SENT = re.compile(r"(?<=[.!?])[\"”’)]?\s+")


def sentences(text: str) -> list[str]:
    """Split a paragraph into sentences (keeps the end punctuation)."""
    parts = [p.strip() for p in _SENT.split((text or "").strip())]
    return [p for p in parts if p]


def fit_bio(paragraphs: list[str], height_of: Callable[[list[str]], float], max_h: float) -> tuple[list[str], bool]:
    """Fit the bio into max_h. Returns (paragraphs, truncated).

    The bio grows to fill free space and shrinks to a short opening, but it
    always ends on a full sentence; when cut, the caller appends "more".
    `height_of(paras)` measures paragraphs with " more" appended to the last.
    At least the first sentence is shown.
    """
    paras = [p for p in (paragraphs or []) if p.strip()]
    if not paras:
        return [], False
    if height_of(paras) <= max_h:
        return paras, False
    out: list[list[str]] = []
    best: list[str] = []
    for pi, p in enumerate(paras):
        sents = sentences(p)
        for si in range(len(sents)):
            cand = [" ".join(s) for s in out] + [" ".join(sents[: si + 1])]
            if height_of(cand) <= max_h:
                best = cand
            else:
                return (best or [sentences(paras[0])[0]]), True
        out.append(sents)
    return best, True


def sub_line(artist: str, album: str, width_of: Callable[[str], float], max_w: float, sep: str = " · ") -> str:
    """Playlist row second line: "Artist · Album". The album is shortened by
    whole words; the artist always stays (shortened by words only if alone it
    does not fit). Never an ellipsis."""
    artist, album = (artist or "").strip(), (album or "").strip()
    if not album:
        return _words(artist, width_of, max_w)
    if not artist:
        return _words(album, width_of, max_w)
    full = f"{artist}{sep}{album}"
    if width_of(full) <= max_w + 0.5:
        return full
    words = album.split()
    while len(words) > 1:
        words = words[:-1]
        cand = f"{artist}{sep}{' '.join(words)}"
        if width_of(cand) <= max_w + 0.5:
            return cand
    return _words(artist, width_of, max_w)


def _words(text: str, width_of: Callable[[str], float], max_w: float) -> str:
    words = text.split()
    while len(words) > 1 and width_of(" ".join(words)) > max_w + 0.5:
        words = words[:-1]
    return " ".join(words)


def count_label(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def first_index(entries: list[dict[str, Any]], letter: str) -> int | None:
    """First entry whose letter is `letter`, else the next letter after it."""
    keys = [str(e.get("letter") or "#") for e in entries]
    if not keys:
        return None
    for i, k in enumerate(keys):
        if k == letter:
            return i
    for i, k in enumerate(keys):
        if k != "#" and k > letter:
            return i
    return len(keys) - 1


@dataclass
class LibraryState:
    tab: str = "albums"
    sort: str = "title"
    albums: list[dict[str, Any]] = field(default_factory=list)
    artists: list[dict[str, Any]] = field(default_factory=list)
    playlists: list[dict[str, Any]] = field(default_factory=list)
    loaded: bool = False
    stats: dict[str, Any] | None = None   # stats.json (counts, hours) for the header line
    available: bool = True   # False when the player service did not answer
    artist: dict[str, Any] = field(default_factory=dict)     # GetArtist + bio
    album: dict[str, Any] = field(default_factory=dict)      # GetAlbum + notes
    playlist: dict[str, Any] = field(default_factory=dict)   # GetPlaylist
    bio_expanded: bool = False
    scroll: dict[str, float] = field(default_factory=dict)   # per tab / page
    # Rubber-band offset past an edge, per list key (negative: pulled down past
    # the top). Drawn as a translation of the list; scroll itself stays clamped.
    overscroll: dict[str, float] = field(default_factory=dict)
    scan: tuple[int, int, bool] = (0, 0, False)   # library rescan: done, total, running
    refresh_armed: bool = False    # pull-to-refresh: the pull is past the threshold
    # Pull-to-refresh sequence (capstan_player_ui.ptr): "" idle, "hold" (list held open,
    # spinner, scan runs), "result" (check / cross + text), "close" (spring shut).
    ptr_phase: str = ""
    ptr_tab: str = ""
    ptr_t0: float = 0.0        # start of the current phase (frame-clock seconds)
    ptr_start: float = 0.0     # start of the whole sequence
    ptr_now: float = 0.0       # last frame time the sequence was stepped to
    ptr_base: int = 0          # album count when the pull started
    ptr_scan_end: float = 0.0  # when the scan was seen finishing (0: not yet)
    ptr_ok: bool = True
    ptr_text: str = ""
    ptr_spin0: float = 0.0     # spinner angle (rad) when the result began
    refresh_pending: bool = False  # a LibraryChanged reload is running / queued
    content_h: dict[str, float] = field(default_factory=dict)
    view_h: dict[str, float] = field(default_factory=dict)
    rail_letter: str = ""          # letter under the finger while dragging the rail
    hits: list[tuple[str, tuple[float, float, float, float]]] = field(default_factory=list)
    clip: tuple[float, float] = (0.0, 1280.0)  # visible y range while drawing a list
    # Row under the finger (hit id, e.g. "track:3"): shows the pressed wash from touch-down.
    pressed: str = ""
    pressed_rect: tuple | None = None  # for regions that are not in lib.hits (player, dock)
    pressed_screen: str = ""       # screen it belongs to (a page change drops it)
    press_file: str = ""           # after a track tap commits: the file whose now-playing mark takes over
    press_until: float = 0.0       # monotonic deadline for that hand-off

    def next_tab(self) -> str:
        i = TABS.index(self.tab)
        self.tab = TABS[min(len(TABS) - 1, i + 1)]
        return self.tab

    def prev_tab(self) -> str:
        i = TABS.index(self.tab)
        self.tab = TABS[max(0, i - 1)]
        return self.tab

    def apply_sort(self, sort: str | None = None) -> str:
        """Re-order the album grid (and its rail letters) for `sort`."""
        from capstan_library.browser import DEFAULT_SORT, sort_albums

        if sort in SORTS:
            self.sort = sort
        elif self.sort not in SORTS:
            self.sort = DEFAULT_SORT
        self.albums = sort_albums(self.albums, self.sort)
        return self.sort

    def letters_present(self) -> set[str]:
        src = self.albums if self.tab == "albums" else self.artists
        return {str(e.get("letter") or "#") for e in src}

    def clamp_scroll(self, key: str, v: float) -> float:
        hi = max(0.0, self.content_h.get(key, 0.0) - self.view_h.get(key, 0.0))
        return max(0.0, min(hi, v))
