"""Geometry of the full-screen player in 720x1280 design px, and hit regions.

The window scales design px to logical px (sway at output scale 2 on the
AM2 gives 360x640 logical, factor 0.5; Hyprland 1.6 gave 450x800, 0.625;
CAPSTAN_UI_SCALE overrides). Drawing and
hit-testing share these numbers so a tap lands where the thing is drawn.
"""
from __future__ import annotations

from typing import Any, Callable

from .pages import (
    OVERLAY_NEW_PLAYLIST,
    OVERLAY_PLAYLISTS,
    OVERLAY_PLUS,
    active_pages,
    PLUS_ITEMS,
    SCREEN_PLAYER,
    SCREEN_QUEUE,
)

from capstan_ui.style import APP_W_SIZE, BORDER, MARGIN, _m, app_w_y
from capstan_ui.typography import PAGE_CONTENT_DY

from capstan_ui.style import SCREEN_H as H, SCREEN_W as W  # noqa: F401 — rebound in _retheme
from capstan_ui import config as _config

def _sync_display_size() -> None:
    global W, H
    from capstan_ui import style
    W, H = style.SCREEN_W, style.SCREEN_H

_sync_display_size()
PANEL = (MARGIN, MARGIN, W - 2 * MARGIN, H - 2 * MARGIN)
PANEL_BORDER = BORDER  # thin solid line (theme token)
LEFT = MARGIN + _m("panel_pad")
RIGHT = W - LEFT
INNER_W = RIGHT - LEFT
from capstan_ui.listskin import PAGE_TITLE_Y as _PAGE_TITLE_Y  # noqa: E402  one top inset for player + settings

TITLE_Y = int(_PAGE_TITLE_Y)
TITLE_SIZE = 26
W_SIZE = APP_W_SIZE  # shared with the other app: set in capstan_ui.style
W_HIT_SIZE = 48  # generous go-home target; extends toward the bezel, not into search
ROW_Y = TITLE_Y + PAGE_CONTENT_DY
ROW_H = 34
ROW_SIZE = 22
ROW_KEY_W = 130
ICON = 30
HEART = (566, ROW_Y - 6, 48, 46)
PLUS = (624, ROW_Y - 6, 48, 46)
BOX_PAD = 22
DOT_GAP = 30
DOT_R = 6
TIME_SIZE = 20
PLAY_R = 46
PREV_X, PLAY_X, NEXT_X = 210, 360, 510

# iOS-style home indicator: owned by capstan-shell so apps share one capsule.
from capstan_shell.indicator import (  # noqa: E402
    HOME_INDICATOR,
)

# 4-tab dock above the home indicator and above the 28 px system edge
# band (taps in the band are fine; the dock stays out of it so a GoHome
# swipe is not a tab swipe). Height follows the icon (and, in style B,
# the body label) plus theme padding: the bottom gap is the previous
# 45 px typographic pad; the top gap is 8 px tighter (space_s) so the
# icons sit closer to the divider / mini-player.
EDGE_BAND = 28
DOCK_TABS = ("player", "sound", "search", "library")
# "B" (p5 default): icon above a body-20 lowercase label; active icon+label gold, no pill.
# "A": icons only, active gold, no pill.
DOCK_STYLE = "B"
DOCK_ICON = 52
DOCK_H = 56
DOCK_GAP = 8
DOCK_BOTTOM = min(HOME_INDICATOR[1] - DOCK_GAP, H - EDGE_BAND)
DOCK = (0.0, float(DOCK_BOTTOM - DOCK_H), float(W), float(DOCK_H))
DOCK_VISUAL_BOTTOM = float(HOME_INDICATOR[1])
PANEL = (MARGIN, MARGIN, W - 2 * MARGIN, DOCK[1] - MARGIN)

# Mini-player sits above the dock on non-player tabs.
MINI_H = 128
MINI_GAP = 16
MINI = (LEFT, DOCK[1] - MINI_GAP - MINI_H, INNER_W, MINI_H)

