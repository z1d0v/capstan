"""Vinyl type picker layout. Pure Python (no GTK)."""
from __future__ import annotations

from typing import Any, Mapping

from capstan_widgets.sound import VINYL_TYPES, vinyl_type

TITLE = "vinyl type"
VINYL_TITLE = "Vinyl type"
VINYL_DESC = "Choose the vinyl character"
CHECK_SIZE = 28


def vinyl_layout(state: Mapping[str, Any] | None = None, *, scroll: float = 0.0,
                 bottom: float | None = None) -> dict[str, Any]:
    """A scrollable list of firmware vinyl types, labelled 'type N'."""
    from capstan_player_ui import layout as L
    from capstan_ui.controls import list_row_h, uses_pads
    from capstan_ui.typography import PAGE_CONTENT_DY, T
    from capstan_ui.text import text_size

    from . import listpage
    listed = listpage.enabled()
    geo = listpage.header_geometry(VINYL_TITLE, VINYL_DESC) if listed else None
    top = geo["content_top"] if listed else L.TITLE_Y + PAGE_CONTENT_DY
    content_bottom = float(bottom) if bottom is not None else L.MINI[1] - L.MINI_GAP
    view_h = max(0.0, content_bottom - top)
    row_h = float(list_row_h()) if uses_pads() else 72.0
    # In toggle themes keep the usual 72 px list row; pad themes use list_row_h.
    if not uses_pads():
        row_h = max(64.0, float(text_size("Ag", T.body)[1] + 28))
        row_h = min(row_h, 72.0) if text_size("Ag", T.body)[1] + 28 <= 72 else row_h

    items = []
    selected = vinyl_type(state)
    y = top - float(scroll or 0)
    for typ in VINYL_TYPES:
        rect = (L.LEFT + listpage.CARD_PAD, y, L.INNER_W - 2 * listpage.CARD_PAD, row_h) if listed else (L.LEFT, y, L.INNER_W, row_h)
        check = (L.RIGHT - CHECK_SIZE - 4, y + (row_h - CHECK_SIZE) / 2, float(CHECK_SIZE), float(CHECK_SIZE))
        items.append({
            "type": typ,
            "label": f"type {typ}",
            "selected": typ == selected,
            "rect": rect,
            "check": check,
            "hit": rect,
        })
        y += row_h
    content_h = row_h * len(VINYL_TYPES)
    return {
        "title": TITLE,
        "items": items,
        "top": top,
        "view_h": view_h,
        "content_h": content_h,
        "row_h": row_h,
        "clip": (L.LEFT, top, L.INNER_W, view_h),
        "style": "list" if listed else ("pads" if uses_pads() else "list"),
        "header": geo,
        "card": (float(L.LEFT), top - float(scroll or 0), float(L.INNER_W), content_h) if listed else None,
    }


__all__ = ["CHECK_SIZE", "TITLE", "vinyl_layout"]
