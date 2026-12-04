"""Sentence case for the player app's own UI text, in every theme.

Since 0.8.0, all themes default to sentence case (matching modern-theme).
Every label, title, empty state, button and toast of the player app, and the
home widget copy, is drawn in sentence case whatever the theme, the way
capstan-settings already does. Case no longer depends on [layout]
settings_style; that flag only picks the list-page layout
(listpage.enabled()).

Only the app's own copy goes through `ui()`. Track metadata (artist, album,
track and playlist names), user input (search queries, a new playlist name),
the format line and counts are drawn as they are: a quoted part (a search
query) and the name after "added to " are never touched.

Inside the copy, two small explicit tables keep names in their canonical form
(word boundary, any case in, canonical out):
- PHRASES: sound feature names, drawn with brand capitals the way Sony writes
  them ("DSEE Ultimate", "DC Phase Linearizer"), 2026-11-29.
- TOKENS: acronyms, units and proper names ("EQ", "kHz", "TIDAL", "Wi-Fi").
"""
from __future__ import annotations

from capstan_ui.case import (  # noqa: F401 (re-exported: the tables live in capstan-ui since 0.8.0)
    LEADING,
    PHRASES,
    TOKENS,
    brand,
    sentence,
)


def on() -> bool:
    """Sentence case is on in every theme (0.8.0). Kept for callers."""
    return True


def ui(text: str) -> str:
    """The app's own copy in sentence case, in every theme."""
    return sentence(text) if text else text


def ui_names(text: str) -> str:
    """Home widget copy (tile titles, keys, pad labels, status line): sentence
    case in every theme ("Sound adjustments", "Remaster DSD", "Audio status"),
    the same as ui(). Kept as its own name for the widgets."""
    return sentence(text) if text else text


def ui_body(text: str) -> str:
    """Help bodies are already written in sentence case; only the brand
    capitals of feature names are added."""
    return brand(text) if text else text