# Player status strip above the dock (no mini on the player tab). It no
# longer carries an "up next" line (swipe up anywhere on the player, or
# the Up key, opens the queue); it only shows transient toasts and the
# read-only "muted" message, so it is one body line tall plus padding.
# The UPNEXT_* names are kept for the gesture tests and callers.
UPNEXT_HIT_H = 40
UPNEXT_HIT = (LEFT, DOCK[1] - 8 - UPNEXT_HIT_H, INNER_W, UPNEXT_HIT_H)
UPNEXT_Y = UPNEXT_HIT[1] + 6
# Standard stack gaps, restored after the p5 28 px trim crowded the
# cover against the dots and the dots against the seek line. The cover
# is then a square fitted into the space that remains, not a full-width
# rectangle stretched to fill it.
TRANSPORT_GAP = 62          # play centre to status-strip top: PLAY_R + space_m
SEEK_TO_TRANSPORT = 76
DOTS_TO_SEEK = 46
# Info block: artist, album, track, quality, format (no DSP line on the
# player page). The cover band starts below the last of these lines (a
# body line's logical height) plus space_m, so nothing sits under the
# cover. Recomputed on retheme (type size and title spacing move it).
INFO_LINES = 5
COVER_BAND_TOP = 290        # placeholder; set by _apply_player_stack()
TRANSPORT_Y = UPNEXT_HIT[1] - TRANSPORT_GAP
SEEK_Y = TRANSPORT_Y - SEEK_TO_TRANSPORT
TIME_Y = SEEK_Y + 14
SEEK_HIT = (LEFT - 12, SEEK_Y - 26, INNER_W + 24, 52)
DOTS_Y = SEEK_Y - DOTS_TO_SEEK
BOX_Y = COVER_BAND_TOP
BOX_H = 0.0
BOX = (LEFT, BOX_Y, INNER_W, BOX_H)

QUEUE_TOP = TITLE_Y + PAGE_CONTENT_DY
QUEUE_BOTTOM = DOCK[1] - 8
QUEUE_ROW_H = 78

# capstan-osk (wvkbd) strip: 416 panel px (= design px) tall, whatever the
# compositor scale: capstan-osk derives its logical height from it (208
# logical at sway scale 2, 260 at Hyprland 1.6). CAPSTAN_OSK_HEIGHT, when
# set, is the logical height and is converted with the UI scale.
OSK_DESIGN_H = 416
OSK_LOGICAL_H = 260  # the old Hyprland figure (416 x 0.625), kept for callers
DEVICE_UI_SCALE = 0.5  # sway, output scale 2 (360x640 logical)


def osk_design_h(scale: float | None = None) -> float:
    env = _config.get("CAPSTAN_OSK_HEIGHT")
    if env:
        try:
            return float(env) / (scale or DEVICE_UI_SCALE)
        except ValueError:
            pass
    return float(OSK_DESIGN_H)


SHEET_ROW_H = 72
SHEET_HEAD_H = 92
KEY_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "^zxcvbnm<")
KEY_H = 66
KEY_GAP = 6
MAX_PICKER_ROWS = 9
# New-playlist sheet, offsets from the sheet top.
NEW_FIELD_Y = 56
NEW_FIELD_H = 76
NEW_BUTTONS_Y = NEW_FIELD_Y + NEW_FIELD_H + 20
NEW_BUTTON_H = 72
NEW_KEYS_TOP = NEW_BUTTONS_Y + NEW_BUTTON_H + 24


def rect_contains(r: tuple[float, float, float, float], x: float, y: float) -> bool:
    rx, ry, rw, rh = r
    return rx <= x <= rx + rw and ry <= y <= ry + rh


def dot_centers(nav=None) -> list[tuple[float, float]]:  # noqa: ANN001
    n = len(active_pages(nav))
    x0 = W / 2 - DOT_GAP * (n - 1) / 2
    return [(x0 + i * DOT_GAP, DOTS_Y) for i in range(n)]


def sheet_rect(overlay: str, n_playlists: int = 0) -> tuple[float, float, float, float]:
    if overlay == OVERLAY_PLUS:
        h = SHEET_HEAD_H + SHEET_ROW_H * len(PLUS_ITEMS) + 24
    elif overlay == OVERLAY_PLAYLISTS:
        rows = 1 + min(n_playlists, MAX_PICKER_ROWS)
        h = SHEET_HEAD_H + SHEET_ROW_H * rows + 24
    elif overlay == OVERLAY_NEW_PLAYLIST:
        h = NEW_KEYS_TOP + len(KEY_ROWS) * (KEY_H + KEY_GAP) + KEY_H + 24
    else:
        return (0, 0, 0, 0)
    x, y, w, hh = PANEL
    return (x, y + hh - h, w, h)


