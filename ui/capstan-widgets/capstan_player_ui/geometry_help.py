"""Help-sheet geometry for the sound pages: the '?' target, the sheet box and
its wrapped body. Pure numbers and text measurement; no painting, and no
import of any render module (render_help paints with these)."""
from __future__ import annotations

from capstan_ui.controls import PAD_LIST_ROW_H
from capstan_ui.text import text_size, text_width
from capstan_ui.typography import T

from . import layout as L

HELP_ICON = 36
SHEET_PAD = 28
# The close bar is one list row tall (the design system's 100 px row, PAD_LIST_ROW_H): a full touch target
# with room around the label, not a strip squeezed against the bottom of the card.
CLOSE_H = PAD_LIST_ROW_H
BODY_GAP = 20   # body text to the close divider


def close_label_y(close_top: float, label_h: float) -> float:
    """Top of the 'close' label, centred in the close bar."""
    return close_top + (CLOSE_H - label_h) / 2


def help_rect_for_label(x: float, y: float, label: str, *, h: float = 28) -> tuple[float, float, float, float]:
    """Hit rect for a '?' just to the right of a section header."""
    tw = text_width(label, T.body)
    return (x + tw + 6, y + h / 2 - HELP_ICON / 2, HELP_ICON, HELP_ICON)


def wrap_help_text(text: str, width: float, font=None) -> list[str]:
    """Wrap on word boundaries. Explicit newlines stay as line breaks.

    Never shorten or cap the last line.
    """
    font = font or T.body
    lines: list[str] = []
    for chunk in (text or "").split("\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        cur = ""
        for word in chunk.split():
            trial = word if not cur else f"{cur} {word}"
            if cur and text_width(trial, font) > width:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        if cur:
            lines.append(cur)
    return lines


def help_sheet_max_h() -> float:
    return min(720.0, L.H * 0.62)


def help_sheet_height(title: str, body: str, width: float | None = None) -> float:
    """Sheet height that fits the title, wrapped body, and close bar."""
    w = L.INNER_W if width is None else float(width)
    body_w = max(8.0, w - SHEET_PAD * 2)
    title_h = text_size(title, T.title)[1] if title else 0.0
    lines = wrap_help_text(body, body_w)
    line_h = text_size("Ay", T.body)[1] + 8
    body_h = max(len(lines), 1) * line_h
    gap_title = 20 if title else 0
    h = SHEET_PAD + title_h + gap_title + body_h + BODY_GAP + CLOSE_H
    return min(h, help_sheet_max_h())


def help_sheet_rect(title: str = "", body: str = "") -> tuple[float, float, float, float]:
    w = L.INNER_W
    h = help_sheet_height(title, body) if (title or body) else help_sheet_max_h()
    x = L.LEFT
    y = (L.H - h) / 2 - 20
    return (x, y, w, h)
