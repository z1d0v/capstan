"""Named pads, full-width bars, and segmented controls.

Used when a theme's [layout] control_style is "pads" (default is "toggle",
independent of button_style). Painters use only theme colours, fonts and
icons. Labels wrap; they are never truncated with an ellipsis. Pad labels
are regular-weight body type.
"""
from __future__ import annotations

from typing import Any, Sequence

from capstan_ui.style import BORDER_THIN, draw_round_rect, set_source
from capstan_ui.text import show_text, text_size, text_width
from capstan_ui.theme import mix
from capstan_ui.typography import T, TILE_TITLE_EXTRA

CONTROL_STYLES = ("toggle", "pads")
DEFAULT_CONTROL_STYLE = "toggle"

# Shared pad geometry (design px). 12 px corners match the approved pad
# mockups; 88 px is the full-width bar and segmented-track height.
PAD_RADIUS = 12
PAD_H = 88
# Button heights (docs/INTERACTION.md, "Button heights"): two tokens only.
# PAD_H is the standard pad (power, settings, confirm, apply, power menu);
# CHIP_H is the compact pad (choice chips, section links, slider rows):
# PAD_H minus the space_l token (24), well over the 48 px touch minimum.
CHIP_H = 64
TOUCH_MIN_H = 48
PAD_INSET = 12
PAD_ICON = 36
PAD_ICON_GAP = 4
PAD_HELP_INSET = 10  # left edge of the '?' hit rect
PAD_CHEVRON_CENTER = 18  # '>' centre from the right edge
PAD_CHEVRON = 16
PAD_LABEL_GAP = 6
SEG_INSET = 4
SEG_LABEL_INSET = 8  # EQ six-segment track: "smooth" / "custom" need this

# Home 3x2 pad grid (v6a).
HOME_PAD_COLS = 3
HOME_PAD_GAP_X = 16
HOME_PAD_GAP_Y = 20
HOME_PAD_INSET = 12
HOME_TITLE_GAP = 24 + TILE_TITLE_EXTRA
HOME_GRID_PAD = 28

# Settings and list-style rows (design px). Toggle themes keep the
# compact 72 px rows. Pad (gold) themes use 100 px so the row, and its
# tap target, sit in the 96–104 band (~+39% vs 72) and stay easy to hit.
LIST_ROW_H = 72
PAD_LIST_ROW_H = 100
# Minimum width of '?' and '>' hit strips in pad themes.
PAD_AFFORDANCE_HIT = 88


def control_style(theme: Any | None = None) -> str:
    """Return "pads" or "toggle" (default) for the active or given theme."""
    if theme is None:
        from capstan_ui import theme as theme_mod

        theme = theme_mod.current()
    v = str(theme.layout("control_style") or DEFAULT_CONTROL_STYLE).lower()
    return v if v in CONTROL_STYLES else DEFAULT_CONTROL_STYLE


def uses_pads(theme: Any | None = None) -> bool:
    return control_style(theme) == "pads"


def list_row_h(theme: Any | None = None) -> int:
    """72 in toggle themes, 100 in pad themes (gold / Tokyo Night).

    Grows from the body line when two-line rows (name + sublabel) would
    otherwise clip; never shrinks below the theme's usual token.
    """
    import math

    base = PAD_LIST_ROW_H if uses_pads(theme) else LIST_ROW_H
    try:
        from capstan_ui.text import text_size
        from capstan_ui.typography import T

        line = float(text_size("Ag", T.body)[1])
        needed = int(math.ceil(line * 2 + 24))
        return max(int(base), needed)
    except Exception:
        return int(base)


def type_offset(theme: Any | None = None) -> int:
    if theme is None:
        from capstan_ui import theme as theme_mod

        theme = theme_mod.current()
    return int(theme.type_offset())


