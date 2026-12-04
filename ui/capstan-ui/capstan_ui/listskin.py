"""Shared pieces of the phone-style 'Speakers' list skin.

Gated on the theme flag [layout] settings_style = "list" (modern). Colours
are theme roles only, so dark and bright both work; everything is flat.
Used by capstan-settings (all pages) and by the sound pages in capstan-widgets.
"""
from __future__ import annotations

from typing import Any

LARGE_TITLE_K = 1.7
CARD_PAD = 24.0               # text inset inside a card
ROW_H = 100.0                 # default list-row height, design px; theme token [layout] settings_row_h overrides
SWITCH_W, SWITCH_H = 48.0, 28.0
CHEV_W = 16.0
TRAIL_GAP = 12.0              # between value / switch / chevron columns
SECTION_TOP = 44.0            # generous air above a small grey section header
SECTION_BELOW = 18.0          # header -> its card
FIRST_SECTION_TOP = 28.0      # description -> first header
RADIO_R = 13.0
# Page header, one source for the player's list pages (Sound, EQ, presets,
# vinyl, phase) and every Settings page (settings-match 2026-11-23): back
# chevron centre and big-title top below the page title line, description gap,
# content gap.
PAGE_TITLE_Y = 38.0           # = capstan_player_ui.layout / capstan_settings.layout TITLE_Y
BACK_CY_DY = 22.0
TITLE_DY = 52.0
DESC_GAP = 6.0
CONTENT_GAP = 24.0            # superseded by header_content_gap() (kept for old importers)


def header_content_gap() -> float:
    """Subtitle -> first group gap, design px: theme token [capstan]
    header_content_gap (default 36 = space_xl). Shared by every Settings page
    and the player's big-title pages."""
    try:
        from capstan_ui import theme
        return float(theme.current().metric("header_content_gap"))
    except Exception:
        return 36.0


def row_h() -> float:
    """Settings list-row height, design px: theme token [layout] settings_row_h
    (clamped 72..140), default ROW_H = 100. Only list-skin (modern) pages use it;
    toggle themes keep 72 and pad themes keep PAD_LIST_ROW_H."""
    try:
        from capstan_ui import theme
        v = theme.current().layout("settings_row_h")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(max(72, min(140, int(round(v)))))
    except Exception:
        pass
    return float(ROW_H)


def enabled() -> bool:
    from capstan_ui import theme

    return theme.list_settings()


def sentence(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def title_size() -> int:
    from capstan_ui.typography import T

    return int(round(T.title * LARGE_TITLE_K))


def section_size() -> int:
    from capstan_ui.typography import T

    return int(T.small)


def wrap(text: str, size: int, width: float, max_lines: int = 2) -> list[str]:
    from capstan_ui.text import text_width

    lines, cur = [], ""
    for w in text.split():
        trial = (cur + " " + w).strip()
        if cur and text_width(trial, size) > width:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return lines


def header_geometry(title: str, desc: str, *, left: float, width: float, title_y0: float,
                    back: bool) -> dict[str, Any]:
    """Back arrow row (subpages only), big title, grey description lines."""
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    ts = title_size()
    title_y = float(title_y0) + TITLE_DY
    title_h = float(text_size("Ag", ts, weight=int(T.title_weight))[1])   # as painted
    desc_y = title_y + title_h + DESC_GAP
    line_h = float(text_size("Ag", int(T.body))[1]) + 2.0
    lines = wrap(desc, int(T.body), width - 8.0) if desc else []
    bottom = desc_y + line_h * len(lines)
    return {
        "title": title, "title_size": ts, "title_y": title_y, "back": back,
        "back_cy": float(title_y0) + BACK_CY_DY, "left": left,
        "desc_lines": lines, "desc_y": desc_y, "line_h": line_h,
        "bottom": bottom, "content_top": bottom + header_content_gap(),
        "back_hit": (left - 12.0, 16.0, 220.0, title_y + title_h - 16.0),
    }


def paint_header(cr, geo: dict[str, Any]) -> None:
    from capstan_ui import icons as theme_icons
    from capstan_ui.style import FG, MUTED, set_source
    from capstan_ui.text import text_ink  # noqa: F401
    from capstan_ui.typography import T

    from capstan_ui import style as _s

    set_source(cr, _s.FULL_BG)
    cr.paint()
    left = geo["left"]
    if geo.get("back"):
        theme_icons.paint(cr, "back", left + 14.0, geo["back_cy"], 26, FG, fit="ink")
    _draw_text(cr, left + 4.0, geo["title_y"], geo["title"], geo["title_size"], FG, int(T.title_weight))
    y = geo["desc_y"]
    for line in geo["desc_lines"]:
        _draw_text(cr, left + 4.0, y, line, int(T.body), MUTED, int(T.content_weight))
        y += geo["line_h"]


def _draw_text(cr, x, y, text, size, color, weight) -> None:
    from capstan_ui.style import set_source
    from capstan_ui.text import show_text

    set_source(cr, color)
    show_text(cr, x, y, text, size, weight=weight)


def card_radius() -> float:
    from capstan_ui import theme

    return float(theme.current().metric("radius"))


def group_fill():
    from capstan_ui import look

    return look.group_fill()


def hairline_color():
    from capstan_ui.style import FG
    from capstan_ui.theme import mix

    return mix(group_fill(), FG, 0.16)


def paint_card(cr, rect) -> None:
    from capstan_ui.style import draw_round_rect, set_source

    x, y, w, h = rect
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, min(card_radius(), h / 2))
    set_source(cr, group_fill())
    cr.fill()


def paint_hairline(cr, x0: float, x1: float, y: float) -> None:
    from capstan_ui.style import BORDER_THIN, set_source

    set_source(cr, hairline_color())
    cr.set_line_width(BORDER_THIN)
    cr.move_to(x0, y)
    cr.line_to(x1, y)
    cr.stroke()


def paint_switch(cr, rect, on: bool, *, dimmed: bool = False) -> None:
    """Flat switch: accent track when on, outlined when off."""
    from capstan_ui.style import BORDER_THIN, FULL_BG, GOLD, MUTED, draw_round_rect, set_source

    x, y, w, h = rect
    r = h / 2
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, r)
    if on:
        set_source(cr, GOLD, 0.45 if dimmed else 1.0)
        cr.fill()
        set_source(cr, FULL_BG)
        cr.arc(x + w - r, y + r, r - 3, 0, 6.283185307179586)
        cr.fill()
    else:
        set_source(cr, MUTED)
        cr.set_line_width(2 * BORDER_THIN)
        cr.stroke()
        cr.arc(x + r, y + r, r - 4, 0, 6.283185307179586)
        cr.fill()


def paint_radio(cr, cx: float, cy: float, on: bool, *, dimmed: bool = False) -> None:
    """Radio circle: outlined, with a filled accent dot when selected."""
    from capstan_ui.style import BORDER_THIN, GOLD, MUTED, set_source

    cr.new_path()
    set_source(cr, GOLD if on else MUTED, 0.5 if dimmed else 1.0)
    cr.set_line_width(2 * BORDER_THIN)
    cr.arc(cx, cy, RADIO_R, 0, 6.283185307179586)
    cr.stroke()
    if on:
        cr.new_path()
        cr.arc(cx, cy, RADIO_R - 6.0, 0, 6.283185307179586)
        cr.fill()
