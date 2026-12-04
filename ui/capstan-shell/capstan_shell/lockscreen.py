"""Capstan lock screen (approved design lock-b2).

Shown while the hold switch is on: full-screen overlay, exclusive_zone -1,
swallows touch. Chrome (gold padlock, 24-hour clock, battery) is always
drawn; cover art, artist / album / track and a thin gold progress bar
appear when a track is playing or paused. Stopped / empty shows only the
chrome. Colors, fonts and icons come from the active theme. The GTK
window lives in chrome.py.
"""
from __future__ import annotations

from capstan_ui.typography import T

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from capstan_ui import theme
from capstan_widgets.data import NowPlaying
from capstan_widgets.draw import _art_path, _paint_art
from .osd import draw_padlock
from capstan_ui import icons as theme_icons
from .statusbar import clock_24h
from capstan_ui.style import (
    ACCENT,
    BAR_H,
    BORDER,
    BORDER_THIN,
    DARK_BAR,
    FG,
    FULL_BG,
    MARGIN,
    MUTED,
    RADIUS,
    SCREEN_H,
    SCREEN_W,
    STROKE,
    TEAL_BORDER,
    W_SIZE,
    check_no_ellipsis,
    draw_round_rect,
    set_source,
    shorten_no_ellipsis,
)
from capstan_ui.text import show_text, text_size, text_width

# lock-b2 content inset: 28 design px inside the screen margin keeps the
# large cover at 640 px (720 - 2*12 - 2*28) as in the approved mockup.
CONTENT_PAD = 28
ROW_FONT = 20
ROW_H = 34
KEY_W = 168
KEY_GAP = 20
FOOTER_FONT = 16
FOOTER_INSET = 20
FOOTER_GAP = 32
COVER_GAP = 24
PROGRESS_GAP = 20
TIME_GAP = 8
LOCK_TOP = 26
ICON_SIZE = W_SIZE  # 28, same row as the (omitted) W


def lock_layer_geometry() -> tuple[int, int]:
    """(top_margin, exclusive_zone) for the lock surface.

    Full-screen overlay. exclusive_zone -1 ignores the bar zone so the
    lock covers the whole panel, including the status bar.
    """
    return 0, -1


@dataclass
class LockController:
    """Pure visibility: hold switch, plus a D-Bus ShowLock/HideLock override."""

    visible: bool = False
    hold_on: bool = False
    forced: bool = False

    def sync(self) -> bool:
        self.visible = self.hold_on or self.forced
        return self.visible

    def set_hold(self, on: bool) -> bool:
        self.hold_on = bool(on)
        return self.sync()

    def show(self) -> bool:
        """org.capstan.Shell.ShowLock (screenshot hook)."""
        self.forced = True
        return self.sync()

    def hide(self) -> bool:
        """org.capstan.Shell.HideLock. Hold still wins if the switch is on."""
        self.forced = False
        return self.sync()


@dataclass(frozen=True)
class LockState:
    clock: str = "00:00"
    battery: int | None = None
    has_track: bool = False
    artist: str = ""
    album: str = ""
    title: str = ""
    position_s: float = 0.0
    duration_s: float = 0.0
    art_url: str = ""
    status: str = "Stopped"

    @property
    def progress(self) -> float:
        if not self.duration_s:
            return 0.0
        return max(0.0, min(1.0, self.position_s / self.duration_s))

    @property
    def remaining_s(self) -> float:
        return max(0.0, (self.duration_s or 0.0) - (self.position_s or 0.0))


def has_track(np: NowPlaying | None) -> bool:
    """Cover + metadata when a track is playing or paused, not when stopped."""
    if np is None:
        return False
    return (np.status or "") in ("Playing", "Paused")


def format_hms(seconds: float) -> str:
    n = max(0, int(round(float(seconds or 0.0))))
    hours, rem = divmod(n, 3600)
    minutes, sec = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{sec:02d}"
    return f"{minutes}:{sec:02d}"