def keyboard_keys(sheet: tuple[float, float, float, float]) -> list[tuple[str, tuple[float, float, float, float]]]:
    """(key, rect) for the on-screen keyboard. '^' shift, '<' backspace, ' ' space."""
    sx, sy, sw, sh = sheet
    top = sy + NEW_KEYS_TOP
    out = []
    cols = 10
    kw = (INNER_W - KEY_GAP * (cols - 1)) / cols
    for r, row in enumerate(KEY_ROWS):
        y = top + r * (KEY_H + KEY_GAP)
        total = len(row) * kw + (len(row) - 1) * KEY_GAP
        x0 = LEFT + (INNER_W - total) / 2
        for i, ch in enumerate(row):
            out.append((ch, (x0 + i * (kw + KEY_GAP), y, kw, KEY_H)))
    y = top + len(KEY_ROWS) * (KEY_H + KEY_GAP)
    out.append((" ", (LEFT + kw + KEY_GAP, y, INNER_W - 2 * (kw + KEY_GAP), KEY_H)))
    return out


# No brand mark in the top-right header of the player-ui full pages (every
# theme). The emblem and every other use (splash, home tiles,
# settings, lock) are unchanged. The header tap target ("home-w") goes with it.
HEADER_W = False


def w_ink_left() -> float:
    """Left edge of the header W's ink (design px)."""
    from capstan_ui.style import w_ink

    return RIGHT - W_SIZE + w_ink(W_SIZE)[0]


def w_hit(left_ink: float | None = None) -> tuple[float, float, float, float]:
    """48 design-px go-home target on the W logo, extending toward the bezel.

    With `left_ink` (the right edge of the ink of a tappable neighbour to the
    left: search, a header toggle) the target starts at the midpoint of the
    ink gap, so the two targets meet there and never overlap."""
    x = RIGHT - W_SIZE
    y = app_w_y(TITLE_Y, W_SIZE) + W_SIZE / 2 - W_HIT_SIZE / 2
    r = (float(x), y, float(W_HIT_SIZE), float(W_HIT_SIZE))
    if left_ink is None:
        return r
    from capstan_ui.header import clip_left, ink_gap_mid

    return clip_left(r, ink_gap_mid(left_ink, w_ink_left()))



def dock_tab_rects() -> list[tuple[str, tuple[float, float, float, float]]]:
    """(tab id, rect) for the four dock tabs, left to right."""
    x, y, w, h = DOCK
    tw = w / len(DOCK_TABS)
    return [(name, (x + i * tw, y, tw, h)) for i, name in enumerate(DOCK_TABS)]


def dock_tab_at(x: float, y: float | None = None) -> str | None:
    """Tab under a design-px point, or None if outside the dock."""
    if y is not None and not rect_contains(DOCK, x, y):
        return None
    if y is None and not (DOCK[0] <= x <= DOCK[0] + DOCK[2]):
        return None
    for name, r in dock_tab_rects():
        if y is None:
            if r[0] <= x <= r[0] + r[2]:
                return name
        elif rect_contains(r, x, y):
            return name
    return None


def in_dock(x: float, y: float) -> bool:
    return rect_contains(DOCK, x, y)