def layout_signature(theme: Any | None = None) -> tuple:
    """(control_style, type_offset, font_family, body_weight, title_weight,
    content_weight, text_size) for frame keys and live theme switches. A
    font or text_size change must miss the frame cache the same way a
    pad/toggle switch does."""
    if theme is None:
        from capstan_ui import theme as theme_mod

        theme = theme_mod.current()
    try:
        family = str(theme.font_family)
        body_w = int(theme.type_weight("body"))
        title_w = int(theme.type_weight("title"))
        content_w = int(theme.type_weight("content"))
    except Exception:
        from capstan_ui.typography import DEFAULT_BODY_WEIGHT, DEFAULT_CONTENT_WEIGHT, DEFAULT_TITLE_WEIGHT

        family = ""
        body_w, title_w, content_w = DEFAULT_BODY_WEIGHT, DEFAULT_TITLE_WEIGHT, DEFAULT_CONTENT_WEIGHT
    try:
        size_name = str(theme.text_size_name() or "")
        bump = int(theme.type_bump()) if hasattr(theme, "type_bump") else 0
        if bump:
            size_name += f"{bump:+d}"   # [layout] type_bump: a size change misses the cache too
    except Exception:
        size_name = ""
    return (control_style(theme), type_offset(theme), family, body_w, title_w, content_w, size_name)


def _C(role: str):
    from capstan_ui import theme as theme_mod

    return theme_mod.current().color(role)


def wrap_lines(text: str, width: float, size: int, *, bold: bool = False,
               weight: int | None = None) -> list[str]:
    """Word wrap; never shortens or adds an ellipsis."""
    words = (text or "").split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = ""
    for word in words:
        trial = word if not cur else f"{cur} {word}"
        if cur and text_width(trial, size, bold=bold, weight=weight) > width + 0.5:
            lines.append(cur)
            cur = word
        else:
            cur = trial
        if text_width(cur, size, bold=bold, weight=weight) > width + 0.5:
            raise ValueError(f"word {cur!r} is wider than {width:.0f}px at size {size}")
    if cur:
        lines.append(cur)
    return lines or [""]


def grid_rects(
    x: float,
    y: float,
    w: float,
    h: float,
    n: int,
    *,
    cols: int = 2,
    pad_h: float = PAD_H,
    gap: float = 16,
    gap_x: float | None = None,
    gap_y: float | None = None,
) -> list[tuple[float, float, float, float]]:
    """Lay out n pads, left-to-right then top-to-bottom, each pad_h tall.

    Extra vertical space in `h` is left unused rather than stretching pads.
    """
    gx = gap if gap_x is None else float(gap_x)
    gy = gap if gap_y is None else float(gap_y)
    cell_w = (w - gx * (cols - 1)) / cols if cols else w
    rects = []
    for i in range(n):
        r, c = divmod(i, cols)
        rects.append((x + c * (cell_w + gx), y + r * (pad_h + gy), cell_w, pad_h))
    return rects


def pad_icon_rects(
    rect: tuple[float, float, float, float],
    *,
    help: bool = False,
    chevron: bool = False,
    icon_layout: str = "ends",
) -> dict[str, tuple[float, float, float, float] | None]:
    """Sub-rects for '?' and '>' inside a pad. None when the icon is off."""
    x, y, w, h = rect
    ends = icon_layout == "ends"
    help_rect = None
    chevron_rect = None
    if help:
        if ends:
            hx = x + 10
            hy = y + (h - PAD_ICON) / 2
        else:
            hx = x + w - 10 - PAD_ICON
            hy = y + 10
        help_rect = (hx, hy, float(PAD_ICON), float(PAD_ICON))
    if chevron:
        cx = x + w - 18
        cy = y + h / 2
        if (not ends) and help and (cy - 8) < (y + 10 + PAD_ICON + 4):
            cy = y + h - 10 - 8
        # Match capstan_player_ui.render._chevron: a 16 px icon centred on (cx, cy).
        chevron_rect = (cx - 8, cy - 8, 16.0, 16.0)
    return {"help": help_rect, "chevron": chevron_rect}


def pad_status_size() -> int:
    """Slightly smaller than body, tracking the type scale (not a caption token)."""
    return max(1, int(round(int(T.body) * 0.8)))


