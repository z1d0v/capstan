"""Empty-state copy, in one place: short, lowercase, calm (painted in sentence
case in list-style themes, see case.py).

Say "track", never "song". No ellipsis. A path or an acronym keeps its case.
"""
from __future__ import annotations

# library
LIBRARY_UNAVAILABLE = ("library not ready yet", "it shows up once the player service is running")
LIBRARY_EMPTY = ("no tracks indexed yet", "add music to Music/Library and it shows up here")
NO_PLAYLISTS = ("no playlists yet", "add tracks with + in the player")

# search
SEARCH_HINT = "artists, albums, tracks"
SEARCH_NO_RECENT = ("search your library", "artists, albums and tracks")
SEARCH_RECENT = "recent"
SEARCH_CLEAR = "clear"
SEARCH_SHOW_ALL = "show all"
SEARCH_SUB = "check the spelling or try fewer words"


def no_matches(query: str) -> str:
    return f"no matches for \u201c{' '.join((query or '').split())}\u201d"


# queue / up next
QUEUE_EMPTY = ("the queue is empty", "tracks you play from the library line up here")

# player
NOTHING_PLAYING = ("nothing playing", "pick a track in the library")

# pages
NO_BIO = "no bio yet"
NO_NOTES = "no notes yet"
NO_TRACK_LIST = "no track list"
PLAYLIST_EMPTY = ("this playlist is empty", "add tracks with + in the player")

ALL_COPY = (
    LIBRARY_UNAVAILABLE + LIBRARY_EMPTY + NO_PLAYLISTS + SEARCH_NO_RECENT + QUEUE_EMPTY + NOTHING_PLAYING
    + PLAYLIST_EMPTY + (SEARCH_HINT, SEARCH_RECENT, SEARCH_CLEAR, SEARCH_SHOW_ALL, SEARCH_SUB,
                        NO_BIO, NO_NOTES, NO_TRACK_LIST, no_matches("x"))
)
