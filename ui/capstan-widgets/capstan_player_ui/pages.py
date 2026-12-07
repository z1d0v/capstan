"""Page order, view routing, and navigation state. Pure Python (no GTK).

Swipe left/right moves between the player pages (cover / bio / album / live spectrum) and wraps around;
the bio and album pages are left out when the track has no such notes (sync_notes). Swipe up opens the queue
("up next"); swipe down on the cover (or Escape) closes back to home.
"""
from __future__ import annotations

from dataclasses import dataclass

PAGES = ("cover", "bio", "album", "spectrum")
PAGE_LABELS = {
    "cover": "cover",
    "bio": "bio",
    "album": "album",
    "spectrum": "spectrum",
}


# Since 0.8.0: when there is no bio or album info, those sub-pages are hidden
# from page rotation. Nav.hidden holds the pages the playing track has no
# notes for (sync_notes sets it from UIState.bio / .album).
NOTE_PAGES = ("bio", "album")


def has_notes(data) -> bool:  # noqa: ANN001
    """True when a notes dict (UIState.bio / .album) has text to read: at least
    one non-blank paragraph. A heading or a facts line alone is not a page."""
    if not isinstance(data, dict):
        return False
    return any(str(p or "").strip() for p in (data.get("paragraphs") or []))


def sync_notes(st) -> None:  # noqa: ANN001
    """Leave the bio / album page out of the rotation when the track has no
    such info. When the page on screen just went away (a new track without
    notes), land on the cover."""
    nav = st.nav
    nav.hidden = {p for p in NOTE_PAGES if not has_notes(getattr(st, p, None))}
    if nav.page not in active_pages(nav):
        nav.page = "cover"


def active_pages(nav=None) -> tuple:  # noqa: ANN001
    """PAGES minus the spectrum page when the levels feed is unavailable, and
    minus the pages in nav.hidden (bio / album without notes)."""
    from . import spectrum

    spec = spectrum.page_enabled()
    hidden = getattr(nav, "hidden", None) or ()
    return tuple(p for p in PAGES if not (p == "spectrum" and not spec) and p not in hidden)


# Views capstan-player's OpenView can raise; all four live in this UI.
UI_VIEWS = ("player", "library", "streaming", "eq", "search", "sound")
KNOWN_VIEWS = ("player", "library", "streaming", "eq", "search", "sound")

# Screens inside the UI.
SCREEN_PLAYER = "player"
SCREEN_QUEUE = "queue"
SCREEN_LIBRARY = "library"
SCREEN_ARTIST = "artist"
SCREEN_ALBUM = "album-page"
SCREEN_PLAYLIST = "playlist"
SCREEN_EQ = "eq"
SCREEN_SEARCH = "search"
SCREEN_SOUND = "sound"
SCREEN_PHASE = "phase"
SCREEN_REPLAYGAIN = "replaygain"
SCREEN_NORMALIZER = "normalizer"
SCREEN_VINYL = "vinyl"
SCREEN_EQ_PRESETS = "eq-presets"   # list skin: the preset radio list opened from the EQ page's preset row
LIBRARY_SCREENS = (SCREEN_LIBRARY, SCREEN_SEARCH, SCREEN_ARTIST, SCREEN_ALBUM, SCREEN_PLAYLIST)
SOUND_SCREENS = (SCREEN_SOUND, SCREEN_EQ, SCREEN_PHASE, SCREEN_REPLAYGAIN, SCREEN_NORMALIZER, SCREEN_VINYL,
                 SCREEN_EQ_PRESETS)
SCREENS = (SCREEN_PLAYER, SCREEN_QUEUE) + LIBRARY_SCREENS + SOUND_SCREENS
SCREEN_TITLES = {
    SCREEN_LIBRARY: "library",
    SCREEN_SEARCH: "search",
    SCREEN_ARTIST: "artist",
    SCREEN_ALBUM: "album",
    SCREEN_PLAYLIST: "playlist",
    SCREEN_EQ: "equalizer",
    SCREEN_SOUND: "sound adjustment",
    SCREEN_PHASE: "dc phase linearizer",
    SCREEN_REPLAYGAIN: "volume leveling",
    SCREEN_NORMALIZER: "dynamic normalizer",
    SCREEN_VINYL: "vinyl type",
    SCREEN_EQ_PRESETS: "preset",
}

