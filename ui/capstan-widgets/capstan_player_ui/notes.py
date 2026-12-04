"""Artist bios and album notes: re-exported from capstan_library.notes.

The data and loader live with capstan-player (it also needs them for the
artist Top 5); the UI imports them from here as before.
"""
from capstan_library.notes import (  # noqa: F401
    INDEX,
    NO_BIO,
    NO_NOTES,
    album_keys,
    artist_keys,
    data_dir,
    load_album,
    load_bio,
    normalise,
)
