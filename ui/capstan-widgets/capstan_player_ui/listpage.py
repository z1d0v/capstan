"""Phone-style 'Speakers' list pages: a back arrow, a big bold title, a grey
description and rounded grouped cards of full-width rows.

Gated on the theme flag [layout] settings_style = "list" (modern). Every
colour is a theme role (style.FG / MUTED / FULL_BG, look.group_fill), so
dark and bright modes both work. Geometry only: render_listpage paints the
header, the cards and the Sound list; soundpage lays the Sound list out.
Used by the Sound page, the EQ page and its preset radio list.
"""
from __future__ import annotations

from typing import Any

from capstan_player_ui import layout as L

LARGE_TITLE_K = 1.7          # same factor as the settings large title
BLOCK_GAP = 44.0             # Sound page gap between two sections
CARD_PAD = 24.0              # text inset inside a card
SWITCH_W, SWITCH_H = 48.0, 28.0
CHEV_W = 16.0
HELP_S = 22.0
SOUND_TITLE = "Sound"
SOUND_DESC = "Tune the sound and output for your listening"
EQ_TITLE = "Equalizer"
SECTION_TITLES = {"sound": "Sound", "output": "Output"}


def enabled() -> bool:
    from capstan_ui import theme

    return theme.list_settings()


def sentence(text: str) -> str:
    """List-skin copy: sentence case with feature names, acronyms and units in
    canonical form ("Parametric EQ", "DSEE Ultimate"). See case.py."""
    from .case import sentence as _sentence

    return _sentence(text)


def _wrap(text: str, size: int, width: float, max_lines: int = 2) -> list[str]:
    from capstan_ui.text import text_width

    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if cur and text_width(trial, size) > width:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:  # never cut a word: keep all text, merge the tail
        lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return lines


def row_h() -> float:
    """List-row height of every list-skin player page (Sound, Equalizer preset
    row, Preset radio list, Phase): the Settings token, `listskin.row_h()`
    ([layout] settings_row_h, default 100). One source; pages that do not fit
    above the mini-player scroll (listview.Body), rows never shrink."""
    from capstan_ui import listskin

    return float(listskin.row_h())


def title_size() -> int:
    from capstan_ui.typography import T

    return int(round(T.title * LARGE_TITLE_K))


def header_geometry(title: str, desc: str, *, back: bool = True) -> dict[str, Any]:
    """Back arrow row, big title, grey description lines and where content starts.

    The same geometry as every Settings page (capstan_ui.listskin is the one
    source, settings-match 2026-11-23)."""
    from capstan_ui import listskin

    from .case import brand, sentence as _sentence

    title, desc = _sentence(title), brand(desc)   # "DC Phase Linearizer"; the description keeps its case
    geo = listskin.header_geometry(title, desc, left=float(L.LEFT), width=float(L.INNER_W),
                                   title_y0=float(L.TITLE_Y), back=back)
    geo.pop("left", None)
    return geo


def card_radius() -> float:
    from capstan_ui import theme

    return float(theme.current().metric("radius"))