def _pad_side_gutters(
    *,
    help: bool = False,
    chevron: bool = False,
    icon_layout: str = "ends",
    inset: float | None = None,
    icon_gap: float | None = None,
) -> tuple[float, float]:
    """Left and right reserved widths. Only sides that have an icon are held.

    The chevron is a 16 px glyph, narrower than the '?' hit target, so the
    right gutter is smaller. Home pads (no icons) keep a plain inset.
    """
    inset = PAD_INSET if inset is None else float(inset)
    gap = PAD_ICON_GAP if icon_gap is None else float(icon_gap)
    ends = icon_layout == "ends"
    left = inset
    right = inset
    if ends:
        if help:
            left = max(left, float(PAD_HELP_INSET + PAD_ICON + gap))
        if chevron:
            right = max(right, float(PAD_CHEVRON_CENTER + PAD_CHEVRON / 2 + gap))
    elif help or chevron:
        right = max(right, float(PAD_ICON + gap))
    return left, right


def _pad_max_w(
    width: float,
    *,
    help: bool = False,
    chevron: bool = False,
    icon_layout: str = "ends",
    inset: float | None = None,
    icon_gap: float | None = None,
) -> float:
    left, right = _pad_side_gutters(
        help=help, chevron=chevron, icon_layout=icon_layout,
        inset=inset, icon_gap=icon_gap,
    )
    return max(8.0, float(width) - left - right)


def _one_pad_line(text: str) -> list[str]:
    """A single unwrapped pad line. Empty input yields no line."""
    t = (text or "").strip()
    return [t] if t else []


def _pad_label_lines(
    label: str,
    max_w: float,
    size: int,
    *,
    wrap: bool,
    budget: int,
    weight: int,
) -> list[str]:
    """At most `budget` label lines, wrapping at word boundaries when allowed."""
    t = (label or "").strip()
    if not t:
        return []
    if not wrap or budget <= 1:
        return [t]
    lines = wrap_lines(t, max_w, size, weight=weight)
    if len(lines) > budget:
        raise ValueError(
            f"pad label {t!r} needs {len(lines)} lines (max {budget}) "
            f"in {max_w:.0f}px at size {size}"
        )
    return lines


def _pad_text_block(
    label: str,
    *,
    subtitle: str = "",
    status: str = "",
    max_w: float,
    size: int | None = None,
    wrap: bool = False,
) -> tuple[list[str], list[str], list[str], int, float, float, float]:
    """Label / subtitle / status lines and the stacked block height.

    A pad renders at most two lines in total. The default is one unwrapped
    label line plus an optional value (status or subtitle). When wrap=True
    (home sound widget), a valueless label may use both lines, broken at
    word boundaries; a pad with a value still has a single-line label.
    """
    size = int(T.body) if size is None else int(size)
    label_w = int(T.body_weight)
    # Status is the in-pad value. Subtitle is the same slot (e.g. the EQ
    # preset on the home widget). Never both: that would be a third line.
    sub = _one_pad_line(subtitle) if not (status or "").strip() else []
    st_size = (
        pad_status_size() if size == int(T.body)
        else max(1, int(round(size * 0.8)))
    )
    st_lines: list[str] = []
    st_h = 0.0
    if status:
        st_lines = _one_pad_line(status)
        st_h = float(text_size("Ag", st_size, weight=label_w)[1])
    value_lines = len(sub) + len(st_lines)
    budget = 1 if not wrap else max(1, 2 - value_lines)
    lines = _pad_label_lines(
        label, max_w, size, wrap=wrap, budget=budget, weight=label_w,
    )
    lh = float(text_size("Ag", size, weight=label_w)[1])
    block = len(lines) * lh + float(PAD_LABEL_GAP) * max(0, len(lines) - 1)
    if sub:
        block += 6 + len(sub) * lh
    if st_lines:
        block += 6 + len(st_lines) * st_h
    return lines, sub, st_lines, st_size, lh, st_h, block


def named_pad_h(
    label: str,
    *,
    status: str = "",
    subtitle: str = "",
    width: float,
    help: bool = False,
    chevron: bool = False,
    icon_layout: str = "ends",
    inset: float | None = None,
    size: int | None = None,
    wrap: bool = False,
) -> float:
    """Minimum pad height for a label plus optional in-pad status line."""
    max_w = _pad_max_w(
        width, help=help, chevron=chevron, icon_layout=icon_layout, inset=inset,
    )
    block = _pad_text_block(
        label, subtitle=subtitle, status=status, max_w=max_w, size=size,
        wrap=wrap,
    )[-1]
    pad_inset = PAD_INSET if inset is None else float(inset)
    return max(float(PAD_H), block + 2 * pad_inset)