def lock_state_from(
    np: NowPlaying | None = None,
    *,
    now: datetime | None = None,
    battery_pct: int | None = None,
) -> LockState:
    s = np or NowPlaying()
    show = has_track(s)
    return LockState(
        clock=clock_24h(now),
        battery=None if battery_pct is None else int(battery_pct),
        has_track=show,
        artist=s.artist or "",
        album=s.display_album or "",
        title=s.display_title or "",
        position_s=float(s.position_s or 0.0),
        duration_s=float(s.duration_s or 0.0),
        art_url=s.art_url or "",
        status=s.status or "Stopped",
    )


def _content_x() -> tuple[float, float, float]:
    x0 = MARGIN + CONTENT_PAD
    x1 = SCREEN_W - MARGIN - CONTENT_PAD
    return x0, x1, x1 - x0


def _footer_y() -> float:
    return SCREEN_H - MARGIN - FOOTER_INSET - T.body


@dataclass(frozen=True)
class LockLayout:
    clock: str
    battery: str | None
    rows: tuple[tuple[str, str], ...]
    elapsed: str | None
    remaining: str | None
    cover: tuple[float, float, float, float] | None
    progress_y: float | None
    lock_cx: float
    lock_cy: float
    lock_size: float
    show_track: bool


def lock_layout(state: LockState) -> LockLayout:
    x0, x1, content_w = _content_x()
    footer_y = _footer_y()
    content_top = MARGIN + LOCK_TOP + max(ICON_SIZE, T.display) + 20
    content_bot = footer_y - FOOTER_GAP
    lock_size = float(ICON_SIZE)
    # Left-align the 28 px mark with the content column; vertically in the
    # same top row the mockup used for the (now omitted) W.
    lock_cx = x0 + lock_size / 2
    lock_cy = MARGIN + LOCK_TOP + lock_size / 2

    clock = state.clock
    check_no_ellipsis([clock], "lock clock")
    battery = None if state.battery is None else f"{int(state.battery)}%"
    if battery is not None:
        check_no_ellipsis([battery], "lock battery")

    if not state.has_track:
        return LockLayout(
            clock=clock,
            battery=battery,
            rows=(),
            elapsed=None,
            remaining=None,
            cover=None,
            progress_y=None,
            lock_cx=lock_cx,
            lock_cy=lock_cy,
            lock_size=lock_size,
            show_track=False,
        )

    artist = state.artist.strip() or "—"
    album = state.album.strip() or "—"
    title = state.title.strip() or "—"
    rows_raw = (("artist", artist), ("album", album), ("track", title))
    check_no_ellipsis([k + v for k, v in rows_raw], "lock rows")
    val_w = content_w - KEY_W - KEY_GAP
    fitted: list[tuple[str, str]] = []
    for key, val in rows_raw:
        if text_width(val, T.body) > val_w + 0.5:
            val = shorten_no_ellipsis(val, lambda t: text_width(t, T.body), val_w)
        check_no_ellipsis([val], f"lock {key}")
        fitted.append((key, val))

    elapsed = format_hms(state.position_s)
    remaining = f"-{format_hms(state.remaining_s)}"
    check_no_ellipsis([elapsed, remaining], "lock time")

    cover_side = content_w
    meta_h = 3 * ROW_H
    prog_h = PROGRESS_GAP + BAR_H + TIME_GAP + T.body
    group_h = cover_side + COVER_GAP + meta_h + prog_h
    avail = content_bot - content_top
    y = content_top + max(0.0, (avail - group_h) / 2)
    cover = (x0, y, cover_side, cover_side)
    progress_y = y + cover_side + COVER_GAP + meta_h + PROGRESS_GAP
    return LockLayout(
        clock=clock,
        battery=battery,
        rows=tuple(fitted),
        elapsed=elapsed,
        remaining=remaining,
        cover=cover,
        progress_y=progress_y,
        lock_cx=lock_cx,
        lock_cy=lock_cy,
        lock_size=lock_size,
        show_track=True,
    )


