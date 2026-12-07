"""Geometry of the full-screen settings app in 720x1280 design px.

Drawing and hit-testing share these numbers so a tap lands where the
thing is drawn. Typography uses only the four capstan-ui type tokens.
"""
from __future__ import annotations

from capstan_ui.controls import PAD_LIST_ROW_H
from capstan_ui.edges import EDGE_BAND_PX, in_system_edge_band
from capstan_ui.style import APP_W_SIZE, MARGIN, _m
from capstan_ui.typography import PAGE_CONTENT_DY, SECTION_CONTENT_GAP
from capstan_shell.indicator import (
    HOME_INDICATOR,
    HOME_INDICATOR_H,
    HOME_INDICATOR_MARGIN,
    HOME_INDICATOR_W,
)

from .pages import DEFAULT_PAGE, PAGES, normalize_page, title_for
from .themes import ThemeRecord

from capstan_ui.style import SCREEN_H as H, SCREEN_W as W  # noqa: F401 — rebound in _retheme
from capstan_ui import config as _config

def _sync_display_size() -> None:
    global W, H
    from capstan_ui import style
    W, H = style.SCREEN_W, style.SCREEN_H

_sync_display_size()
PANEL = (MARGIN, MARGIN, W - 2 * MARGIN, H - 2 * MARGIN)
LEFT = MARGIN + _m("panel_pad")
RIGHT = W - LEFT
INNER_W = RIGHT - LEFT
LEFT0, RIGHT0, INNER0 = LEFT, RIGHT, INNER_W   # page edges; LEFT / RIGHT are inset by a card's padding in list style
from capstan_ui.listskin import PAGE_TITLE_Y as _PAGE_TITLE_Y  # noqa: E402  one top inset for player + settings

TITLE_Y = int(_PAGE_TITLE_Y)
W_SIZE = APP_W_SIZE  # shared with the other app: set in capstan_ui.style
EDGE_BAND = EDGE_BAND_PX
# Rows (same geometry as the player's sound hub): single line, one right
# column for '?', toggles and values, a reserved chevron slot at RIGHT.
# ROW_H / SECTION_H are the toggle-theme defaults; pad themes read the
# live height from row_h() / section_h() so a theme switch updates layout
# without a restart (control_style is already in layout_signature).
ROWS_TOP = TITLE_Y + PAGE_CONTENT_DY
ROW_H = 72
SECTION_H = 56
PAD_SECTION_H = 72
CHEVRON_W = 20
TOGGLE_W, TOGGLE_H = 42, 22
TOGGLE_GAP = 8
HELP_ICON = 36
HIT_PAD = 16
BACK_W = 36
LABEL_GAP = 16
# Theme page: the grid starts right under the title (no always-on row here).
GRID_TOP = TITLE_Y + PAGE_CONTENT_DY + 8
GRID_COLS = 2
NAME_LINES = 2
CHECK_SIZE = 22

# Panel ends above the home indicator and the 28 px system edge band.
PANEL = (MARGIN, MARGIN, W - 2 * MARGIN, HOME_INDICATOR[1] - MARGIN - MARGIN)
GRID_BOTTOM = PANEL[1] + PANEL[3] - _m("space_m")



def _sync_w_size() -> None:
    """Header W size follows the theme's battery figure height (font metrics)."""
    global W_SIZE
    from capstan_ui import style
    W_SIZE = style.app_w_size()


def _retheme() -> None:
    """Recompute derived geometry after a live theme reload."""
    global LEFT, RIGHT, INNER_W, PANEL, GRID_BOTTOM, ROWS_TOP, GRID_TOP, W_SIZE
    global LEFT0, RIGHT0, INNER0
    _sync_display_size()
    _sync_w_size()
    LEFT = MARGIN + _m("panel_pad")
    RIGHT = W - LEFT
    INNER_W = RIGHT - LEFT
    PANEL = (MARGIN, MARGIN, W - 2 * MARGIN, HOME_INDICATOR[1] - MARGIN - MARGIN)
    GRID_BOTTOM = PANEL[1] + PANEL[3] - _m("space_m")
    ROWS_TOP = TITLE_Y + PAGE_CONTENT_DY
    GRID_TOP = TITLE_Y + PAGE_CONTENT_DY + 8
    LEFT0, RIGHT0, INNER0 = LEFT, RIGHT, INNER_W
    _apply_list_geometry()


from .pages import WIFI_SSID_TITLE_PAGES, BT_NAME_TITLE_PAGES
WIFI_NAME_PAGES = WIFI_SSID_TITLE_PAGES + BT_NAME_TITLE_PAGES   # titles that are a network / device name


def list_style() -> bool:
    """[layout] settings_style = "list" (modern): Speakers-style list pages."""
    from capstan_ui import theme

    return theme.list_settings()


def list_header(page: str | None = None, title: str = "", back: bool = True) -> dict:
    """Large title + grey description geometry of a list page (1-line desc)."""
    from capstan_ui import listskin as S

    from .pages import description_for

    return S.header_geometry(title, description_for(page) if page else "x", left=float(LEFT0),
                             width=float(INNER0), title_y0=float(TITLE_Y), back=back)


def _apply_list_geometry() -> None:
    """In list style rows live inside cards: LEFT / RIGHT become the text edges
    (card edge + padding) and the switch / chevron columns match the Sound page."""
    global LEFT, RIGHT, INNER_W, ROWS_TOP, CHEVRON_W, TOGGLE_W, TOGGLE_H, TOGGLE_GAP
    if list_style():
        from capstan_ui import listskin as S

        LEFT = LEFT0 + S.CARD_PAD
        RIGHT = RIGHT0 - S.CARD_PAD
        INNER_W = RIGHT - LEFT
        CHEVRON_W, TOGGLE_W, TOGGLE_H, TOGGLE_GAP = int(S.CHEV_W), int(S.SWITCH_W), int(S.SWITCH_H), int(S.TRAIL_GAP)
        # The first group starts header_content_gap below the subtitle, as on the
        # player's big-title pages (was content_top - 16: an 8 px box gap).
        ROWS_TOP = list_header(None, "x", back=False)["content_top"]
    else:
        LEFT, RIGHT, INNER_W = LEFT0, RIGHT0, INNER0
        CHEVRON_W, TOGGLE_W, TOGGLE_H, TOGGLE_GAP = 20, 42, 22, 8

_sync_w_size()
_apply_list_geometry()


def rect_contains(r: tuple[float, float, float, float], x: float, y: float) -> bool:
    rx, ry, rw, rh = r
    return rx <= x <= rx + rw and ry <= y <= ry + rh


def in_edge_band(y: float) -> bool:
    return in_system_edge_band(y, H, band=EDGE_BAND)