def _paint_pad_surface(cr, rect, *, on: bool, lit: bool, dimmed: bool, unavailable: bool, alpha: float):
    """Pad fill/outline; returns (ink, meta) colours for the text on it."""
    x, y, w, h = rect
    radius = min(float(PAD_RADIUS), h / 2)
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, radius)
    if lit:
        set_source(cr, _C("accent"), alpha)
        cr.fill()
        set_source(cr, mix(_C("accent"), _C("white"), 0.28), alpha * 0.7)
        cr.set_line_width(BORDER_THIN)
        cr.move_to(x + radius, y + 1.5)
        cr.line_to(x + w - radius, y + 1.5)
        cr.stroke()
        set_source(cr, mix(_C("accent"), _C("bg"), 0.40), alpha * 0.8)
        cr.move_to(x + radius, y + h - 1.5)
        cr.line_to(x + w - radius, y + h - 1.5)
        cr.stroke()
        ink = _C("bg")
        meta = mix(_C("bg"), _C("accent"), 0.25)
        if dimmed and not unavailable:
            # Disabled-but-readable: only the fill is dimmed; the label keeps
            # the full primary text colour (dark ink on a 45% fill is unreadable).
            ink = _C("text")
            meta = _C("text_dim")
    else:
        set_source(cr, _C("surface"), alpha)
        cr.fill_preserve()
        set_source(cr, _C("text_dim"), alpha)
        cr.set_line_width(max(2 * BORDER_THIN, BORDER_THIN + BORDER_THIN))
        cr.stroke()
        ink = _C("text_dim") if not on else _C("text")
        meta = _C("text_dim")
    return ink, meta


def _paint_pad_lines(cr, content_x, max_w, ty, blocks, sizes, inks, alpha, label_w) -> None:
    """Label, subtitle and status lines, each centred in the pad's text column."""
    lines, sub, st_lines = blocks
    size, st_size, lh, st_h = sizes
    ink, meta = inks

    def _line_x(tw: float) -> float:
        return content_x + (max_w - tw) / 2

    for i, line in enumerate(lines):
        tw = text_width(line, size, weight=label_w)
        set_source(cr, ink, alpha)
        show_text(cr, _line_x(tw), ty, line, size, weight=label_w)
        ty += lh + (PAD_LABEL_GAP if i < len(lines) - 1 else 0)
    if sub:
        ty += 6
        for line in sub:
            tw = text_width(line, size, weight=label_w)
            set_source(cr, meta, alpha)
            show_text(cr, _line_x(tw), ty, line, size, weight=label_w)
            ty += lh
    if st_lines:
        ty += 6
        for line in st_lines:
            tw = text_width(line, st_size, weight=label_w)
            set_source(cr, ink, alpha)
            show_text(cr, _line_x(tw), ty, line, st_size, weight=label_w)
            ty += st_h


def draw_named_pad(
    cr,
    rect: tuple[float, float, float, float],
    label: str,
    on: bool,
    *,
    dimmed: bool = False,
    unavailable: bool = False,
    subtitle: str = "",
    status: str = "",
    help: bool = False,
    chevron: bool = False,
    icon_layout: str = "ends",
    inset: float | None = None,
    size: int | None = None,
    wrap: bool = False,
) -> None:
    """Named pad: gold fill and dark text when on, outlined when off.

    Labels are regular-weight body type, never bold. `icon_layout="ends"`
    puts '?' on the left and '>' on the right, with the label centred.
    `status` is a second line in the pad ink at a slightly smaller size.
    `size` overrides the label size (status stays slightly smaller).
    `wrap` lets a valueless label break at word boundaries onto at most
    two centred lines; a pad with a value still uses one label line.
    """
    x, y, w, h = rect
    inset = PAD_INSET if inset is None else float(inset)
    size = int(T.body) if size is None else int(size)
    label_w = int(T.body_weight)
    alpha = 0.45 if (unavailable or dimmed) else 1.0
    lit = on and not unavailable
    ink, meta = _paint_pad_surface(cr, rect, on=on, lit=lit, dimmed=dimmed, unavailable=unavailable, alpha=alpha)

    # Text keeps full opacity on a dimmed (disabled) pad; only the fill fades.
    if dimmed and not unavailable:
        alpha = 1.0
    left, right = _pad_side_gutters(
        help=help, chevron=chevron, icon_layout=icon_layout, inset=inset,
    )
    max_w = max(8.0, float(w) - left - right)
    lines, sub, st_lines, st_size, lh, st_h, block = _pad_text_block(
        label, subtitle=subtitle, status=status, max_w=max_w, size=size,
        wrap=wrap,
    )
    ty = y + (h - block) / 2
    content_x = x + left

    _paint_pad_lines(cr, content_x, max_w, ty, (lines, sub, st_lines), (size, st_size, lh, st_h),
                     (ink, meta), alpha, label_w)

    icons = pad_icon_rects(rect, help=help, chevron=chevron, icon_layout=icon_layout)
    color = ink if lit else _C("text_dim")
    if icons["help"] is not None:
        _paint_info(cr, icons["help"], color)
    if icons["chevron"] is not None:
        _paint_chevron(cr, icons["chevron"], color)


