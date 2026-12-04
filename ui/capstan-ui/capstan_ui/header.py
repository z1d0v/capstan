"""Page-header right cluster: battery %, optional search, W.

No clock: apps are full screen and the time lives in the shell status
bar on home only (owner decision, 16 Nov 2026).

Packed from the right using painted icon ink and text ink boxes.
space_s sits between an icon and its related text; space_m sits between
groups. The battery is dropped rather than overlapping the title. The W,
and search or an extra control when present, are never dropped.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Sequence

from capstan_ui.style import APP_W_MID_DY, SPACE_M, app_w_y, digit_ink
from capstan_ui.text import text_ink, text_size
from capstan_ui.typography import T


SEARCH_ICON = 30

_STATUS_CACHE: tuple[float, str | None] = (0.0, None)
_STATUS_OVERRIDE: tuple[str, str | None] | None = None


def _local_clock() -> str:
    return datetime.now().strftime("%H:%M")


# Readers for the clock and the battery percent. The toolkit does not import
# capstan_shell: the apps install the shell's readers with set_status_sources().
_CLOCK_SOURCE: Callable[[], str] = _local_clock
_BATTERY_PCT_SOURCE: Callable[[], Any] | None = None


@dataclass(frozen=True)
class HeaderSlot:
    """One item in the header's right cluster.

    For text, (x, y, w, h) is the ink/logical box and layout_x/layout_y
    is the origin passed to the text painter. For icons, (x, y, w, h)
    is the painted ink box; cx/cy is the paint centre.
    """

    name: str
    x: float
    y: float
    w: float
    h: float
    text: str | None = None
    layout_x: float | None = None
    layout_y: float | None = None
    cx: float | None = None
    cy: float | None = None
    size: float | None = None
    fit: str | None = None

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.w, self.h)

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h


@dataclass(frozen=True)
class HeaderPack:
    slots: tuple[HeaderSlot, ...]
    dropped: tuple[str, ...] = ()
    search_center: tuple[float, float] | None = None
    extra_rect: tuple[float, float, float, float] | None = None

    def slot(self, name: str) -> HeaderSlot | None:
        for s in self.slots:
            if s.name == name:
                return s
        return None

    def items(self) -> Sequence[HeaderSlot]:
        return self.slots


def set_status_override(clock: str | None, battery: str | None = None) -> None:
    """Pin the clock/battery for tests and previews. Pass clock=None to clear.
    (Page headers only show the battery; the clock is kept for the shell.)"""
    global _STATUS_OVERRIDE
    if clock is None:
        _STATUS_OVERRIDE = None
    else:
        _STATUS_OVERRIDE = (clock, battery)


def set_status_sources(*, clock: Callable[[], str] | None = None,
                       battery_pct: Callable[[], Any] | None = None) -> None:
    """Install the clock reader ('HH:MM') and the battery-percent reader (number
    or None). clock=None keeps the local 24h clock; battery_pct=None shows no
    battery."""
    global _CLOCK_SOURCE, _BATTERY_PCT_SOURCE
    _CLOCK_SOURCE = clock or _local_clock
    _BATTERY_PCT_SOURCE = battery_pct


def status_clock_battery() -> tuple[str, str | None]:
    """24h clock and a '100%'-style battery tag (cached 2s)."""
    if _STATUS_OVERRIDE is not None:
        return _STATUS_OVERRIDE
    clock = _CLOCK_SOURCE()
    global _STATUS_CACHE
    now = time.monotonic()
    ts, batt = _STATUS_CACHE
    if now - ts > 2.0:
        batt = None
        try:
            pct = _BATTERY_PCT_SOURCE() if _BATTERY_PCT_SOURCE is not None else None
            if pct is not None:
                batt = f"{int(pct)}%"
        except Exception:
            batt = None
        _STATUS_CACHE = (now, batt)
    return clock, batt


def status_battery() -> str | None:
    """The '100%'-style battery tag for page headers (cached 2s), or None."""
    return status_clock_battery()[1]


def text_box(text: str, size: int, weight: int = 400) -> tuple[float, float, float, float]:
    """Box relative to the layout origin that covers ink and logical extents."""
    ix, iy, iw, ih = text_ink(text, size, weight=weight)
    lw, lh = text_size(text, size, weight=weight)
    x0 = min(0.0, ix)
    y0 = min(0.0, iy)
    x1 = max(lw, ix + iw)
    y1 = max(lh, iy + ih)
    return x0, y0, x1 - x0, y1 - y0


def _search_slot(cursor: float, gap: float, title_y: float, search_size: float):
    """The search icon slot placed `gap` left of `cursor`: (slot, new cursor, ink centre)."""
    from capstan_ui import icons as theme_icons

    sw, sh = theme_icons.painted_size("search", search_size, fit="ink")
    sw, sh = float(sw), float(sh)
    cursor -= gap + sw
    cy = float(title_y) + 16
    cx = cursor + sw / 2
    slot = HeaderSlot(
        "search", cursor, cy - sh / 2, sw, sh,
        cx=cx, cy=cy, size=float(search_size), fit="ink",
    )
    return slot, cursor, (cx, cy)


def _battery_slot(battery: str, body_size: int, cursor: float, gap: float, title_y: float):
    """The battery text slot placed `gap` left of `cursor`: (slot, new cursor)."""
    x0, y0, bw, bh = text_box(battery, body_size)
    cursor -= gap + bw
    layout_x = cursor - x0
    # Figures' ink centre on the W's ink centre (same optical line).
    d_top, d_h = digit_ink(body_size)
    layout_y = float(round(float(title_y) + APP_W_MID_DY - (d_top + d_h / 2)))
    slot = HeaderSlot(
        "battery", cursor, layout_y + y0, bw, bh,
        text=battery, layout_x=layout_x, layout_y=layout_y,
    )
    return slot, cursor


def layout_header_right(
    title: str,
    *,
    battery: str | None,
    show_search: bool = False,
    extra: tuple[float, float] | None = None,
    search_size: float = SEARCH_ICON,
    left: float,
    right: float,
    title_y: float,
    w_size: float,
    title_size: int | None = None,
    title_weight: int | None = None,
    body_size: int | None = None,
    show_w: bool = True,
) -> HeaderPack:
    """Pack the right cluster so items never overlap the title or each other.

    ``show_w=False`` (player-ui full pages, 2026-11-23): no W slot; the
    cluster then starts at ``right`` with no leading gap. Vertical positions
    stay on the same optical line as with the W."""
    title_size = T.title if title_size is None else title_size
    body_size = T.body if body_size is None else body_size
    if title_weight is None:
        title_weight = int(T.title_weight)
    tw, _th = text_size(title or "", title_size, weight=title_weight)
    title_limit = float(left) + tw + float(SPACE_M)

    def pack(include_battery: bool, *, enforce_title: bool = True) -> HeaderPack | None:
        slots: list[HeaderSlot] = []
        cursor = float(right)

        gap = float(SPACE_M)
        if show_w:
            w_x = cursor - float(w_size)
            w_y = float(round(app_w_y(title_y, w_size)))  # pixel-snapped; ink centred on the title (35 at 34 px)
            slots.append(HeaderSlot("w", w_x, w_y, float(w_size), float(w_size)))
            cursor = w_x
        else:
            gap = 0.0   # the first item sits on the right edge

        def step() -> float:
            nonlocal gap
            g, gap = gap, float(SPACE_M)
            return g

        extra_rect = None
        if extra is not None:
            ew, eh = float(extra[0]), float(extra[1])
            cursor -= step() + ew
            cy = float(title_y) + APP_W_MID_DY + 1  # fixed: does not move with the W size
            ey = cy - eh / 2
            extra_rect = (cursor, ey, ew, eh)
            slots.append(HeaderSlot("extra", cursor, ey, ew, eh))

        search_center = None
        if show_search:
            slot, cursor, search_center = _search_slot(cursor, step(), title_y, search_size)
            slots.append(slot)

        if include_battery and battery:
            slot, cursor = _battery_slot(battery, body_size, cursor, step(), title_y)
            slots.append(slot)

        if enforce_title and cursor < title_limit - 0.5:
            return None
        return HeaderPack(
            slots=tuple(slots),
            search_center=search_center,
            extra_rect=extra_rect,
        )

    dropped: list[str] = []
    result = pack(True)
    if result is None and battery:
        dropped.append("battery")
        result = pack(False)
    if result is None:
        # W, search and extra are never dropped, even against a very long title.
        result = pack(False, enforce_title=False)
    assert result is not None   # without the title check pack() always fits
    return HeaderPack(
        slots=result.slots,
        dropped=tuple(dropped),
        search_center=result.search_center,
        extra_rect=result.extra_rect,
    )


def ink_gap_mid(left_ink_right: float, right_ink_left: float) -> float:
    """Where two neighbouring tap targets meet: the midpoint of the ink gap."""
    return (float(left_ink_right) + float(right_ink_left)) / 2


def clip_right(rect, x: float):
    """Tap target `rect` with its right edge pulled in to x (never widened)."""
    rx, ry, rw, rh = rect
    return (rx, ry, max(0.0, min(rx + rw, x) - rx), rh)


def clip_left(rect, x: float):
    """Tap target `rect` with its left edge at x, right edge kept."""
    rx, ry, rw, rh = rect
    return (float(x), ry, max(0.0, rx + rw - float(x)), rh)


def slots_overlap(a: HeaderSlot, b: HeaderSlot, gap: float = 0.0) -> bool:
    """True if the ink boxes overlap or sit closer than `gap` on both axes."""
    return not (
        a.right + gap <= b.x + 0.5
        or b.right + gap <= a.x + 0.5
        or a.bottom + gap <= b.y + 0.5
        or b.bottom + gap <= a.y + 0.5
    )