# Overlays on the player screen ('+' menu flow).
OVERLAY_NONE = ""
OVERLAY_PLUS = "plus"
OVERLAY_PLAYLISTS = "playlists"
OVERLAY_NEW_PLAYLIST = "new-playlist"
OVERLAYS = (OVERLAY_NONE, OVERLAY_PLUS, OVERLAY_PLAYLISTS, OVERLAY_NEW_PLAYLIST)

PLUS_ITEMS = (
    ("play-next", "play next"),
    ("add-queue", "add to queue"),
    ("add-playlist", "add to playlist"),
    ("new-playlist", "new playlist"),
)


def route_view(view: str) -> str | None:
    """Map an OpenView/ViewRequested name to a UI screen, or None if not ours."""
    name = (view or "").strip().lower()
    return {
        "player": SCREEN_PLAYER,
        "library": SCREEN_LIBRARY,
        "streaming": SCREEN_LIBRARY,
        "eq": SCREEN_EQ,
        "search": SCREEN_SEARCH,
        "sound": SCREEN_SOUND,
    }.get(name)



def player_landing_screen(has_track: bool) -> str:
    """Where OpenView, the dock, and back land when opening the player.

    When MPD has no current track (stopped with nothing loaded, or an
    empty queue), every way of opening the player shows the library
    instead. A paused track that is still current opens the player.
    """
    return SCREEN_PLAYER if has_track else SCREEN_LIBRARY


def page_index(page: str, nav=None) -> int:  # noqa: ANN001
    """Index in the active pages; an unknown or hidden page (e.g. the removed lyrics page) counts as the cover."""
    pages = active_pages(nav)
    return pages.index(page) if page in pages else 0


@dataclass
class Nav:
    """Where the user is: screen, page, overlay. Mutated by gestures."""

    screen: str = SCREEN_PLAYER
    page: str = "cover"
    overlay: str = OVERLAY_NONE
    visible: bool = True
    stack: list = None  # screens to return to (library -> artist -> album ...)
    hidden: set = None  # player pages left out of the rotation (bio / album without notes)

    def __post_init__(self) -> None:
        if self.stack is None:
            self.stack = []
        if self.hidden is None:
            self.hidden = set()

    def push(self, screen: str) -> None:
        """Open a screen on top of the current one (back returns here)."""
        if screen != self.screen:
            self.stack.append(self.screen)
        self.overlay = OVERLAY_NONE
        self.screen = screen

    def next_page(self) -> str:
        pages = active_pages(self)
        self.page = pages[(page_index(self.page, self) + 1) % len(pages)]  # wraps around
        return self.page

    def prev_page(self) -> str:
        pages = active_pages(self)
        self.page = pages[(page_index(self.page, self) - 1) % len(pages)]  # wraps around
        return self.page

    def go_page(self, page: str) -> str:
        if page in active_pages(self):
            self.page = page
        return self.page

    def open_view(self, view: str, *, has_track: bool = True) -> bool:
        """Raise for a ViewRequested. Returns True if this UI handles it."""
        name = (view or "").strip().lower()
        if name == "player":
            screen = player_landing_screen(has_track)
        else:
            screen = route_view(view)
        if screen is None:
            return False
        self.visible = True
        self.screen = screen
        self.overlay = OVERLAY_NONE
        # search opened from outside (OpenView search): back lands on the library tabs
        self.stack = [SCREEN_LIBRARY] if screen == SCREEN_SEARCH else []
        return True

    def open_queue(self) -> None:
        self.overlay = OVERLAY_NONE
        self.screen = SCREEN_QUEUE

    def close_queue(self, *, has_track: bool = True) -> None:
        self.screen = player_landing_screen(has_track)

    def back(self, *, has_track: bool = True) -> str:
        """Back gesture / Escape: overlay -> queue -> cover -> home. Returns what happened."""
        if self.overlay == OVERLAY_NEW_PLAYLIST or self.overlay == OVERLAY_PLAYLISTS:
            self.overlay = OVERLAY_PLUS
            return "overlay"
        if self.overlay:
            self.overlay = OVERLAY_NONE
            return "overlay"
        if self.screen == SCREEN_QUEUE:
            self.screen = player_landing_screen(has_track)
            return "queue"
        if self.stack:
            self.screen = self.stack.pop()
            if self.screen == SCREEN_PLAYER:
                self.screen = player_landing_screen(has_track)
            return "screen"
        self.visible = False
        self.page = "cover"
        return "home"