def _paint_info(cr, rect: tuple[float, float, float, float], color) -> None:
    from capstan_ui import icons

    x, y, w, h = rect
    icons.paint(cr, "info", x + w / 2, y + h / 2, min(w, h) * 0.62, color)


def _paint_chevron(cr, rect: tuple[float, float, float, float], color) -> None:
    from capstan_ui import icons

    x, y, w, h = rect
    icons.paint(cr, "chevron_right", x + w / 2, y + h / 2, min(w, h), color, fit="ink")


def segment_rects(
    rect: tuple[float, float, float, float], n: int
) -> list[tuple[float, float, float, float]]:
    x, y, w, h = rect
    if n < 1:
        return []
    seg_w = w / n
    return [(x + i * seg_w, y, seg_w, h) for i in range(n)]


def segmented_hit(
    rect: tuple[float, float, float, float],
    options: Sequence[str],
    x: float,
    y: float,
) -> str | None:
    if not options:
        return None
    rx, ry, rw, rh = rect
    if not (rx <= x <= rx + rw and ry <= y <= ry + rh):
        return None
    n = len(options)
    i = int((x - rx) / (rw / n)) if rw else 0
    i = max(0, min(n - 1, i))
    return options[i]


def draw_segmented(
    cr,
    rect: tuple[float, float, float, float],
    options: Sequence[str],
    selected: str,
    *,
    label_inset: float | None = None,
) -> None:
    """Dark track, dim gold outline, gold thumb on the selected segment.

    The thumb stays gold even when the parent effect is off. Labels are
    regular-weight body type and must fit without truncation.
    """
    x, y, w, h = rect
    n = len(options)
    if n < 1:
        return
    radius = min(float(PAD_RADIUS), h / 2)
    inset = float(SEG_INSET)
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, radius)
    set_source(cr, _C("surface"))
    cr.fill_preserve()
    set_source(cr, _C("text_dim"))
    cr.set_line_width(max(2 * BORDER_THIN, BORDER_THIN + BORDER_THIN))
    cr.stroke()
    seg_w = w / n
    try:
        idx = list(options).index(selected)
    except ValueError:
        idx = 0
    for i in range(1, n):
        if i == idx or i - 1 == idx:
            continue
        dx = x + i * seg_w
        cr.set_line_width(BORDER_THIN)
        set_source(cr, _C("text_dim"))
        cr.move_to(dx, y + radius)
        cr.line_to(dx, y + h - radius)
        cr.stroke()
    tx = x + idx * seg_w + inset
    ty = y + inset
    tw = seg_w - 2 * inset
    th = h - 2 * inset
    tr = max(2.0, radius - inset)
    cr.new_path()
    draw_round_rect(cr, tx, ty, tw, th, tr)
    set_source(cr, _C("accent"))
    cr.fill()
    size = int(T.body)
    label_w = int(T.body_weight)
    text_inset = PAD_INSET if label_inset is None else float(label_inset)
    need = max(text_width(label, size, weight=label_w) for label in options)
    avail = seg_w - 2 * text_inset
    # Gold +6 ("smooth" / "custom") is wider than the default 8 px inset
    # at body 30; shrink inset first, then type, so labels stay unellipsed.
    while need > avail and text_inset > 2:
        text_inset -= 1
        avail = seg_w - 2 * text_inset
    while need > avail and size > 16:
        size -= 1
        need = max(text_width(label, size, weight=label_w) for label in options)
    lh = text_size("Ag", size, weight=label_w)[1]
    for i, label in enumerate(options):
        wrap_lines(label, seg_w - 2 * text_inset, size, weight=label_w)
        lw = text_width(label, size, weight=label_w)
        ink = _C("bg") if i == idx else _C("text")
        set_source(cr, ink)
        show_text(
            cr,
            x + i * seg_w + (seg_w - lw) / 2,
            y + (h - lh) / 2,
            label,
            size,
            weight=label_w,
        )