def hit_regions(st: Any) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Tappable regions for the current screen/overlay, topmost first."""
    nav = st.nav
    out: list[tuple[str, tuple[float, float, float, float]]] = [("home-w", w_hit())] if HEADER_W else []
    if dock_visible(st):
        for name, r in dock_tab_rects():
            out.append((f"dock:{name}", r))
    if player_full_screen(st) and not nav.overlay:
        out.append(("player-down", PLAYER_DOWN))
    if nav.screen == SCREEN_QUEUE:
        tracks = (st.queue or {}).get("tracks") or ()
        clear_w = 112.0 if tracks else 0.0
        clear_right = float(RIGHT - W_SIZE - 12.0) if HEADER_W else float(RIGHT)
        if clear_w:
            out.append(("queue-clear", (clear_right - clear_w, 20, clear_w, 64)))
        out.append(("queue-close", (LEFT, 20, max(120.0, clear_right - clear_w - LEFT - 12.0), 64)))
        return out
    if nav.overlay:
        sheet = sheet_rect(nav.overlay, len(st.playlists))
        sx, sy, sw, sh = sheet
        rows_top = sy + SHEET_HEAD_H
        if nav.overlay == OVERLAY_PLUS:
            for i, (iid, _label) in enumerate(PLUS_ITEMS):
                out.append((f"plus:{iid}", (sx, rows_top + i * SHEET_ROW_H, sw, SHEET_ROW_H)))
        elif nav.overlay == OVERLAY_PLAYLISTS:
            out.append(("picker:new", (sx, rows_top, sw, SHEET_ROW_H)))
            for i, name in enumerate(st.playlists[:MAX_PICKER_ROWS]):
                out.append((f"picker:{name}", (sx, rows_top + (i + 1) * SHEET_ROW_H, sw, SHEET_ROW_H)))
        elif nav.overlay == OVERLAY_NEW_PLAYLIST:
            by = sy + NEW_BUTTONS_Y
            half = (INNER_W - 16) / 2
            out.append(("new:create", (LEFT, by, half, NEW_BUTTON_H)))
            out.append(("new:cancel", (LEFT + half + 16, by, half, NEW_BUTTON_H)))
            for ch, r in keyboard_keys(sheet):
                out.append((f"key:{ch}", r))
        out.append(("sheet", sheet))
        out.append(("overlay-dismiss", (0, 0, W, sy)))
        return out
    out.append(("heart", HEART))
    out.append(("plus", PLUS))
    shown = active_pages(st.nav)
    for i, (cx, cy) in enumerate(dot_centers(st.nav)):
        out.append((f"page:{shown[i]}", (cx - DOT_GAP / 2, cy - 22, DOT_GAP, 44)))
    out.append(("seek", SEEK_HIT))
    out.append(("prev", (PREV_X - 50, TRANSPORT_Y - 50, 100, 100)))
    out.append(("playpause", (PLAY_X - 56, TRANSPORT_Y - 56, 112, 112)))
    out.append(("next", (NEXT_X - 50, TRANSPORT_Y - 50, 100, 100)))
    out.append(("box", BOX))
    return out


def hit(st: Any, x: float, y: float) -> str | None:
    for rid, r in hit_regions(st):
        if rect_contains(r, x, y):
            return rid
    return None


def queue_row_top(i: int, current: int, scroll: float) -> float:
    """Top y of queue row i. scroll=0 puts the current track at the top."""
    return QUEUE_TOP + (i - max(0, current)) * QUEUE_ROW_H + scroll


def queue_index_at(y: float, current: int, scroll: float, n: int) -> int | None:
    if y < QUEUE_TOP or y > QUEUE_BOTTOM:
        return None
    i = int((y - QUEUE_TOP - scroll) // QUEUE_ROW_H) + max(0, current)
    return i if 0 <= i < n else None


def queue_scroll_range(current: int, n: int) -> tuple[float, float]:
    """(min, max) scroll. Max reveals all played tracks; min shows the last rows."""
    cur = max(0, current)
    visible = int((QUEUE_BOTTOM - QUEUE_TOP) // QUEUE_ROW_H)
    hi = cur * QUEUE_ROW_H
    remaining = n - cur
    lo = -max(0, remaining - visible) * QUEUE_ROW_H
    return (float(lo), float(hi))


def tab_labels_ink_union() -> tuple[float, float, float]:
    """Union ink of every dock tab at body, regular and bold: (ink_y, ink_h, logical_h)."""
    from capstan_ui.text import text_ink, text_size
    from capstan_ui.typography import T

    from .case import ui

    top, bottom, logical = 1e9, 0.0, 0.0
    for name in map(ui, DOCK_TABS):   # the labels as drawn (sentence case in modern)
        for bold in (False, True):
            _x, iy, _w, ih = text_ink(name, T.body, bold=bold)
            top = min(top, iy)
            bottom = max(bottom, iy + ih)
            logical = max(logical, text_size(name, T.body, bold=bold)[1])
    if top > bottom:
        top, bottom = 0.0, logical or float(T.body)
    return float(top), float(bottom - top), float(logical)


def dock_spacing_box() -> tuple[float, float]:
    """Typographic bar: just below the top divider, down to the screen edge.

    The home-indicator swipe line is ignored for spacing (treated as not
    there). It is still drawn in its usual place and may overlap the lower gap.
    """
    from capstan_ui.style import BORDER_THIN

    return float(DOCK[1] + BORDER_THIN), float(DOCK_VISUAL_BOTTOM)


def dock_pads() -> tuple[float, float]:
    """(top, bottom) pads in design px: bottom keeps the 45 px typographic
    gap to the screen edge; top is (bottom - space_s) x 0.6, ~22 px
    (was ~37: a little over a third less air above the icons)."""
    from capstan_ui.style import SPACE_L, SPACE_S

    bottom = float(SPACE_L) + (float(H) - float(HOME_INDICATOR[1]))
    top = round((bottom - float(SPACE_S)) * 0.6)
    return float(top), float(bottom)


def dock_content_height() -> float:
    """Icon cluster height, plus the body label and gap when style is B."""
    from capstan_ui.style import SPACE_S

    if DOCK_STYLE == "B":
        _y, ink_h, _log = tab_labels_ink_union()
        return float(DOCK_ICON) + float(SPACE_S) + float(ink_h)
    return float(DOCK_ICON)


def dock_ink_band() -> tuple[float, float]:
    """Absolute y of the icon (and label, in B) cluster (top, bottom exclusive)."""
    box_top, _box_bottom = dock_spacing_box()
    pad_top, _pad_bottom = dock_pads()
    top = box_top + pad_top
    return float(top), float(top + dock_content_height())


def dock_label_spacing() -> tuple[float, float]:
    """(divider-bottom to ink-top, ink-bottom to screen edge) in design px."""
    box_top, box_bottom = dock_spacing_box()
    ink_top, ink_bottom = dock_ink_band()
    return float(ink_top - box_top), float(box_bottom - ink_bottom)


def set_dock_style(name: str) -> None:
    """Switch the live dock between 'A' and 'B' and rebuild derived geometry."""
    global DOCK_STYLE
    key = str(name).strip().upper()
    if key not in ("A", "B"):
        raise ValueError(f"unknown dock style {name!r}")
    DOCK_STYLE = key
    _apply_dock_geometry()
    for hook in list(_DOCK_STYLE_HOOKS.values()):
        try:
            hook()
        except Exception:
            pass


# Modules with geometry derived from the dock register here (dock, then the
# library metrics), so layout does not import the modules built on it.
_DOCK_STYLE_HOOKS: dict[str, Callable[[], None]] = {"dock": lambda: None, "geometry_library": lambda: None, "render_library": lambda: None}


def on_dock_style_change(name: str, hook: Callable[[], None]) -> None:
    """Run hook() after set_dock_style() rebuilds the dock geometry. Hooks run in
    the order dock, geometry_library, render_library, then any other name."""
    _DOCK_STYLE_HOOKS[name] = hook



def body_line_h() -> float:
    """Logical height of one body line (design px)."""
    try:
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        return max(float(text_size("Ag", T.body)[1]), float(T.body))
    except Exception:
        return float(ROW_H)


def info_row_h() -> float:
    """Player metadata line step. Grows with body; never shrinks below 34."""
    return max(34.0, body_line_h() + 8.0)


def mini_player_h() -> float:
    """Mini-player card height: title, album line, and time bar plus insets."""
    try:
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        inset = 10.0
        title_h = max(float(text_size("Ag", T.title, bold=True)[1]), float(T.title))
        needed = inset + 6 + title_h + 8 + body_line_h() + 16 + 24
        return float(max(128, int(round(needed))))
    except Exception:
        return 128.0


def queue_row_metrics() -> tuple[float, float, float]:
    """(height, title_dy, subtitle_dy) for an up-next row."""
    line = body_line_h()
    title_dy = 12.0
    sub_dy = title_dy + line + 8.0
    h = max(78.0, sub_dy + line + 12.0)
    return float(h), float(title_dy), float(sub_dy)


def sheet_row_h() -> float:
    """Plus / playlist-picker row height, grown from title ink if needed."""
    try:
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        line = max(float(text_size("Ag", T.title, bold=True)[1]), float(T.title), body_line_h())
        return float(max(72.0, line + 28.0))
    except Exception:
        return 72.0


def info_bottom() -> float:
    """Bottom (design px) of the last info line on the player (five rows)."""
    try:
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        line_h = max(float(text_size("format Ag", T.body)[1]), float(T.body))
    except Exception:
        line_h = float(ROW_H)
    return float(ROW_Y + (INFO_LINES - 1) * ROW_H) + line_h


# Stage player ([look] player = "stage"): one gold format line at ROW_Y,
# the cover, then centred title / artist / album. Set by _apply_player_stack.
STAGE = False
STAGE_TEXT_Y = 0.0
STAGE_TEXT_H = 0.0


def stage_line_heights() -> tuple[float, float, float]:
    """(format line, title line, body line) heights for the stage player."""
    try:
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        fmt = max(float(text_size("FLAC Ag", T.body)[1]), float(T.body))
        from capstan_ui import look

        tsz = look.stage_title_size() if _stage_player() else T.title
        title = max(float(text_size("Ag", tsz)[1]), float(tsz))
        body = max(float(text_size("Ag", T.body)[1]), float(T.body))
    except Exception:
        fmt, title, body = 22.0, 40.0, 34.0
    return fmt, title, body


def stage_text_h() -> float:
    """Title + artist + album block under the stage cover (with its gaps)."""
    _fmt, title, body = stage_line_heights()
    ga, gb = _stage_line_gap()
    return title + 6.0 + ga + body + 2.0 + gb + body


def _stage_line_gap() -> tuple[float, float]:
    try:
        from capstan_ui import look

        return look.stage_line_gap() if _stage_player() else (0.0, 0.0)
    except Exception:
        return 0.0, 0.0


def _stage_player() -> bool:
    try:
        from capstan_ui import look

        return look.stage_player()
    except Exception:
        return False


def _apply_player_stack() -> None:
    """Restore standard gaps, then size a square centred cover in the leftover space."""
    global TRANSPORT_Y, SEEK_Y, TIME_Y, SEEK_HIT, DOTS_Y, BOX_Y, BOX_H, BOX, COVER_BAND_TOP
    global STAGE, STAGE_TEXT_Y, STAGE_TEXT_H
    from capstan_ui.style import SPACE_M

    TRANSPORT_Y = UPNEXT_HIT[1] - TRANSPORT_GAP
    SEEK_Y = TRANSPORT_Y - SEEK_TO_TRANSPORT
    TIME_Y = SEEK_Y + 14
    SEEK_HIT = (LEFT - 12, SEEK_Y - 26, INNER_W + 24, 52)
    DOTS_Y = SEEK_Y - DOTS_TO_SEEK
    STAGE = _stage_player()
    if STAGE:
        # Format line, cover (as wide as fits), then the text block; the
        # dots, seek line and transport stay where every theme has them.
        fmt_h = stage_line_heights()[0]
        gap = float(SPACE_M)
        COVER_BAND_TOP = float(ROW_Y) + fmt_h + gap + 4.0
        STAGE_TEXT_H = stage_text_h()
        avail_h = float(DOTS_Y) - 22.0 - gap - STAGE_TEXT_H - gap - float(COVER_BAND_TOP)
        side = max(0.0, min(float(INNER_W), avail_h))
        # A full-width cover with room to spare (the full-screen player):
        # split the spare height above and below the cover + title block.
        BOX_Y = float(COVER_BAND_TOP) + max(0.0, avail_h - side) / 2.0
        BOX_H = side
        BOX = (float(LEFT) + (float(INNER_W) - side) / 2.0, BOX_Y, side, side)
        STAGE_TEXT_Y = BOX_Y + side + gap + 4.0
        return
    STAGE_TEXT_Y = 0.0
    STAGE_TEXT_H = 0.0
    COVER_BAND_TOP = info_bottom() + float(SPACE_M)
    gap = float(SPACE_M)
    avail_h = float(DOTS_Y) - gap - float(COVER_BAND_TOP)
    side = max(0.0, min(float(INNER_W), avail_h))
    box_x = float(LEFT) + (float(INNER_W) - side) / 2.0
    box_y = float(COVER_BAND_TOP)
    if avail_h > side:
        box_y = float(COVER_BAND_TOP) + (avail_h - side) / 2.0
    BOX_Y = box_y
    BOX_H = side
    BOX = (box_x, box_y, side, side)


# Full-screen player (the layout template's player_navbar = false, every theme): the
# now-playing view hides the dock and its stack runs down to just above the
# home indicator. Swiping down on it (from below PLAYER_PULL_TOP, so the
# shell's quick-settings pull-down keeps the top strip) or tapping the
# chevron at PLAYER_DOWN opens the playing album's page, where the dock and
# the mini bar are back.
PLAYER_NAVBAR = True
PLAYER_BOTTOM = 0.0          # bottom of the player stack (design px); set below
PLAYER_PULL_TOP = 60.0       # capstan_shell.statusbar.BAR_H: quick-settings pull zone
PLAYER_DOWN = (0.0, 0.0, 0.0, 0.0)   # chevron hit target (full-screen player only)
PLAYER_DOWN_ICON = 32.0
MINI_MARGIN = 0.0            # [capstan] mini_margin: side margin of the mini bar (0 = LEFT)


def theme_player_navbar() -> bool:
    """Whether the player keeps the bottom nav bar: the layout template's
    (capstan_ui.template.PLAYER_NAVBAR, False) for every theme since 0.8.0;
    [layout] player_navbar is not read."""
    from capstan_ui import template

    return bool(template.PLAYER_NAVBAR)


def theme_mini_margin() -> float:
    """Side margin of the mini-player bar (design px): fixed by the Capstan
    layout template (8 px each side, near full-width) for every theme."""
    from capstan_ui import template

    return float(template.MINI_MARGIN)


def mini_gap(default: float) -> float:
    """Gap between page content and the mini bar: mini_margin when the theme
    sets one (equal on all four sides), else the page's own default."""
    return float(MINI_MARGIN) if MINI_MARGIN > 0 else float(default)