def _paint_lock_mark(cr: Any, layout: LockLayout) -> None:
    """Gold padlock: theme icon 'lock' if present, else the vector mark."""
    if theme_icons.paint(
        cr, "lock", layout.lock_cx, layout.lock_cy, layout.lock_size, ACCENT, fallback=False,
    ):
        return
    draw_padlock(
        cr,
        layout.lock_cx,
        layout.lock_cy,
        layout.lock_size,
        open_shackle=False,
        fill=ACCENT,
        stroke=STROKE,
    )


def _track_color():
    """Unfilled progress / cover well: theme dark_background, as in lock-b2."""
    try:
        return theme.current().color("dark_background")
    except Exception:
        return DARK_BAR


def _paint_cover(cr: Any, state: LockState, box: tuple[float, float, float, float]) -> None:
    x, y, w, h = box
    set_source(cr, _track_color())
    cr.rectangle(x, y, w, h)
    cr.fill()
    art = _art_path(state.art_url)
    if art:
        _paint_art(cr, art, x, y, int(round(min(w, h))))
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER_THIN)
    cr.rectangle(x + 0.5, y + 0.5, w - 1, h - 1)
    cr.stroke()


def _paint_progress(cr: Any, state: LockState, layout: LockLayout) -> None:
    if layout.progress_y is None:
        return
    x0, x1, content_w = _content_x()
    y = layout.progress_y
    r = min(float(RADIUS), BAR_H / 2.0)
    set_source(cr, _track_color())
    draw_round_rect(cr, x0, y, content_w, BAR_H, r)
    cr.fill()
    pct = state.progress
    if pct > 0 and content_w > 0:
        fw = max(1.0, content_w * pct)
        set_source(cr, ACCENT)
        draw_round_rect(cr, x0, y, fw, BAR_H, r)
        cr.fill()
    ty = y + BAR_H + TIME_GAP
    set_source(cr, MUTED)
    if layout.elapsed:
        show_text(cr, x0, ty, layout.elapsed, T.body)
    if layout.remaining:
        tw = text_width(layout.remaining, T.body)
        show_text(cr, x1 - tw, ty, layout.remaining, T.body)


def draw_lock_screen(cr: Any, state: LockState) -> LockLayout:
    """Paint the lock screen in 720x1280 design pixels. Returns the layout."""
    layout = lock_layout(state)
    set_source(cr, FULL_BG)
    cr.paint()

    # Thin theme-colored frame, same role as the home tile chrome.
    inset = MARGIN
    set_source(cr, TEAL_BORDER)
    cr.set_line_width(BORDER)
    draw_round_rect(
        cr,
        inset + 0.5,
        inset + 0.5,
        SCREEN_W - 2 * inset - 1,
        SCREEN_H - 2 * inset - 1,
        RADIUS,
    )
    cr.stroke()

    _paint_lock_mark(cr, layout)

    if layout.show_track and layout.cover is not None:
        _paint_cover(cr, state, layout.cover)
        x0, _x1, _w = _content_x()
        y = layout.cover[1] + layout.cover[3] + COVER_GAP
        val_x = x0 + KEY_W + KEY_GAP
        for key, val in layout.rows:
            set_source(cr, MUTED)
            show_text(cr, x0, y, key, T.body)
            set_source(cr, FG)
            show_text(cr, val_x, y, val, T.body)
            y += ROW_H
        _paint_progress(cr, state, layout)

    x0, x1, _w = _content_x()
    # Hero clock (display size) in the top row, opposite the padlock.
    set_source(cr, FG)
    cw = text_width(layout.clock, T.display)
    show_text(cr, x1 - cw, MARGIN + LOCK_TOP, layout.clock, T.display)
    fy = _footer_y()
    if layout.battery:
        set_source(cr, MUTED)
        tw, _th = text_size(layout.battery, T.body)
        show_text(cr, x1 - tw, fy, layout.battery, T.body)
    return layout


def render_lock_png(path: str, state: LockState) -> str:
    """Write a 720x1280 preview of `state`. Used by tests and the preview script."""
    import cairo

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SCREEN_W, SCREEN_H)
    cr = cairo.Context(surf)
    draw_lock_screen(cr, state)
    surf.write_to_png(path)
    return path