MIN_TOUCH_H = 88  # smallest touch target height for an action button (px)


def action_button_radius() -> float:
    """Corner radius shared by every outlined action button (shade tiles,
    power menu). Pad themes use PAD_RADIUS, other themes radius_small."""
    from capstan_ui import theme as theme_mod

    th = theme_mod.current()
    if uses_pads(th):
        return float(PAD_RADIUS)
    return float(th.metric("radius_small"))


def action_button_h(*, touch: bool = False) -> float:
    """Action button height: PAD_H on pad themes, 52 px on toggle themes.
    `touch=True` raises it to MIN_TOUCH_H (88 px) for modal dialogs."""
    h = float(PAD_H) if uses_pads() else 52.0
    return max(h, float(MIN_TOUCH_H)) if touch else h


def paint_press_wash(cr, rect: tuple[float, float, float, float], *,
                     radius: float | None = None, circle: bool = False) -> None:
    """The one pressed state for every tappable element: the faint accent wash
    of a pressed action button, painted from touch-down. Theme accent only.
    Uses a softer tint on light paper themes (e.g. Washi) so press feedback
    stays refined rather than harsh."""
    from capstan_ui.style import _rel_lum

    x, y, w, h = rect
    alpha = 0.10 if _rel_lum(_C("bg")) > 0.4 else 0.16
    cr.save()
    set_source(cr, _C("accent"), alpha)
    if circle:
        import math

        r = min(w, h) / 2.0
        cr.new_path()
        cr.arc(x + w / 2.0, y + h / 2.0, r, 0, 2 * math.pi)
    else:
        r = action_button_radius() if radius is None else float(radius)
        draw_round_rect(cr, x, y, w, h, min(r, min(w, h) / 2.0))
    cr.fill()
    cr.restore()


PRESS_RING_W = 3.0    # pressed-ring stroke around an accent-filled element
PRESS_INK_MIN = 4.5   # label / icon contrast on the pressed gold fill (WCAG AA body text)
_NEAR_BLACK = (0.06, 0.06, 0.07)


def press_fill():  # noqa: ANN201
    """The pressed-button fill: the theme's accent (gold in the gold themes, the
    theme's own accent in toggle themes and Tokyo Night)."""
    return _C("accent")


def press_ink(fill=None):  # noqa: ANN001, ANN201
    """Label / icon colour on the pressed fill: the theme's on-accent ink, else its
    page colour, when that reads at PRESS_INK_MIN; otherwise near-black or white,
    whichever reads better. Never the accent itself."""
    from capstan_ui.covercolor import contrast

    fill = tuple(press_fill() if fill is None else fill)[:3]
    cands = []
    try:
        cands.append(tuple(_C("on_accent"))[:3])
    except Exception:
        pass
    cands.append(tuple(_C("bg"))[:3])
    for c in cands:
        if contrast(c, fill) >= PRESS_INK_MIN:
            return c
    return max((_NEAR_BLACK, (1.0, 1.0, 1.0)), key=lambda c: contrast(c, fill))


def paint_press_ring(cr, rect: tuple[float, float, float, float], radius: float | None = None) -> None:
    """Pressed state for an element that is already filled with the accent (an
    'on' pad, the USB OK button): a ring in the text colour just outside it."""
    x, y, w, h = rect
    r = action_button_radius() if radius is None else float(radius)
    cr.save()
    set_source(cr, _C("text"))
    cr.set_line_width(PRESS_RING_W)
    draw_round_rect(cr, x - 3.5, y - 3.5, w + 7, h + 7, r + 3.5)
    cr.stroke()
    cr.restore()