def _pull_top() -> float:
    try:
        from capstan_shell.statusbar import BAR_H
        from capstan_ui.edges import SHADE_ZONE_PX

        return float(max(EDGE_BAND, BAR_H, SHADE_ZONE_PX))
    except Exception:
        return 60.0


def dock_visible(st: Any) -> bool:
    """Whether the bottom dock is drawn and tappable for this state."""
    nav = st.nav
    if nav.overlay:
        return False
    return not (nav.screen == SCREEN_PLAYER and not PLAYER_NAVBAR)


def player_full_screen(st: Any) -> bool:
    """The now-playing view without the dock (the theme asked for it)."""
    nav = st.nav
    return nav.screen == SCREEN_PLAYER and not PLAYER_NAVBAR


def _apply_mini_and_player_bottom() -> None:
    """Mini bar above the dock and the bottom of the player stack."""
    global MINI, MINI_MARGIN, MINI_GAP, UPNEXT_HIT, UPNEXT_Y, PLAYER_NAVBAR, PLAYER_BOTTOM
    global PLAYER_PULL_TOP, PLAYER_DOWN
    from capstan_ui.style import SPACE_S
    from capstan_ui.style import app_w_y as _w_y

    MINI_MARGIN = theme_mini_margin()
    # With a mini_margin the bar floats with the same gap on all four sides:
    # left, right, above the dock and below the page content.
    MINI_GAP = int(MINI_MARGIN) if MINI_MARGIN > 0 else 16
    if MINI_MARGIN > 0:
        MINI = (MINI_MARGIN, DOCK[1] - MINI_GAP - MINI_H, float(W) - 2 * MINI_MARGIN, MINI_H)
    else:
        MINI = (LEFT, DOCK[1] - MINI_GAP - MINI_H, INNER_W, MINI_H)
    PLAYER_NAVBAR = theme_player_navbar()
    if PLAYER_NAVBAR:
        PLAYER_BOTTOM = float(DOCK[1])
    else:
        PLAYER_BOTTOM = float(min(H - EDGE_BAND, HOME_INDICATOR[1] - SPACE_S))
    UPNEXT_HIT = (LEFT, PLAYER_BOTTOM - 8 - UPNEXT_HIT_H, INNER_W, UPNEXT_HIT_H)
    UPNEXT_Y = UPNEXT_HIT[1] + 6
    PLAYER_PULL_TOP = _pull_top()
    # Chevron on the left of the header row (level with the W), with a
    # generous target; taps in the system edge band are fine.
    cy = _w_y(TITLE_Y, W_SIZE) + W_SIZE / 2
    PLAYER_DOWN = (float(LEFT) - 20.0, float(cy) - 36.0, 96.0, 72.0)