def _grid_metrics(n: int) -> tuple[float, float, float, float, float, float]:
    """Return (x0, y0, cell_w, preview_h, gap_x, gap_y) for n theme cards."""
    gap_x = float(_m("tile_gap"))
    gap_y = float(_m("space_m"))
    x0 = float(LEFT0)
    y0 = float(GRID_TOP)
    usable_w = float(INNER0)
    usable_h = float(GRID_BOTTOM - GRID_TOP)
    cols = GRID_COLS
    rows = max(1, (max(n, 1) + cols - 1) // cols)
    cell_w = (usable_w - gap_x * (cols - 1)) / cols
    # Name sits under the preview: two body-sized lines plus a small gap.
    from capstan_ui.typography import T
    from capstan_ui.text import text_size

    _tw, name_h = text_size("Ag", T.body)
    name_block = name_h * NAME_LINES + 8
    cell_h = (usable_h - gap_y * (rows - 1)) / rows
    preview_h = max(80.0, cell_h - name_block)
    # Keep the 360x640 preview aspect if it fits; otherwise use the cell width.
    preview_from_w = cell_w * (640.0 / 360.0)
    if preview_from_w < preview_h:
        preview_h = preview_from_w
    return x0, y0, cell_w, preview_h, gap_x, gap_y


def theme_card_rects(
    themes: list[ThemeRecord],
) -> list[tuple[str, tuple[float, float, float, float], tuple[float, float, float, float]]]:
    """(theme id, preview rect, name rect) for each listed theme, left to right."""
    if not themes:
        return []
    x0, y0, cell_w, preview_h, gap_x, gap_y = _grid_metrics(len(themes))
    from capstan_ui.typography import T
    from capstan_ui.text import text_size

    _tw, name_h = text_size("Ag", T.body)
    name_block = name_h * NAME_LINES + 8
    cell_h = preview_h + name_block
    out = []
    for i, rec in enumerate(themes):
        col, row = i % GRID_COLS, i // GRID_COLS
        x = x0 + col * (cell_w + gap_x)
        y = y0 + row * (cell_h + gap_y)
        preview = (x, y, cell_w, preview_h)
        name = (x, y + preview_h + 6, cell_w, name_block)
        out.append((rec.id, preview, name))
    return out


# --- theme page: carousel of player previews + appearance (modes) ----------------

CARD_W_FRAC = 0.46          # widest selected preview / screen width (shrinks when the appearance block needs room)
CARD_GAP = 28
CARD_RADIUS = 22
MODE_CARD_K = 0.60          # mode card height / carousel card height
LARGE_TITLE_K = 1.7         # large page title = title size * K


def large_title() -> bool:
    from capstan_ui import look
    return look.get("page_title") == "large"


def large_title_size() -> int:
    from capstan_ui.typography import T
    return int(round(T.title * LARGE_TITLE_K))


def theme_page_back_hit(title: str) -> tuple[float, float, float, float]:
    if large_title():
        return (0.0, 8.0, 160.0, 96.0)
    return back_hit(title)


def theme_step(card_w: float) -> float:
    return card_w + CARD_GAP


THEME_BTN_GAP = 24.0           # between options and apply, and above the pair


def theme_button_h() -> float:
    from capstan_ui.controls import PAD_H
    return float(PAD_H)


THEME_OPTIONS_PAGE_ID = "theme/options"   # pages.THEME_OPTIONS_PAGE (no import cycle)


def theme_pad_y() -> float:
    """Top of the page-level theme pads (apply, options): anchored at the
    bottom, the same place on the carousel and on the options page."""
    return float(GRID_BOTTOM) - 8 - theme_button_h()


def theme_pad_rects(has_options: bool):
    """(options, apply) page-level pads at standard pad height. With look
    options: options left half, apply right half; otherwise apply is full width.
    The options page draws apply at exactly this rect too (never in a card)."""
    btn_h = theme_button_h()
    y = theme_pad_y()
    left, inner = float(LEFT), float(INNER_W)
    if has_options:
        half = (inner - THEME_BTN_GAP) / 2
        return (left, y, half, btn_h), (left + half + THEME_BTN_GAP, y, half, btn_h)
    return None, (left, y, inner, btn_h)


def theme_apply_rect(themes, focus: int):  # noqa: ANN001
    """The apply pad's rect for the centred theme (shared by both pages)."""
    from .themes import look_options

    if not themes:
        return None
    rec = themes[max(0, min(len(themes) - 1, int(focus)))]
    return theme_pad_rects(bool(look_options(rec)))[1]


def theme_geometry(themes: list[ThemeRecord], focus: int, drag: float = 0.0) -> dict:
    """Everything the theme page draws and hits, in design px.

    focus is the centred theme index and drag the live finger offset (px).
    Under the carousel: the apply pad (primary, gold) and, only for a theme
    with look options (themes.look_options), the options pad to its left.
    The carousel only previews; apply commits."""
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    from .themes import look_options

    n = len(themes)
    body_h = text_size("Ag", T.body)[1]
    title_h = text_size("Ag", T.title, bold=True)[1]
    if large_title():
        from capstan_ui.text import text_size as _ts
        big_h = _ts("Ag", large_title_size())[1]
        title_y = TITLE_Y + 52.0
        desc_y = title_y + big_h + 6
        back_cy = TITLE_Y + 22.0
    else:
        title_y = float(TITLE_Y)
        desc_y = title_y + title_h + 12
        back_cy = title_y + title_h / 2
    content_top = desc_y + body_h + 28
    bottom = float(GRID_BOTTOM) - 8
    name_h = body_h * NAME_LINES + 8
    dots_h = 40.0
    btn_h = theme_button_h()
    below = name_h + 12 + dots_h + THEME_BTN_GAP + btn_h
    avail = bottom - content_top - below
    card_h = max(120.0, min(W * CARD_W_FRAC * 640.0 / 360.0, avail))
    card_w = card_h * 360.0 / 640.0
    cx = W / 2.0
    focus = max(0, min(max(n - 1, 0), int(focus)))
    step = theme_step(card_w)
    pos = focus - drag / step if step else float(focus)
    cards = []
    for i, rec in enumerate(themes):
        x = cx - card_w / 2 + (i - pos) * step
        if x + card_w < -2 or x > W + 2:
            continue
        cards.append((rec.id, i, (x, content_top, card_w, card_h)))
    name_y = content_top + card_h + 10
    dots_y = name_y + name_h + 12 + dots_h / 2 - 6
    dots = [(cx + (i - (n - 1) / 2) * 20.0, dots_y) for i in range(n)]
    cur = themes[focus] if themes else None
    options, apply = theme_pad_rects(bool(cur is not None and look_options(cur)))
    return {
        "title_y": title_y, "desc_y": desc_y, "back_cy": back_cy,
        "content_top": content_top, "card": (card_w, card_h), "step": step,
        "cards": cards, "name_y": name_y, "name_h": name_h, "dots": dots,
        "carousel_band": (0.0, content_top - 8, float(W), card_h + name_h + 24),
        "reserve_modes": False, "modes": [], "mode_label_y": None, "focus": focus,
        "apply": apply if cur is not None else None, "options": options,
    }


# --- wallpaper picker (0.8.0): thumbnails + names, 3 columns ----------------------

WALLPAPER_PAGE_ID = "theme/wallpaper"     # pages.WALLPAPER_PAGE (no import cycle)
WALL_COLS = 3
WALL_GAP = 20.0
WALL_ASPECT = 1280.0 / 720.0              # portrait panel


def wallpaper_geometry(n: int) -> dict:
    """Picker cells in design px: up to 3 per row, portrait thumbnails sized so
    every option (at most 12) fits above the bottom margin without scrolling.
    cells: [(index, thumbnail rect)]; names sit under each thumbnail."""
    import math

    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    body_h = text_size("Ag", T.body)[1]
    name_h = body_h * NAME_LINES + 8
    top = float(ROWS_TOP) + 8.0
    bottom = float(GRID_BOTTOM) - 8.0
    cols = WALL_COLS
    rows = max(1, math.ceil(max(n, 1) / cols))
    x0, inner = (float(LEFT0), float(INNER0)) if list_style() else (float(LEFT), float(INNER_W))
    cell_w = (inner - WALL_GAP * (cols - 1)) / cols
    avail = (bottom - top - WALL_GAP * (rows - 1)) / rows - name_h - 10.0
    card_h = max(60.0, min(cell_w * WALL_ASPECT, avail))
    card_w = card_h / WALL_ASPECT
    cells = []
    for i in range(max(0, n)):
        col, row = i % cols, i // cols
        x = x0 + col * (cell_w + WALL_GAP) + (cell_w - card_w) / 2
        y = top + row * (card_h + name_h + 10.0 + WALL_GAP)
        cells.append((i, (x, y, card_w, card_h)))
    return {"top": top, "card": (card_w, card_h), "cell_w": cell_w, "name_h": name_h,
            "cells": cells, "radius": min(float(CARD_RADIUS) * 0.6, card_w / 6)}


def wallpaper_hits(state) -> list[tuple[str, tuple[float, float, float, float]]]:  # noqa: ANN001
    """One hit per option: the thumbnail plus its name, at least the cell width."""
    getter = getattr(state, "wallpaper_choices", None)
    opts = getter()[0] if getter else ()
    geo = wallpaper_geometry(len(opts))
    out = []
    for (i, (x, y, w, h)), opt in zip(geo["cells"], opts):
        cx = x + w / 2
        hw = max(w, geo["cell_w"])
        out.append((f"wallpaper:{opt.id}", (cx - hw / 2, y, hw, h + 10.0 + geo["name_h"])))
    return out


def theme_swipe_target(focus: int, n: int, dx: float, card_w: float) -> int:
    """Index after a horizontal drag of dx px: a quarter card moves one
    theme, a whole step moves one more; clamped to the list."""
    if n <= 0:
        return 0
    step = theme_step(card_w)
    moved = max(1, int(abs(dx) / step + 0.75)) if abs(dx) >= step * 0.25 else 0
    new = focus - moved if dx > 0 else focus + moved
    return max(0, min(n - 1, new))


def toggle_x() -> float:
    return float(RIGHT - TOGGLE_W - CHEVRON_W - TOGGLE_GAP)


def value_right() -> float:
    """Right edge of every value: the toggle column, never the chevron slot."""
    return toggle_x() + TOGGLE_W


def help_x() -> float:
    return toggle_x() - 8 - HELP_ICON


def chevron_x() -> float:
    return float(RIGHT - CHEVRON_W)


def title_x(back: bool) -> float:
    return float(LEFT + (BACK_W if back else 0))


def back_hit(title: str) -> tuple[float, float, float, float]:
    """Back chevron plus the title: a generous 72 px tall target from the bezel."""
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    right = title_x(True) + text_width(title, T.title, bold=True) + 16
    return (0.0, 8.0, right, 72.0)


def row_h() -> float:
    """Live list-row height: 72 in toggle themes, 100 in pad (gold) themes."""
    if list_style():
        from capstan_ui import listskin as S
        return float(S.row_h())
    from capstan_ui.controls import list_row_h
    return float(list_row_h())


def section_h() -> float:
    """Section header block; slightly taller in pad themes to match rows."""
    if list_style():
        from capstan_ui import listskin as S
        return float(S.SECTION_TOP + S.section_size() + 10 + S.SECTION_BELOW)
    from capstan_ui.controls import uses_pads
    return float(PAD_SECTION_H if uses_pads() else SECTION_H)


def packages_lead_gap() -> float:
    """One body-line of space before the about-page 'packages:' header."""
    from capstan_ui.text import text_size
    from capstan_ui.typography import T
    return float(text_size("Ay", T.body)[1])


def rows_clip_bottom() -> float:
    """Bottom of the scrollable row viewport (above the home indicator)."""
    return float(PANEL[1] + PANEL[3])


PAD_TOGGLE_GAP = 20  # between stacked named bars (sound-hub breathing room)
QS_PAD_GAP = 12  # side-by-side pads; matches the quick-settings button gap
PAD_TOGGLE_IDS = ("always-on", "battery-care", "direct-dc", "home-library", "home-nowplaying",
                  "boot-to-player", "wifi", "bluetooth", "usb-data", "usb-dac", "wifi-autojoin",
                  "wifi-autooff", "bt-autooff")


def pad_toggle_row(row) -> bool:  # noqa: ANN001
    """Display, battery and home screen named bars, only when the theme uses
    pad controls (toggle themes keep the switch rows)."""
    from capstan_ui.controls import uses_pads
    if list_style():
        return False  # list style: a plain switch row inside a card
    return uses_pads() and getattr(row, "kind", "") == "toggle" and row.id in PAD_TOGGLE_IDS


def usb_pad_pair(rows, i: int) -> bool:  # noqa: ANN001
    """True when rows[i] and rows[i+1] are the USB pads, shown side by side."""
    if i < 0 or i + 1 >= len(rows or ()):
        return False
    a, b = rows[i], rows[i + 1]
    return (
        pad_toggle_row(a)
        and pad_toggle_row(b)
        and getattr(a, "id", "") == "usb-data"
        and getattr(b, "id", "") == "usb-dac"
    )


def usb_title_lead() -> float:
    """Extra space under the page title before the USB pad row (space_xl)."""
    return float(_m("space_xl"))


def usb_help_lead() -> float:
    """Gap between the pad or switch row and the first help block (space_xl)."""
    return float(_m("space_xl"))


def usb_help_gap() -> float:
    """Gap between USB help text blocks (space_l). Not used between wrapped lines."""
    return float(_m("space_l"))


def _usb_para_lines(*texts: str) -> list[str]:
    from capstan_ui.controls import wrap_lines
    from capstan_ui.typography import T

    out: list[str] = []
    for text in texts:
        for para in (text or "").split("\n"):
            para = para.strip()
            if not para:
                continue
            out.extend(wrap_lines(para, float(INNER_W), int(T.body)) or [para])
    return out


def usb_footer_paras(row) -> list[str]:  # noqa: ANN001
    return [ln.strip() for ln in (getattr(row, "footer", "") or "").splitlines() if ln.strip()]


def usb_text_blocks(*rows) -> list[tuple[str, str]]:  # noqa: ANN001
    """Help and unplug blocks under USB controls, in draw order.

    kind is 'help' or 'note' (unplug). Link state is drawn on the control,
    not in this block. Wrapped lines stay inside one block.
    """
    blocks: list[tuple[str, str]] = []
    for row in rows:
        if row is None:
            continue
        detail = (getattr(row, "detail", "") or "").strip()
        if detail:
            blocks.append(("help", detail))
    footer_row = None
    for row in rows:
        if row is not None and usb_footer_paras(row):
            footer_row = row
    if footer_row is not None:
        blocks.extend(("note", p) for p in usb_footer_paras(footer_row))
    return blocks


def _usb_blocks_h(blocks: list[tuple[str, str]], *, lead: float) -> float:
    if not blocks:
        return 0.0
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    lh = float(text_size("Ay", T.body)[1])
    h = float(lead)
    prev = None
    for _kind, text in blocks:
        if prev is not None:
            h += usb_help_gap()
        h += len(_usb_para_lines(text)) * lh
        prev = _kind
    return h


def usb_pair_help_h(a, b) -> float:  # noqa: ANN001
    """Height of the dim help block under a side-by-side USB pad row."""
    return _usb_blocks_h(usb_text_blocks(a, b), lead=usb_help_lead())


def footer_h(row) -> float:  # noqa: ANN001
    """Extra height under a stacked USB switch for the unplug note."""
    blocks = [(k, t) for k, t in usb_text_blocks(row) if k != "help"]
    if not blocks:
        return 0.0
    return _usb_blocks_h(blocks, lead=usb_help_gap())


def usb_switch_band_h(row) -> float:  # noqa: ANN001
    """List-switch band (toggle themes): grows slightly when a dim status sublabel is on."""
    status = (getattr(row, "status", "") or "").strip()
    if not status:
        return row_h()
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    lh = float(text_size("Ay", T.body, bold=True)[1])
    sh = float(text_size("Ay", T.body)[1])
    # Extra band padding so the dim sublabel doesn't sit on the help below.
    return max(row_h(), lh + 4.0 + sh + 2 * float(_m("space_m")))


def usb_pair_pad_h(a, b, half: float) -> float:  # noqa: ANN001
    """Shared height of a side-by-side USB pad pair (both pads the same)."""
    from capstan_ui.controls import PAD_H, named_pad_h

    return max(
        float(PAD_H),
        float(row_h()),
        named_pad_h(a.label, status=(getattr(a, "status", "") or ""), width=half),
        named_pad_h(b.label, status=(getattr(b, "status", "") or ""), width=half),
    )


INTRO_LOGO_W = 300.0
INTRO_GAP = 22.0
INTRO_TOP = 40.0


def intro_lines(row) -> list[str]:  # noqa: ANN001
    """About-page paragraph wrapped at body size inside the page's text column."""
    from capstan_ui.typography import T

    from .wrapping import wrap_text
    return wrap_text(row.label, float(INNER0) - 8.0, int(T.body))


def about_intro_lines() -> list[str]:
    """The About description in its fixed lines, centred by the painter. A line that
    is wider than the text column falls back to normal word wrapping."""
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    from .pages import ABOUT_INTRO_LINES
    from .wrapping import wrap_text
    width = float(INNER0) - 8.0
    out: list[str] = []
    for line in ABOUT_INTRO_LINES:
        if text_width(line, int(T.body)) <= width:
            out.append(line)
        else:
            out += wrap_text(line, width, int(T.body))
    return out


def about_notice_lines() -> list[str]:
    """Concise non-affiliation notice below the About description, wrapped if narrow."""
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    from .pages import ABOUT_NOTICE_LINES
    from .wrapping import wrap_text
    width = float(INNER0) - 8.0
    out: list[str] = []
    for line in ABOUT_NOTICE_LINES:
        if text_width(line, int(T.small)) <= width:
            out.append(line)
        else:
            out += wrap_text(line, width, int(T.small))
    return out


# The theme's seal ([look] seal, 0.8.0): a small square above the Capstan
# wordmark on the About page only (never the home or the lock screen).
ABOUT_SEAL = 64.0
ABOUT_SEAL_GAP = 18.0
INTRO_NOTICE_GAP = 12.0


def about_seal_h() -> float:
    """Room the seal takes above the wordmark: 0 for a theme without one."""
    from capstan_ui import look
    return ABOUT_SEAL + ABOUT_SEAL_GAP if look.seal_file() is not None else 0.0


def about_intro_h(seal: bool = False) -> float:
    notice = about_notice_lines()
    notice_h = (INTRO_NOTICE_GAP + intro_notice_line_h() * len(notice)) if notice else 0.0
    base = intro_logo_h() + INTRO_GAP + intro_line_h() * len(about_intro_lines()) + notice_h
    return base + (about_seal_h() if seal else 0.0)


def _about_block(rows):  # noqa: ANN001
    """(top of the whole block, seal shown?) centred in the free space between the
    group and the bottom margin; the seal is dropped first when space is short;
    None when even the wordmark block does not fit."""
    group_bottom = max((r[1] + r[3] for _row, r in row_boxes(rows)), default=None)
    if group_bottom is None:
        return None
    free = float(GRID_BOTTOM) - group_bottom
    for seal in ((True, False) if about_seal_h() > 0 else (False,)):
        block = about_intro_h(seal)
        if free >= block + 2 * 24.0:
            return group_bottom + (free - block) / 2, seal
    return None


def about_intro_top(rows) -> float | None:  # noqa: ANN001
    """Top of the wordmark (below the seal when one is shown); None when it does not fit."""
    got = _about_block(rows)
    if got is None:
        return None
    top, seal = got
    return top + (about_seal_h() if seal else 0.0)


def about_seal_box(rows) -> tuple[float, float, float] | None:  # noqa: ANN001
    """(x, y, size) of the About seal, centred over the wordmark; None without a
    seal or when it does not fit."""
    got = _about_block(rows)
    if got is None or not got[1]:
        return None
    cx = float(LEFT0) + float(INNER0) / 2
    return cx - ABOUT_SEAL / 2, got[0], ABOUT_SEAL


def intro_logo_h() -> float:
    from . import logo
    return logo.HEIGHT * INTRO_LOGO_W / logo.WIDTH


def intro_line_h() -> float:
    from capstan_ui.text import text_size
    from capstan_ui.typography import T
    return float(text_size("Ay", int(T.body))[1]) * 1.25


def intro_notice_line_h() -> float:
    from capstan_ui.text import text_size
    from capstan_ui.typography import T
    return float(text_size("Ay", int(T.small))[1]) * 1.25


def intro_h(row) -> float:  # noqa: ANN001
    """Logo, a gap, the paragraph, and a gap before the first section."""
    return INTRO_TOP + intro_logo_h() + INTRO_GAP + intro_line_h() * len(intro_lines(row)) + INTRO_GAP


def note_h() -> float:
    """Two body lines plus a little padding, so a wrapping caption fits."""
    from capstan_ui.text import text_size
    from capstan_ui.typography import T
    return float(text_size("Ay", T.body)[1] * 2 + 16)


FIELD_H = 76
EYE_S = 36
FORM_ACTION_H = 76

# Form / confirmation action buttons drawn as consistent action pads
# (outlined secondary + accent-filled primary), matching Theme's Options / Apply.
_FORM_ACTION_PREFIXES = ("stream-login-", "stream-signout-confirm-", "stream-signout-cancel")
_FORM_ACTION_EXACT = frozenset({
    "qobuz-signin-submit",
    "wifi-join", "wifi-connect", "wifi-forget", "wifi-forget-cancel",
    "bt-pair", "bt-cancel", "bt-forget", "bt-forget-cancel",
})


def form_action_row(row) -> bool:  # noqa: ANN001
    if getattr(row, "kind", "") != "action":
        return False
    rid = getattr(row, "id", "") or ""
    return rid in _FORM_ACTION_EXACT or rid.startswith(_FORM_ACTION_PREFIXES)


def form_action_pair(rows, i: int) -> bool:  # noqa: ANN001
    """True when rows[i] and rows[i+1] are a two-button form action bar (e.g. Cancel + Sign in)."""
    if i < 0 or i + 1 >= len(rows or ()):
        return False
    a, b = rows[i], rows[i + 1]
    if not (form_action_row(a) and form_action_row(b)):
        return False
    # Only pair when the two buttons end the action run (avoid pairing 3-button groups awkwardly).
    if i + 2 < len(rows) and form_action_row(rows[i + 2]):
        return False
    return True


def field_h() -> float:
    return float(FIELD_H)


def action_h(row=None) -> float:  # noqa: ANN001
    if row is not None and form_action_row(row):
        return float(FORM_ACTION_H)
    from capstan_ui.controls import PAD_H, uses_pads
    return float(PAD_H) if uses_pads() else float(row_h())


def field_eye_rect(rect) -> tuple[float, float, float, float]:  # noqa: ANN001
    x, y, w, h = rect
    s = float(EYE_S)
    return (x + w - s - 16, y + (h - s) / 2, s, s)



# Row kinds that share one list-style card. Kept here so layout (row_boxes)
# and render (paint_card) use the same grouping.
CARD_KINDS = ("toggle", "choice", "slider", "value", "nav", "brand", "meter",
              "scan", "wifi-net", "bt-dev", "action")

DETAIL_BELOW = 8.0  # space under a hanging dim help line (detail_h)


def detail_h(row) -> float:  # noqa: ANN001
    """Extra height under a toggle for a short dim help line (body type)."""
    detail = (getattr(row, "detail", "") or "").strip()
    if not detail:
        return 0.0
    from capstan_ui.text import text_size, text_width
    from capstan_ui.typography import T

    lh = float(text_size("Ay", T.body)[1])
    lines = 1
    # Pads use the full row width; list switches leave the toggle column clear.
    if pad_toggle_row(row):
        avail = float(INNER_W)
    else:
        avail = float(INNER_W) - float(TOGGLE_W) - 24
    if avail > 0 and text_width(detail, T.body) > avail:
        lines = 2
    return lh * lines + DETAIL_BELOW


def hanging_detail(row) -> bool:  # noqa: ANN001
    """True when a dim help line is drawn under the switch band, not centred in the row."""
    if getattr(row, "kind", "") != "toggle":
        return False
    if not (getattr(row, "detail", "") or "").strip():
        return False
    return not pad_toggle_row(row)


def list_row_text_inset() -> float:
    """Space above a centred body label in a standard list row.

    That is also the top inset of a list-style card (the first label is
    centred in row_h).
    """
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    lh = float(text_size("Ay", T.body)[1])
    return max(0.0, (float(row_h()) - lh) / 2.0)


def list_card_tail_pad(row) -> float:  # noqa: ANN001
    """Extra height under the last row of a list-style card so a hanging
    detail's bottom inset matches the card's top inset. Zero in pad/toggle
    themes, and for mid-card rows (applied in row_boxes)."""
    if not list_style() or not hanging_detail(row):
        return 0.0
    return max(0.0, list_row_text_inset() - DETAIL_BELOW)



def prompt_h(row) -> float:  # noqa: ANN001
    from capstan_ui.controls import wrap_lines
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    text = (getattr(row, "label", "") or "").strip() or "Ay"
    lines = wrap_lines(text, float(INNER_W), int(T.body)) or [text]
    lh = float(text_size("Ay", T.body)[1])
    return max(float(row_h()), lh * len(lines) + 2 * float(_m("space_l")))


def passkey_h() -> float:
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    lh = float(text_size("0", T.display, bold=True)[1])
    return lh + 2 * float(_m("space_xl"))


def qr_h() -> float:
    """Square QR code card height for TIDAL device-code sign-in."""
    return 276.0


ABOUT_GROUP_GAP = 24.0   # air between the hub's main group and the About group
ABOUT_LOGO = 52.0        # Capstan mark in the hub About row (design px)
ABOUT_LOGO_GAP = 18.0    # Capstan mark to the two text lines
METER_BAR_H = 4.0
ROW_MIN_H = 100.0        # About and storage rows are never shorter than this (design px)
ROW_PAD_Y = 24.0         # padding above and below the content of those rows
ABOUT_LINE_GAP = 4.0     # between the two text lines of the About row
METER_LABEL_GAP = 16.0   # label line to the thin bar


def about_row_h() -> float:
    """Hub About row: logo plus two body lines, never shorter than 100 design px."""
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    two = text_size("Ay", T.body)[1] * 2 + ABOUT_LINE_GAP
    return max(ROW_MIN_H, ABOUT_LOGO, two + 2 * ROW_PAD_Y)


def meter_row_h() -> float:
    """About storage row: label / value line plus a thin bar."""
    from capstan_ui.text import text_size
    from capstan_ui.typography import T

    return max(ROW_MIN_H, ROW_PAD_Y + text_size("Ay", T.body)[1] + METER_LABEL_GAP + METER_BAR_H + ROW_PAD_Y)


def row_extent(row) -> float:  # noqa: ANN001
    """Full allocated height of a row, including a dim help line."""
    from capstan_ui.controls import PAD_H

    if row.kind == "section":
        return section_h()
    if row.kind == "note":
        return note_h()
    if row.kind == "intro":
        return intro_h(row)
    if row.kind == "gap":
        return ABOUT_GROUP_GAP
    if row.kind == "brand":
        return about_row_h()
    if row.kind == "meter":
        return meter_row_h()
    if row.kind == "field":
        return field_h()
    if row.kind == "prompt":
        return prompt_h(row)
    if row.kind == "passkey":
        return passkey_h()
    if row.kind == "qr":
        return qr_h()
    if row.kind == "action":
        return action_h(row)
    if pad_toggle_row(row):
        from capstan_ui.controls import named_pad_h
        status = (getattr(row, "status", "") or "").strip()
        pad_h = max(
            float(PAD_H),
            float(row_h()),
            named_pad_h(row.label[:1].upper() + row.label[1:], status=status, width=float(INNER_W)),   # drawn in sentence case
        )
        return pad_h + detail_h(row) + footer_h(row)
    band = (usb_switch_band_h(row)
            if getattr(row, "id", "") in ("usb-data", "usb-dac") or (row.kind == "toggle" and (getattr(row, "status", "") or "").strip())
            else row_h())
    return band + detail_h(row) + footer_h(row)


def row_boxes(rows, scroll: float = 0.0) -> list[tuple[object, tuple[float, float, float, float]]]:  # noqa: ANN001
    """(row, rect) top to bottom. Heights follow the live theme.

    Pass scroll to shift rows up inside the viewport. The about-page
    'packages:' section always gets a one-line lead-in, in every theme.
    """
    out = []
    y = float(ROWS_TOP) - float(scroll or 0.0)
    prev_pad = False
    i = 0
    rows = list(rows or [])
    while i < len(rows):
        row = rows[i]
        if row.kind == "section" and getattr(row, "id", "") == "s-packages":
            y += packages_lead_gap()
        usb_id = getattr(row, "id", "")
        if usb_id in ("usb-data", "usb-dac") and getattr(row, "kind", "") == "toggle":
            prev = rows[i - 1] if i else None
            prev_usb = prev is not None and getattr(prev, "id", "") in ("usb-data", "usb-dac")
            if not prev_usb:
                y += usb_title_lead()
        if usb_pad_pair(rows, i):
            gap = float(QS_PAD_GAP)
            half = (float(INNER_W) - gap) / 2
            pad_h = usb_pair_pad_h(rows[i], rows[i + 1], half)
            out.append((rows[i], (float(LEFT), y, half, pad_h)))
            out.append((rows[i + 1], (float(LEFT) + half + gap, y, half, pad_h)))
            y += pad_h + usb_pair_help_h(rows[i], rows[i + 1])
            prev_pad = False
            i += 2
            continue
        if form_action_pair(rows, i):
            if i:
                y += float(PAD_TOGGLE_GAP)
            gap = float(QS_PAD_GAP)
            x0 = float(LEFT0) if list_style() else float(LEFT)
            total_w = float(INNER0) if list_style() else float(INNER_W)
            half = (total_w - gap) / 2.0
            bh = float(FORM_ACTION_H)
            a, b = rows[i], rows[i + 1]
            # Primary (selected) action sits on the right, secondary (Cancel) on the left —
            # matching Theme's Options (left) + Apply (right).
            if getattr(a, "selected", False) and not getattr(b, "selected", False):
                out.append((b, (x0, y, half, bh)))
                out.append((a, (x0 + half + gap, y, half, bh)))
            else:
                out.append((a, (x0, y, half, bh)))
                out.append((b, (x0 + half + gap, y, half, bh)))
            y += bh
            prev_pad = True
            i += 2
            continue
        pad = pad_toggle_row(row) or getattr(row, "kind", "") in ("field", "action")
        if pad and prev_pad:
            y += float(PAD_TOGGLE_GAP)  # stacked named bars never touch
        elif i and getattr(row, "kind", "") in ("field", "action") and getattr(rows[i - 1], "kind", "") in ("choice", "note", "prompt", "passkey", "qr"):
            y += float(PAD_TOGGLE_GAP)
        prev_pad = pad
        if i == 0 and row.kind == "section" and list_style():
            # A page that opens with a section label: the label sits
            # header_content_gap + 16 under the subtitle (the label is the
            # group's top; 52 px at the default 36, as before the token).
            from capstan_ui import listskin as _S
            y -= float(_S.SECTION_TOP) - 16.0
        h = row_extent(row)
        # Last row of a list-style card: match the shade's bottom inset to the top.
        if list_style() and hanging_detail(row):
            nxt = rows[i + 1] if i + 1 < len(rows) else None
            if nxt is None or getattr(nxt, "kind", "") not in CARD_KINDS:
                h += list_card_tail_pad(row)
        rx = float(LEFT0) if (list_style() and form_action_row(row)) else float(LEFT)
        rw = float(INNER0) if (list_style() and form_action_row(row)) else float(INNER_W)
        out.append((row, (rx, y, rw, float(h))))
        y += h
        if row.kind == "section":
            y += 0.0 if list_style() else float(SECTION_CONTENT_GAP)
        i += 1
    return out


def rows_bottom(rows) -> float:  # noqa: ANN001
    """Y just under the last row, including help under a USB pad pair."""
    boxes = row_boxes(rows, scroll=0.0)
    if not boxes:
        return float(ROWS_TOP)
    # Reconstruct the un-scrolled end from the last box, adding USB-pair help
    # when the last two boxes share a y (side-by-side pads).
    if len(boxes) >= 2:
        (_a, ra), (b, rb) = boxes[-2], boxes[-1]
        if (
            abs(ra[1] - rb[1]) < 0.5
            and abs(ra[3] - rb[3]) < 0.5
            and getattr(_a, "id", "") == "usb-data"
            and getattr(b, "id", "") == "usb-dac"
            and pad_toggle_row(_a)
        ):
            return rb[1] + rb[3] + usb_pair_help_h(_a, b)
    _r, (_x, y, _w, h) = boxes[-1]
    return y + h


def max_scroll(rows) -> float:  # noqa: ANN001
    """How far a page can scroll before the last row sits on the clip."""
    if not rows:
        return 0.0
    return max(0.0, float(rows_bottom(rows)) - rows_clip_bottom())


def _clip_to_rows(rect) -> tuple[float, float, float, float] | None:  # noqa: ANN001
    x, y, w, h = rect
    top = float(ROWS_TOP)
    bot = rows_clip_bottom()
    y1 = max(float(y), top)
    y2 = min(float(y) + float(h), bot)
    if y2 <= y1:
        return None
    return (float(x), y1, float(w), y2 - y1)


def help_rect(rect, row=None) -> tuple[float, float, float, float]:  # noqa: ANN001
    x, y, _w, h = rect
    if row is not None and list_style():
        # list style: the '?' follows the label, like the Sound page
        from capstan_ui import listskin as S
        from capstan_ui.text import text_width
        from capstan_ui.typography import T

        lbl = S.sentence(row.label) if row.kind not in ("wifi-net", "bt-dev", "scan") else row.label
        cy = float(y) + float(h) / 2
        status = (getattr(row, "status", "") or "").strip()
        if row.kind == "toggle" and (status or (getattr(row, "detail", "") or "").strip()):
            # Centred on the label line, not on the whole row (a status sublabel or a
            # help line under the switch band makes the row taller than the label).
            band = usb_switch_band_h(row)
            if status:
                from capstan_ui.text import text_size

                lh = float(text_size("Ay", int(T.body))[1])
                cy = float(y) + (band - (lh + 4.0 + lh)) / 2 + lh / 2
            else:
                cy = float(y) + band / 2
        return (LEFT + text_width(lbl, int(T.body)) + 10.0, cy - 11.0, 22.0, 22.0)
    if row is not None and pad_toggle_row(row):
        return (x + 10, y + (h - HELP_ICON) / 2, float(HELP_ICON), float(HELP_ICON))
    return (help_x(), y + (h - HELP_ICON) / 2, float(HELP_ICON), float(HELP_ICON))


def toggle_rect(rect) -> tuple[float, float, float, float]:  # noqa: ANN001
    _x, y, _w, h = rect
    return (toggle_x(), y + (h - TOGGLE_H) / 2, float(TOGGLE_W), float(TOGGLE_H))


def slider_track(row, rect=None) -> tuple[float, float]:  # noqa: ANN001
    """(x, width) of the brightness line between the label and the gold %."""
    from capstan_ui.text import text_width
    from capstan_ui.typography import T

    x0 = LEFT + text_width(row.label[:1].upper() + row.label[1:], T.body) + 24   # the label is drawn in sentence case
    vw = text_width("100%", T.body, bold=True)
    return float(x0), float(value_right() - vw - 16 - x0)


def row_hits(rows, scroll: float = 0.0) -> list[tuple[str, tuple[float, float, float, float]]]:  # noqa: ANN001
    """First match wins. '?' always opens help; a row with a subpage opens
    it on any other tap; a toggle row flips on any other tap.

    Hits are clipped to the row viewport so a scrolled-off row is not
    tappable. In pad themes the '?' (and the '>' column on nav rows)
    get a wider hit strip of at least PAD_AFFORDANCE_HIT.
    """
    from capstan_ui.controls import PAD_AFFORDANCE_HIT, uses_pads

    hits: list[tuple[str, tuple[float, float, float, float]]] = []
    pads = uses_pads()
    min_aff = float(PAD_AFFORDANCE_HIT) if pads else 0.0
    for row, rect in row_boxes(rows, scroll=scroll):
        if row.kind in ("section", "value", "note", "scan", "intro", "gap", "meter"):
            continue
        if getattr(row, "disabled", False):
            continue
        rx, ry, rw, rh = rect
        if row.help:
            hx, _hy, hw, _hh = help_rect(rect, row)
            if pad_toggle_row(row):
                help_w = max(hw + 16, hx + hw + 8 - rx, min_aff)
                hit = (rx, ry, help_w, rh)
            else:
                gap_mid = (hx + hw + toggle_x()) / 2
                left = hx - HIT_PAD
                help_w = gap_mid - left
                if pads:
                    # Wider '?', but leave a gap before the value/toggle column.
                    help_w = max(help_w, min_aff)
                    help_w = min(help_w, toggle_x() - left - 8)
                hit = (left, ry, help_w, rh)
            clipped = _clip_to_rows(hit)
            if clipped:
                hits.append((f"help:{row.help}", clipped))
        if row.kind == "toggle":
            hit = _clip_to_rows(rect)
            if hit:
                hits.append((f"toggle:{row.id}", hit))
        elif row.kind in ("nav", "brand"):
            hit = _clip_to_rows((rx, ry, float(RIGHT) - rx, rh))
            if hit:
                hits.append((f"open:{row.target}", hit))
        elif row.kind == "choice":
            hit = _clip_to_rows(rect)
            if hit:
                hits.append((f"choice:{row.id}", hit))
        elif row.kind == "slider":
            sx, sw = slider_track(row)
            hit = _clip_to_rows((sx - HIT_PAD, ry, sw + 2 * HIT_PAD, rh))
            if hit:
                hits.append((f"slider:{row.id}", hit))
        elif row.kind in ("wifi-net", "bt-dev"):
            hit = _clip_to_rows((rx, ry, float(RIGHT) - rx, rh))
            if hit:
                hits.append((row.id, hit))
        elif row.kind == "field":
            frect = (float(LEFT0), ry, float(INNER0), rh) if list_style() else rect
            if row.id in ("wifi-psk", "bt-pin", "qobuz-password"):
                eye = _clip_to_rows(field_eye_rect(frect))
                if eye:
                    hits.append(({"wifi-psk": "wifi-eye", "bt-pin": "bt-eye"}.get(row.id, "qobuz-eye"), eye))
            hit = _clip_to_rows(frect)
            if hit:
                hits.append((f"field:{row.id}", hit))
        elif row.kind == "action":
            hit = _clip_to_rows(rect)
            if hit:
                hits.append((f"action:{row.id}", hit))
    return hits


def slider_pct_at(row, x: float) -> int:  # noqa: ANN001
    sx, sw = slider_track(row)
    if sw <= 0:
        return int(row.pct)
    return int(round(max(0.0, min(1.0, (x - sx) / sw)) * 100))


# --- help sheet ------------------------------------------------------------

SHEET_PAD = 28
# One design-system list row (100 px, as the player's help sheet): see capstan_player_ui.geometry_help.
CLOSE_H = PAD_LIST_ROW_H
BODY_GAP = 20


def close_label_y(close_top: float, label_h: float) -> float:
    """Top of the 'close' label, centred in the close bar."""
    return close_top + (CLOSE_H - label_h) / 2


def help_sheet_rect() -> tuple[float, float, float, float]:
    """Same box as the player's help sheet (capstan_player_ui.render_help)."""
    w = float(INNER_W)
    h = min(720.0, H * 0.62)
    return (float(LEFT), (H - h) / 2 - 20, w, h)


def help_hits() -> list[tuple[str, tuple[float, float, float, float]]]:
    x, y, w, h = help_sheet_rect()
    return [
        ("help-close", (x, y + h - CLOSE_H, w, float(CLOSE_H))),
        ("help-sheet", (x, y, w, h)),
        ("help-scrim", (0.0, 0.0, float(W), float(H))),
    ]



# --- country picker (search field + A–Z rail) --------------------------------
COUNTRY_FIELD_H = 72
COUNTRY_FIELD_GAP = 16
COUNTRY_CLEAR_W = 56
RAIL_HIT = 88  # 44 logical px at output scale 2
OSK_DESIGN_H = 416  # same strip capstan-osk / player-ui reserve
OSK_GAP = 12
COUNTRY_PINNED_IDS = ("country:auto", "country:00", "s-countries")
COUNTRY_PAGE = "wireless/wifi/country"


def osk_design_h(scale: float | None = None) -> float:
    """416 design-px capstan-osk strip. CAPSTAN_OSK_HEIGHT is logical px."""
    env = _config.get("CAPSTAN_OSK_HEIGHT")
    if env:
        try:
            s = scale if scale and scale > 0 else 0.5
            return float(env) / s
        except ValueError:
            pass
    return float(OSK_DESIGN_H)


def country_query(state) -> str:  # noqa: ANN001
    return (getattr(state, "search_query", "") or "").strip() if state is not None else ""


def country_rail_visible(state) -> bool:  # noqa: ANN001
    """The A–Z strip is hidden while a search query is active."""
    return not bool(country_query(state))


def country_focused(state) -> bool:  # noqa: ANN001
    return bool(state is not None and getattr(state, "search_focused", False))


def country_clip_bottom(state) -> float:  # noqa: ANN001
    bot = rows_clip_bottom()
    if country_focused(state):
        scale = getattr(state, "scale", None) if state is not None else None
        bot = min(bot, float(H) - osk_design_h(scale) - OSK_GAP)
    return float(bot)


def country_field_rect(state) -> tuple[float, float, float, float]:  # noqa: ANN001
    rail = country_rail_visible(state)
    w = float(INNER_W) - (RAIL_HIT + 8 if rail else 0)
    return (float(LEFT), float(ROWS_TOP), w, float(COUNTRY_FIELD_H))


def country_clear_rect(state) -> tuple[float, float, float, float] | None:  # noqa: ANN001
    if not country_query(state):
        return None
    x, y, w, h = country_field_rect(state)
    return (x + w - COUNTRY_CLEAR_W - 4, y, float(COUNTRY_CLEAR_W + 4), h)


def country_list_top() -> float:
    return float(ROWS_TOP) + COUNTRY_FIELD_H + COUNTRY_FIELD_GAP


def country_list_width(state) -> float:  # noqa: ANN001
    return float(INNER_W) - (RAIL_HIT + 8 if country_rail_visible(state) else 0)


def country_rail_rect(state) -> tuple[float, float, float, float] | None:  # noqa: ANN001
    """Right-edge A–Z column. Starts at the field so unfocused slots are ~44 px."""
    if not country_rail_visible(state):
        return None
    top = float(ROWS_TOP)
    bot = country_clip_bottom(state)
    return (float(RIGHT) - float(RAIL_HIT), top, float(RAIL_HIT), max(0.0, bot - top))


def country_letter_at(state, y: float) -> str:  # noqa: ANN001
    from .country_search import LETTERS

    rect = country_rail_rect(state)
    if rect is None:
        return ""
    _x, top, _w, h = rect
    if h <= 0:
        return ""
    step = h / len(LETTERS)
    i = int((float(y) - top) // step)
    return LETTERS[max(0, min(len(LETTERS) - 1, i))]


def country_letter_slot(state, letter: str) -> tuple[float, float, float, float] | None:  # noqa: ANN001
    """Visual slot for a letter, expanded to at least RAIL_HIT tall (may overlap)."""
    from .country_search import LETTERS

    rect = country_rail_rect(state)
    if rect is None:
        return None
    letter = (letter or "").upper()[:1]
    if letter not in LETTERS:
        return None
    x, top, w, h = rect
    step = h / len(LETTERS)
    cy = top + step * (LETTERS.index(letter) + 0.5)
    hit_h = max(step, float(RAIL_HIT))
    y = cy - hit_h / 2
    # keep the hit inside the rail column vertically as far as possible
    y = min(max(y, top), top + h - hit_h) if hit_h <= h else top
    return (x, y, w, hit_h if hit_h <= h else h)


def _row_advance(row, y: float, prev_pad: bool, width: float) -> tuple[tuple[float, float, float, float], float, bool]:  # noqa: ANN001
    """Place one row at y; return (rect, y after the row, pad flag)."""

    if row.kind == "section" and getattr(row, "id", "") == "s-packages":
        y += packages_lead_gap()
    pad = pad_toggle_row(row) or getattr(row, "kind", "") in ("field", "action")
    if pad and prev_pad:
        y += float(PAD_TOGGLE_GAP)
    h = row_extent(row)
    rect = (float(LEFT), float(y), float(width), float(h))
    y = float(y) + float(h)
    if row.kind == "section":
        y += float(SECTION_CONTENT_GAP)
    return rect, y, pad


def split_country_rows(rows, pin: bool):  # noqa: ANN001
    if not pin:
        return [], list(rows or [])
    pinned, rest = [], []
    for row in rows or []:
        if rest or row.id not in COUNTRY_PINNED_IDS:
            rest.append(row)
        else:
            pinned.append(row)
    return pinned, rest


def country_row_boxes(state, rows, scroll: float = 0.0):  # noqa: ANN001
    """(row, rect) for the country page: auto/world/section pinned when no query."""
    width = country_list_width(state)
    pinned, rest = split_country_rows(rows, country_rail_visible(state))
    out = []
    y = country_list_top()
    prev_pad = False
    for row in pinned:
        rect, y, prev_pad = _row_advance(row, y, prev_pad, width)
        out.append((row, rect))
    scroll_top = y
    y = scroll_top - float(scroll or 0.0)
    prev_pad = False
    for row in rest:
        rect, y, prev_pad = _row_advance(row, y, prev_pad, width)
        out.append((row, rect))
    return out, scroll_top


def country_pinned_bottom(state, rows) -> float:  # noqa: ANN001
    boxes, scroll_top = country_row_boxes(state, rows, scroll=0.0)
    return float(scroll_top)


def country_max_scroll(state, rows) -> float:  # noqa: ANN001
    pinned, rest = split_country_rows(rows, country_rail_visible(state))
    if not rest:
        return 0.0
    boxes, scroll_top = country_row_boxes(state, rows, scroll=0.0)
    if not boxes:
        return 0.0
    last = boxes[-1][1]
    bottom = last[1] + last[3]
    return max(0.0, float(bottom) - country_clip_bottom(state))


def country_clip_row(state, rows, rect, *, pinned: bool) -> tuple[float, float, float, float] | None:  # noqa: ANN001
    x, y, w, h = rect
    if pinned:
        top = country_list_top()
        bot = country_pinned_bottom(state, rows)
    else:
        top = country_pinned_bottom(state, rows)
        bot = country_clip_bottom(state)
    y1 = max(float(y), float(top))
    y2 = min(float(y) + float(h), float(bot))
    if y2 <= y1:
        return None
    return (float(x), y1, float(w), y2 - y1)


def country_hits(state, rows, scroll: float = 0.0):  # noqa: ANN001
    """Search field, optional clear, A–Z rail, then visible rows."""
    hits: list[tuple[str, tuple[float, float, float, float]]] = []
    hits.append(("search-field", country_field_rect(state)))
    clear = country_clear_rect(state)
    if clear is not None:
        hits.append(("search-clear", clear))
    rail = country_rail_rect(state)
    if rail is not None:
        hits.append(("rail", rail))
    pin = country_rail_visible(state)
    pinned_ids = {r.id for r in split_country_rows(rows, pin)[0]}
    boxes, _st = country_row_boxes(state, rows, scroll=scroll)
    for row, rect in boxes:
        is_pin = row.id in pinned_ids
        clipped = country_clip_row(state, rows, rect, pinned=is_pin)
        if clipped is None:
            continue
        if row.kind in ("section", "value", "note", "scan", "intro", "gap", "meter"):
            continue
        rx, ry, rw, rh = clipped
        if row.kind == "choice":
            hits.append((f"choice:{row.id}", clipped))
        elif row.kind in ("nav", "brand"):
            hits.append((f"open:{row.target}", (rx, ry, float(RIGHT) - rx, rh)))
        elif row.kind == "toggle":
            hits.append((f"toggle:{row.id}", clipped))
    return hits


def _focus_of(themes) -> int:  # noqa: ANN001
    for i, t in enumerate(themes):
        if t.current:
            return i
    return 0


def page_hits(page: str, rows, themes, *, back: bool, help_open: bool = False,  # noqa: ANN001
              scroll: float = 0.0, state=None):
    if help_open:
        return help_hits()
    hits = []  # no header W, so no invisible home target (home bar goes home)
    if back:
        if list_style():
            hits.append(("back", (float(LEFT0) - 12.0, 8.0, 240.0, 112.0)))
        else:
            hits.append(("back", theme_page_back_hit(title_for(page, state)) if page == "theme" else back_hit(title_for(page, state))))
    if page == "theme":
        geo = theme_geometry(themes, state.theme_index() if hasattr(state, "theme_index") else _focus_of(themes))
        for tid, _i, (x, y, w, h) in geo["cards"]:
            hits.append((f"theme:{tid}", (x, y, w, h + geo["name_h"] + 14)))
        if geo["options"] is not None:
            hits.append(("theme-options", geo["options"]))
        if geo["apply"] is not None:
            hits.append(("theme-apply", geo["apply"]))
    elif page == THEME_OPTIONS_PAGE_ID:
        hits.extend(row_hits(rows, scroll=scroll))
        if themes and state is not None and hasattr(state, "theme_index"):
            rect = theme_apply_rect(themes, state.theme_index())
            if rect is not None:
                hits.append(("theme-apply", rect))
    elif page == WALLPAPER_PAGE_ID:
        if state is not None:
            hits.extend(wallpaper_hits(state))
    elif page == COUNTRY_PAGE and state is not None:
        hits.extend(country_hits(state, rows, scroll=scroll))
    else:
        hits.extend(row_hits(rows, scroll=scroll))
    return hits


def hit_regions(themes: list[ThemeRecord]) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Theme page hits (kept for old callers): W logo and the cards."""
    return page_hits("theme", [], themes, back=False)


def hit_at(themes: list[ThemeRecord], x: float, y: float, *, page: str = "theme", rows=None,  # noqa: ANN001
           back: bool = False, help_open: bool = False, scroll: float = 0.0, state=None) -> str | None:
    for rid, rect in page_hits(page, rows or [], themes, back=back, help_open=help_open,
                               scroll=scroll, state=state):
        if rect_contains(rect, x, y):
            return rid
    return None


__all__ = (
    "W",
    "H",
    "PANEL",
    "LEFT",
    "RIGHT",
    "INNER_W",
    "TITLE_Y",
    "W_SIZE",
    "EDGE_BAND",
    "PAGES",
    "DEFAULT_PAGE",
    "HOME_INDICATOR",
    "HOME_INDICATOR_H",
    "HOME_INDICATOR_MARGIN",
    "HOME_INDICATOR_W",
    "normalize_page",
    "rect_contains",
    "in_edge_band",
    "theme_card_rects",
    "hit_regions",
    "hit_at",
    "ROWS_TOP",
    "ROW_H",
    "SECTION_H",
    "PAD_SECTION_H",
    "QS_PAD_GAP",
    "footer_h",
    "usb_help_gap",
    "usb_text_blocks",
    "usb_help_lead",
    "usb_pair_pad_h",
    "usb_switch_band_h",
    "usb_title_lead",
    "CARD_KINDS",
    "detail_h",
    "hanging_detail",
    "list_row_text_inset",
    "list_card_tail_pad",
    "row_h",
    "section_h",
    "note_h",
    "packages_lead_gap",
    "rows_clip_bottom",
    "max_scroll",
    "row_boxes",
    "row_hits",
    "page_hits",
    "help_sheet_rect",
    "help_hits",
    "slider_pct_at",
)