def draw_action_button(cr, rect: tuple[float, float, float, float], label: str, *,
                       accent: bool = False, pressed: bool = False) -> None:
    """Flat outlined action button: no gradient, one thin outline, centred
    body label. `accent` is the single restrained emphasis (power off,
    confirm): accent label (semibold) and accent outline. `pressed` (from
    touch-down, and kept while a power action starts) fills the pad with the
    theme accent and switches the label to press_ink(). Theme roles only."""
    from capstan_ui import theme as theme_mod

    x, y, w, h = rect
    th = theme_mod.current()
    r = action_button_radius()
    if pressed:
        fill = press_fill()
        set_source(cr, fill)
        draw_round_rect(cr, x, y, w, h, r)
        cr.fill()
    # Small accent text and the accent outline use accent_text (GOLD_TEXT:
    # a deeper gold on light modes, else the accent), never the fill gold.
    ink_accent = _C("accent_text")
    set_source(cr, press_fill() if pressed else (ink_accent if accent else _C("frame")))
    try:
        thin = float(th.metric("border_thin"))
    except Exception:
        thin = 1.0
    cr.set_line_width(max(1.0, thin))
    draw_round_rect(cr, x, y, w, h, r)
    cr.stroke()
    tw, tht = text_size(label, T.body, bold=accent)
    set_source(cr, press_ink() if pressed else (ink_accent if accent else _C("text")))
    show_text(cr, x + (w - tw) / 2, y + (h - tht) / 2, label, T.body, bold=accent)


def snap_zero_detent(value: float, span: float, detent_frac: float = 0.025) -> float:
    """Snap a bipolar slider value cleanly to 0.0 inside ±detent_frac of `span`."""
    if span > 0.0 and abs(float(value)) <= abs(float(span)) * float(detent_frac):
        return 0.0
    return float(value)


def paint_slider_knob(
    cr,
    cx: float,
    cy: float,
    *,
    radius: float = 8.0,
    color=None,
    dragging: bool = False,
    halo_color=None,
) -> None:
    """Round slider thumb: expands subtly with a translucent accent halo while dragging."""
    import math

    base = _C("text") if color is None else color
    acc = _C("accent") if halo_color is None else halo_color
    r = float(radius) * (1.28 if dragging else 1.0)
    cr.save()
    if dragging:
        cr.new_path()
        set_source(cr, acc, 0.28)
        cr.arc(cx, cy, r + 6.0, 0.0, 2.0 * math.pi)
        cr.fill()
    cr.new_path()
    set_source(cr, acc if dragging else base)
    cr.arc(cx, cy, r, 0.0, 2.0 * math.pi)
    cr.fill()
    cr.restore()


__all__ = [
    "snap_zero_detent",
    "paint_slider_knob",
    "paint_press_wash",
    "paint_press_ring",
    "press_fill",
    "press_ink",
    "PRESS_INK_MIN", "PRESS_RING_W",
    "CONTROL_STYLES",
    "DEFAULT_CONTROL_STYLE",
    "HOME_GRID_PAD",
    "HOME_PAD_COLS",
    "HOME_PAD_GAP_X",
    "HOME_PAD_GAP_Y",
    "HOME_PAD_INSET",
    "HOME_TITLE_GAP",
    "LIST_ROW_H",
    "MIN_TOUCH_H",
    "action_button_h",
    "action_button_radius",
    "draw_action_button",
    "PAD_AFFORDANCE_HIT",
    "PAD_H",
    "pad_status_size",
    "named_pad_h",
    "PAD_ICON",
    "PAD_LIST_ROW_H",
    "PAD_INSET",
    "PAD_RADIUS",
    "SEG_INSET",
    "SEG_LABEL_INSET",
    "control_style",
    "draw_named_pad",
    "draw_segmented",
    "grid_rects",
    "list_row_h",
    "layout_signature",
    "pad_icon_rects",
    "segment_rects",
    "segmented_hit",
    "type_offset",
    "uses_pads",
    "wrap_lines",
]