def _apply_dock_geometry() -> None:
    """Size the dock from icon (and label) ink plus top/bottom pads; shift content above."""
    global DOCK, DOCK_H, DOCK_GAP, DOCK_BOTTOM, DOCK_VISUAL_BOTTOM
    global PANEL, PANEL_BORDER, MINI_H, UPNEXT_HIT_H
    global TRANSPORT_Y, SEEK_Y, TIME_Y, SEEK_HIT, DOTS_Y, BOX_Y, BOX_H, BOX, QUEUE_BOTTOM
    global ROW_H, QUEUE_ROW_H, SHEET_ROW_H
    from capstan_ui.style import BORDER, BORDER_THIN, MARGIN, SPACE_S

    ROW_H = info_row_h()
    MINI_H = mini_player_h()
    QUEUE_ROW_H = queue_row_metrics()[0]
    SHEET_ROW_H = sheet_row_h()
    UPNEXT_HIT_H = max(40.0, body_line_h() + 12.0)

    ink_h = dock_content_height()
    border = float(BORDER_THIN)
    # Typographic bar runs to the bottom edge of the screen. The bottom
    # inset is the body pad that already sat above the home indicator,
    # plus the remaining pixels from the indicator to the screen (the
    # swipe line is ignored, so that space counts). The top inset is
    # the same amount minus space_s, so icons sit closer to the divider.
    pad_top, pad_bottom = dock_pads()
    visual_h = border + pad_top + ink_h + pad_bottom
    DOCK_VISUAL_BOTTOM = float(H)
    visual_top = DOCK_VISUAL_BOTTOM - visual_h
    # Hit target stays out of the system edge band, and at least 48 px tall.
    DOCK_GAP = float(SPACE_S)
    hit_bottom = min(float(H - EDGE_BAND), DOCK_VISUAL_BOTTOM)
    DOCK_BOTTOM = hit_bottom
    DOCK_H = float(hit_bottom - visual_top)
    if DOCK_H < 48:
        visual_top = hit_bottom - 48
        DOCK_H = 48.0
    DOCK = (0.0, float(visual_top), float(W), float(DOCK_H))
    PANEL_BORDER = BORDER
    PANEL = (MARGIN, MARGIN, W - 2 * MARGIN, DOCK[1] - MARGIN)
    _apply_mini_and_player_bottom()
    _apply_player_stack()
    QUEUE_BOTTOM = DOCK[1] - 8



def audio_damage_rects() -> list[tuple[float, float, float, float]]:
    """Design-px areas that show audio.json: quality/info, mute strip, play, mini.

    Used to queue_draw_area on a real route/volume/mute change instead of
    repainting the whole player window.
    """
    pad = 8.0
    info_h = max(0.0, float(info_bottom()) - float(ROW_Y))
    info = (float(LEFT) - pad, float(ROW_Y) - pad, float(INNER_W) + 2 * pad, info_h + 2 * pad)
    play = (
        float(PLAY_X) - float(PLAY_R) - pad,
        float(TRANSPORT_Y) - float(PLAY_R) - pad,
        2.0 * (float(PLAY_R) + pad),
        2.0 * (float(PLAY_R) + pad),
    )
    out = [info, play, tuple(float(x) for x in UPNEXT_HIT), tuple(float(x) for x in MINI)]
    if STAGE:  # the format line sits at ROW_Y; the title block under the cover
        out.append((float(LEFT) - pad, float(STAGE_TEXT_Y) - pad, float(INNER_W) + 2 * pad,
                    float(STAGE_TEXT_H) + 2 * pad))
    return out


def _sync_w_size() -> None:
    """Header W size follows the theme's battery figure height (font metrics)."""
    global W_SIZE
    from capstan_ui import style
    W_SIZE = style.app_w_size()


def _retheme() -> None:
    """Called by style.retheme(): dock, panel and derived player geometry follow the theme."""
    _sync_display_size()
    _sync_w_size()
    _apply_dock_geometry()

_sync_w_size()
_apply_dock_geometry()
