"""Cairo drawing for the settings app. Colors, fonts and icons come from the theme.

One header and one row style for every page (the player's sound hub is the
reference): bold lowercase title, back chevron except on the hub, battery %
and the W logo at the right, single-line rows with one right column.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from capstan_ui import theme
from capstan_ui import icons as theme_icons
from capstan_ui.style import (
    BORDER,
    BORDER_THIN,
    RADIUS,
    draw_round_rect,
    draw_capstan_mark,
    set_source,
    check_no_ellipsis,
    shorten_no_ellipsis,
)
from capstan_ui.text import show_text, text_size, text_width

from .wrapping import _split_long, wrap_text  # noqa: F401 (re-exported: render.wrap_text)
from capstan_ui.typography import T
from capstan_shell.indicator import draw_home_indicator

from . import layout as L
from .themes import ThemeRecord

_PREVIEW_CACHE: dict[tuple[str, int, int], object] = {}


def _C(role: str):
    return theme.current().color(role)


def _retheme() -> None:
    _PREVIEW_CACHE.clear()
    L._retheme()


def _show(cr, x, y, text, size, color, bold=False, weight: int | None = None) -> tuple[float, float]:
    set_source(cr, color)
    return show_text(cr, x, y, text, size, bold=bold, weight=weight)


def _fit_lines(text: str, max_w: float, size: int, max_lines: int = 2) -> list[str]:
    words = (text or "").split()
    if not words:
        return [""]

    def width(s: str) -> float:
        return text_width(s, size)

    lines: list[str] = []
    i = 0
    while i < len(words):
        remaining_lines = max_lines - len(lines)
        if remaining_lines <= 1:
            rest = " ".join(words[i:])
            lines.append(shorten_no_ellipsis(rest, width, max_w) or words[i])
            break
        cur = words[i]
        i += 1
        while i < len(words):
            trial = f"{cur} {words[i]}"
            if width(trial) <= max_w:
                cur = trial
                i += 1
            else:
                break
        lines.append(cur)
    return lines or [""]


def _scaled_png(path: Path, w: int, h: int):
    import cairo

    key = (str(path), w, h)
    if key in _PREVIEW_CACHE:
        return _PREVIEW_CACHE[key]
    try:
        src = cairo.ImageSurface.create_from_png(str(path))
        sw, sh = src.get_width(), src.get_height()
        if sw <= 0 or sh <= 0:
            _PREVIEW_CACHE[key] = None
            return None
        scale = min(w / sw, h / sh)
        dw, dh = max(1, int(sw * scale)), max(1, int(sh * scale))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, dw, dh)
        c = cairo.Context(surf)
        c.scale(dw / sw, dh / sh)
        c.set_source_surface(src, 0, 0)
        c.paint()
        _PREVIEW_CACHE[key] = surf
        return surf
    except Exception:
        _PREVIEW_CACHE[key] = None
        return None


def _paint_centered(cr, surf, x, y, w, h) -> None:
    if surf is None:
        return
    dw, dh = surf.get_width(), surf.get_height()
    cr.set_source_surface(surf, x + (w - dw) / 2, y + (h - dh) / 2)
    cr.paint()


def _draw_check(cr, cx: float, cy: float, size: float) -> None:
    """Small accent check in the top-right of the current theme's frame."""
    r = min(theme.current().metric("radius_small"), size / 2)
    set_source(cr, _C("accent"))
    draw_round_rect(cr, cx - size / 2, cy - size / 2, size, size, r)
    cr.fill()
    # Tick in the surface color so it reads on gold; theme 'check' if present.
    if not theme_icons.paint(cr, "check", cx, cy, size * 0.6, _C("surface"), fallback=False):
        set_source(cr, _C("surface"))
        cr.set_line_width(max(BORDER_THIN, theme.current().metric("stroke")))
        cr.set_line_cap(1)  # CAIRO_LINE_CAP_ROUND, no cairo import required at module top
        cr.set_line_join(1)
        cr.move_to(cx - size * 0.22, cy + size * 0.02)
        cr.line_to(cx - size * 0.05, cy + size * 0.18)
        cr.line_to(cx + size * 0.24, cy - size * 0.16)
        cr.stroke()


def _draw_fallback(cr, rec: ThemeRecord, x, y, w, h) -> None:
    set_source(cr, _C("surface"))
    cr.rectangle(x, y, w, h)
    cr.fill()
    icon = rec.fallback_icon()
    size = min(w, h) * 0.36
    if icon is not None and icon.suffix == ".png":
        surf = _scaled_png(icon, int(size), int(size))
        if surf is not None:
            _paint_centered(cr, surf, x, y, w, h)
            return
    # Last resort: the Capstan mark in the theme accent, no file needed.
    draw_capstan_mark(cr, x + (w - size) / 2, y + (h - size) / 2, size, _C("accent"))


def _draw_card(cr, rec: ThemeRecord, preview, name_rect) -> None:
    x, y, w, h = preview
    set_source(cr, _C("bg"))
    cr.rectangle(x, y, w, h)
    cr.fill()
    if rec.preview is not None:
        surf = _scaled_png(rec.preview, int(w), int(h))
        if surf is not None:
            _paint_centered(cr, surf, x, y, w, h)
        else:
            _draw_fallback(cr, rec, x, y, w, h)
    else:
        _draw_fallback(cr, rec, x, y, w, h)
    thin = BORDER_THIN
    if rec.current:
        set_source(cr, _C("accent"))
        cr.set_line_width(max(thin, theme.current().metric("border")))
        cr.rectangle(x + thin / 2, y + thin / 2, w - thin, h - thin)
        cr.stroke()
        _draw_check(cr, x + w - L.CHECK_SIZE * 0.7, y + L.CHECK_SIZE * 0.7, L.CHECK_SIZE)
    else:
        set_source(cr, _C("frame"))
        cr.set_line_width(thin)
        cr.rectangle(x + thin / 2, y + thin / 2, w - thin, h - thin)
        cr.stroke()
    nx, ny, nw, nh = name_rect
    lines = _fit_lines(rec.name, nw, T.body, L.NAME_LINES)
    total = 0.0
    heights = []
    for line in lines:
        _tw, th = text_size(line, T.body, bold=rec.current)
        heights.append(th)
        total += th
    ty = ny + max(0.0, (nh - total) / 2)
    for line, th in zip(lines, heights):
        tw = text_width(line, T.body, bold=rec.current)
        _show(cr, nx + max(0.0, (nw - tw) / 2), ty, line, T.body,
              _C("accent_text") if rec.current else _C("text"), bold=rec.current)
        ty += th


def _chevron_right(cr, x: float, cy: float, color, size: float = 16) -> None:
    theme_icons.paint(cr, "chevron_right", x + 8, cy, size, color, fit="ink")


def _chevron_left(cr, cx: float, cy: float, color, size: float = 22) -> None:
    """The theme's chevron_right, mirrored (themes ship no left chevron)."""
    cr.save()
    cr.translate(cx, 0)
    cr.scale(-1, 1)
    theme_icons.paint(cr, "chevron_right", 0, cy, size, color, fit="ink")
    cr.restore()


def _inactive(row) -> bool:  # noqa: ANN001
    """Disabled, or visually dimmed but still tappable."""
    return bool(getattr(row, "disabled", False) or getattr(row, "dimmed", False))


def _paint_dim(cr, paint) -> None:  # noqa: ANN001
    """The 0.45 alpha used for a disabled switch (and other dim controls)."""
    cr.push_group()
    paint()
    cr.pop_group_to_source()
    cr.paint_with_alpha(0.45)


def _toggle(cr, rect, on: bool) -> None:
    """The sound hub's switch (capstan_player_ui.render_eq._toggle), theme colours."""
    x, y, w, h = rect
    r = h / 2
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, r)
    if on:
        set_source(cr, _C("accent"))
        cr.fill()
        set_source(cr, _C("bg"))
        cr.arc(x + w - r, y + r, r - 3, 0, 6.283185307179586)
        cr.fill()
    else:
        set_source(cr, _C("text_dim"))
        cr.set_line_width(2 * BORDER_THIN)
        cr.stroke()
        cr.arc(x + r, y + r, r - 4, 0, 6.283185307179586)
        cr.fill()


def _info(cr, rect) -> None:
    x, y, w, h = rect
    theme_icons.paint(cr, "info", x + w / 2, y + h / 2, min(w, h) * 0.62, _C("text_dim"))


_NO_DIVIDER = False   # list style: the last row of a card has no rule under it
_PLAIN_LABEL = {"wi-fi": "Wi-Fi", "usb": "USB", "usb dac": "USB DAC", "usb data": "USB data"}


def _list() -> bool:
    return L.list_style()


# Value texts that are words (sentence-cased in list style). Network names, addresses
# and other device-supplied values are never touched.
_CAP_NAV_VALUE_IDS = {"sound", "wireless", "usb", "wifi", "bluetooth", "streaming", "home"}
_CAP_VALUE_IDS = {"state", "health", "boot-to-player", "wifi-security", "bt-kind", "wifi-signal", "wifi-band"}


def _value_text(row) -> str:
    """Row value as drawn: sentence case (every theme, 0.8.0) for the word values."""
    v = row.value or ""
    if v and (row.id in _CAP_NAV_VALUE_IDS if row.kind == "nav" else row.id in _CAP_VALUE_IDS):
        v = v[:1].upper() + v[1:]
        for low, fixed in (("wi-fi", "Wi-Fi"), ("Wi-fi", "Wi-Fi"), ("bluetooth", "Bluetooth")):
            v = v.replace(low, fixed)
    return v


def _hint(text: str) -> str:
    """Field / search placeholder: sentence case in every theme (0.8.0)."""
    return text[:1].upper() + text[1:] if (text and text != "PIN") else text


def _label(row) -> str:
    """Row label as drawn: sentence case in every theme, 0.8.0 (device / network names untouched)."""
    if row.kind in ("toggle", "nav", "value", "slider", "action", "choice", "note", "prompt") and not row.id.startswith(("country:", "wifi-net", "bt-dev")):
        low = row.label.strip().lower()
        if low in _PLAIN_LABEL:
            return _PLAIN_LABEL[low]
        out = row.label[:1].upper() + row.label[1:]
        if row.kind in ("note", "prompt"):
            out = out.replace("wi-fi", "Wi-Fi").replace("bluetooth", "Bluetooth")   # mid-sentence brand spelling
        return out
    return row.label


def _sheet_text(text: str, topic: str = "") -> str:
    """Help-sheet title and the close label as drawn: sentence case in list
    style (modern), with the brand spellings; licence names stay as given."""
    if not _list() or not text or topic.startswith("licence:"):
        return text
    low = text.strip().lower()
    if low in _PLAIN_LABEL:
        return _PLAIN_LABEL[low]
    out = text[:1].upper() + text[1:]
    return out.replace("wi-fi", "Wi-Fi").replace("Wi-fi", "Wi-Fi").replace("bluetooth", "Bluetooth")


def _detail_text(text: str) -> str:
    """A row's dim detail line (e.g. "always on in this theme"): sentence case in list style."""
    return text[:1].upper() + text[1:] if (_list() and text) else text


def _divider(cr, y: float, right: float | None = None) -> None:
    if _list():
        if not _NO_DIVIDER:
            from capstan_ui import listskin as S
            S.paint_hairline(cr, float(L.LEFT), float(L.RIGHT if right is None else right), y)
        return
    set_source(cr, _C("frame"))
    cr.set_line_width(BORDER_THIN)
    cr.move_to(L.LEFT, y)
    cr.line_to(float(L.RIGHT if right is None else right), y)
    cr.stroke()


def _chrome_large(cr, title: str, battery: str | None = None):
    """Large-title header (look page_title = "large"): no frame, back arrow on
    its own row, a big left title under it, battery % and W at the right."""
    from capstan_ui.header import layout_header_right

    set_source(cr, _C("bg"))
    cr.paint()
    if theme_look_frames():
        x, y, w, h = L.PANEL
        draw_round_rect(cr, x + 1, y + 1, w - 2, h - 2, RADIUS)
        set_source(cr, _C("surface"))
        cr.fill()
    _chevron_left(cr, L.LEFT + 8, L.TITLE_Y + 22.0, _C("text"), 26)
    size = L.large_title_size()
    _show(cr, L.LEFT + 4, L.TITLE_Y + 52.0, title, size, _C("text"), weight=int(T.title_weight))
    pack = layout_header_right(
        "", battery=battery, show_search=False, left=L.LEFT, right=L.RIGHT,
        title_y=L.TITLE_Y, w_size=L.W_SIZE, title_weight=int(T.title_weight),
        show_w=False,
    )
    for slot in pack.slots:
        if slot.name == "battery" and slot.text:
            # page-header battery: body in the content weight, as the player / library headers
            _show(cr, slot.layout_x, slot.layout_y, slot.text, T.body, _C("text"), weight=int(T.content_weight))
    return pack


def theme_look_frames() -> bool:
    from capstan_ui import look
    return look.frames()


def _chrome(cr, title: str, battery: str | None = None, *, back: bool = False):
    """Frame, back chevron, bold lowercase title, battery % and W. No clock:
    the app is full screen and the time is on the home status bar only."""
    from capstan_ui.header import layout_header_right

    set_source(cr, _C("bg"))
    cr.paint()
    x, y, w, h = L.PANEL
    draw_round_rect(cr, x + 1, y + 1, w - 2, h - 2, RADIUS)
    set_source(cr, _C("surface"))
    cr.fill_preserve()
    set_source(cr, _C("frame"))
    cr.set_line_width(BORDER)
    cr.stroke()
    tx = L.title_x(back)
    _tw, th = text_size(title, T.title, bold=True)
    if back:
        _chevron_left(cr, L.LEFT + 8, L.TITLE_Y + th / 2, _C("text"))
    _show(cr, tx, L.TITLE_Y, title, T.title, _C("text"), bold=True)
    pack = layout_header_right(
        title, battery=battery, show_search=False,
        left=tx, right=L.RIGHT, title_y=L.TITLE_Y, w_size=L.W_SIZE,
        title_weight=int(T.title_weight), show_w=False,
    )
    for slot in pack.slots:
        if slot.name == "battery" and slot.text:
            _show(cr, slot.layout_x, slot.layout_y, slot.text, T.body, _C("text"), weight=int(T.content_weight))
    return pack


# Scan-row trailing icons (lock + 4 signal bars) on the right of a list row.
_BAR_N = 4
_BAR_W = 5.0
_BAR_GAP = 3.0
_BAR_H = (7.0, 11.0, 15.0, 19.0)
_LOCK_S = 18.0
_LOCK_GAP = 10.0


def _bars_width() -> float:
    return _BAR_N * _BAR_W + (_BAR_N - 1) * _BAR_GAP


def _scan_trail_width(locked: bool) -> float:
    return (_LOCK_S + _LOCK_GAP if locked else 0.0) + _bars_width()


def _draw_signal_bars(cr, right: float, cy: float, bars: int, color) -> None:
    """Four ascending bars, right-aligned at `right`. Filled up to `bars` (0–4)."""
    n = max(0, min(_BAR_N, int(bars)))
    x0 = right - _bars_width()
    for i in range(_BAR_N):
        h = _BAR_H[i]
        x = x0 + i * (_BAR_W + _BAR_GAP)
        y = cy + _BAR_H[-1] / 2 - h
        if i < n:
            set_source(cr, color)
            cr.rectangle(x, y, _BAR_W, h)
            cr.fill()
        else:
            set_source(cr, _C("text_dim"), 0.45)
            cr.rectangle(x, y, _BAR_W, h)
            cr.fill()


def _draw_scan_trail(cr, right: float, cy: float, *, bars: int, locked: bool, accent: bool) -> None:
    col = _C("accent") if accent else _C("text")
    _draw_signal_bars(cr, right, cy, bars, col)
    if locked:
        lx = right - _bars_width() - _LOCK_GAP - _LOCK_S / 2
        theme_icons.paint(cr, "lock", lx, cy, _LOCK_S, col, fit="ink")


def _wifi_trail_width(locked: bool) -> float:
    from capstan_shell.statusbar import radio_ink_width
    fan = radio_ink_width("wifi", 28)
    return fan + (22 + 10 if locked else 0)


def _draw_wifi_trail(cr, right: float, cy: float, *, level: int, locked: bool, color) -> None:
    """Status-bar Wi-Fi arcs, optionally with a lock to the left."""
    from capstan_shell.statusbar import draw_wifi, radio_ink_width
    size = 28.0
    fan_w = radio_ink_width("wifi", size)
    if locked:
        theme_icons.paint(cr, "lock", right - fan_w - 10 - 11, cy, 22, color, fit="ink")
    draw_wifi(cr, right - fan_w / 2, cy, size, color, color, level=max(0, min(3, int(level))))


def _field_display(state, row) -> tuple[str, str, bool]:
    """(shown text, hint, focused). Visible by default; bullets when hidden."""
    rid = getattr(row, "id", "")
    if rid == "bt-pin":
        focused = (getattr(state, "bt_field", "") or "") == "pin"
        secret = str(getattr(state, "_bt_pin", "") or "")
        if getattr(state, "bt_show_pin", True):
            shown = secret
        else:
            shown = "•" * len(secret)
        return shown, "PIN", focused
    if rid in ("qobuz-email", "qobuz-password"):
        focused = (getattr(state, "qobuz_field", "") or "") == rid.split("-", 1)[1]
        if rid == "qobuz-email":
            return str(getattr(state, "_qobuz_email", "") or ""), _hint("email"), focused
        secret = str(getattr(state, "_qobuz_pw", "") or "")
        shown = secret if getattr(state, "qobuz_show_password", False) else "\u2022" * len(secret)
        return shown, _hint("password"), focused
    focused = (getattr(state, "wifi_field", "") or "") == ("psk" if rid == "wifi-psk" else "ssid")
    if rid == "wifi-ssid":
        text = str(getattr(state, "wifi_other_ssid", "") or "")
        return text, _hint("network name"), focused
    if rid == "wifi-psk":
        secret = str(getattr(state, "_wifi_psk", "") or "")
        if getattr(state, "wifi_show_psk", True):
            shown = secret
        else:
            shown = "•" * len(secret)
        return shown, _hint("password"), focused
    return "", "", focused


def value_lines(label: str, value: str, *, label_bold: bool = False, value_bold: bool = False,
                right: float | None = None) -> list[str]:
    """The value on one line if it fits next to the label, else wrapped onto
    more lines (right-aligned). Body size is the floor; nothing is cut."""
    right = L.value_right() if right is None else right
    if not value:
        return []
    avail = right - L.LEFT - text_width(label, T.body, bold=label_bold) - L.LABEL_GAP
    if text_width(value, T.body, bold=value_bold) <= avail:
        return [value]
    return wrap_text(value, max(avail, 1.0), T.body, bold=value_bold, break_chars="-/") or [value]


def _marked(cr, x: float, y: float, text: str, query: str, size: int, color, *, bold: bool = False) -> float:
    """Draw `text` with query matches in the accent (same weight, no underline)."""
    from capstan_ui.theme import to_hex
    from .country_search import tokens

    if not query or not tokens(query):
        _show(cr, x, y, text, size, color, bold=bold)
        return text_width(text, size, bold=bold)
    from gi.repository import GLib, PangoCairo
    from capstan_ui.text import make_layout
    folded, idx = _fold_map(text)
    spans = _match_spans(folded, idx, query)
    lay = make_layout(cr, text, size, bold=bold)
    if spans and hasattr(lay, "set_markup"):
        gold = to_hex(_C("accent_text"))
        parts, at = [], 0
        for a, b in spans:
            parts.append(GLib.markup_escape_text(text[at:a]))
            parts.append(
                f"<span foreground='{gold}' underline='none'>{GLib.markup_escape_text(text[a:b])}</span>"
            )
            at = b
        parts.append(GLib.markup_escape_text(text[at:]))
        lay.set_markup("".join(parts), -1)
        set_source(cr, color)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, lay)
        return float(lay.get_pixel_extents()[1].width)
    _show(cr, x, y, text, size, color, bold=bold)
    return text_width(text, size, bold=bold)


def _fold_map(text: str) -> tuple[str, list[int]]:
    import unicodedata
    out, idx = [], []
    for i, ch in enumerate(text or ""):
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        for c in base.casefold():
            out.append(c)
            idx.append(i)
    return "".join(out), idx


def _match_spans(folded: str, idx: list[int], query: str) -> list[tuple[int, int]]:
    from .country_search import tokens, MIN_INNER
    raw: list[tuple[int, int]] = []
    for tok in tokens(query):
        start = 0
        found = False
        while True:
            i = folded.find(tok, start)
            if i < 0:
                break
            word_start = i == 0 or not folded[i - 1].isalnum()
            if word_start or len(tok) >= MIN_INNER:
                raw.append((idx[i], idx[i + len(tok) - 1] + 1))
                found = True
                break
            start = i + 1
        if not found:
            # ISO code matches may not appear in the name; that's fine.
            pass
    raw.sort()
    merged: list[tuple[int, int]] = []
    for a, b in raw:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _paint_input_box(cr, rect: tuple[float, float, float, float], *, focused: bool, listed: bool) -> None:
    """Consistent text-input framing with identical border width on all four edges."""
    from capstan_ui.style import BORDER_THIN

    x, y, w, h = rect
    cr.new_path()
    lw = max(2.0, 2.0 * float(BORDER_THIN)) if focused else max(1.0, float(BORDER_THIN))
    ins = lw / 2.0
    if listed:
        from capstan_ui import listskin as S

        r = min(S.card_radius(), h / 2.0)
        S.paint_card(cr, (x, y, w, h))
        set_source(cr, _C("accent") if focused else S.hairline_color())
        cr.set_line_width(lw)
        draw_round_rect(cr, x + ins, y + ins, max(1.0, w - lw), max(1.0, h - lw), max(0.0, r - ins))
        cr.stroke()
    else:
        r = min(float(theme.current().metric("radius_small")), h / 2.0)
        set_source(cr, _C("surface"))
        draw_round_rect(cr, x + ins, y + ins, max(1.0, w - lw), max(1.0, h - lw), max(0.0, r - ins))
        cr.fill_preserve()
        set_source(cr, _C("accent") if focused else _C("frame"))
        cr.set_line_width(lw)
        cr.stroke()


def _draw_search_field(cr, state, texts: list[str]) -> None:
    from capstan_ui.style import BORDER_THIN
    se_q = (getattr(state, "search_query", "") or "")
    focused = bool(getattr(state, "search_focused", False))
    x, y, w, h = L.country_field_rect(state)
    _paint_input_box(cr, (x, y, w, h), focused=focused, listed=_list())
    ix = x + 34
    theme_icons.paint(cr, "search", ix, y + h / 2, 28, _C("text_dim"), fit="ink")
    tx = x + 62
    clear = L.country_clear_rect(state)
    right = (clear[0] - 8) if clear else (x + w - 16)
    wt = int(T.body_weight)
    shown = se_q
    while shown and text_width(shown, T.title, weight=wt) > right - tx - 6:
        shown = shown[1:]
    tw = 0.0
    if shown:
        lh = text_size("Ag", T.title, weight=wt)[1]
        tw = _show(cr, tx, y + (h - lh) / 2.0, shown, T.title, _C("text"), weight=wt)[0]
        texts.append(shown)
    else:
        hint = _hint("country or code")
        _show(cr, tx, y + (h - text_size(hint, T.body)[1]) / 2.0, hint, T.body, _C("text_dim"))
        texts.append(hint)
    if focused and getattr(state, "caret_on", True):
        caret_h = min(h - 24.0, float(text_size("Ag", T.title, weight=wt)[1]))
        cx = round(tx + tw + (2.0 if shown else 0.0))
        cy = round(y + (h - caret_h) / 2.0)
        set_source(cr, _C("accent"))
        cr.rectangle(cx, cy, 2.0, round(caret_h))
        cr.fill()
    if se_q.strip() and clear:
        cx, cy = clear[0] + clear[2] / 2, y + h / 2
        set_source(cr, _C("text"))
        cr.set_line_width(max(1.5, BORDER_THIN + 0.5))
        for dx in (-1, 1):
            cr.move_to(cx - 9, cy - 9 * dx)
            cr.line_to(cx + 9, cy + 9 * dx)
        cr.stroke()


def _draw_rail(cr, state, names: list[str]) -> None:
    import math
    from capstan_ui.style import BORDER_THIN
    from capstan_ui.text import text_ink
    from .country_search import LETTERS, letters_present

    rect = L.country_rail_rect(state)
    if rect is None:
        return
    x0, top, w, h = rect
    present = letters_present(names)
    active = (getattr(state, "rail_letter", "") or "").upper()[:1]
    step = h / len(LETTERS) if h else 0
    for i, ch in enumerate(LETTERS):
        cy = top + step * (i + 0.5)
        cx = x0 + w / 2
        on = ch == active
        if on:
            cr.new_path()
            set_source(cr, _C("accent"))
            cr.set_line_width(BORDER_THIN)
            # ring sized from the body line, same idea as the library rail
            rh = text_size("M", T.body, bold=True)[1] / 2 + BORDER_THIN
            cr.arc(cx, cy, rh, 0, 2 * math.pi)
            cr.stroke()
        ix, iy, iw, ih = text_ink(ch, T.body, weight=(600 if on else 400))
        col = _C("accent_text") if on else _C("text_dim")
        alpha = 1.0 if (ch in present or on) else 0.4
        set_source(cr, col, alpha)
        show_text(cr, cx - iw / 2 - ix, cy - ih / 2 - iy, ch, T.body, bold=on)
    if active:
        # Jump letter: display token, the typography exception also used by the library rail.
        gx = L.LEFT + L.country_list_width(state) / 2
        mid = top + h / 2
        bw = text_width(active, T.display, bold=True)
        bh = text_size(active, T.display, bold=True)[1]
        _show(cr, gx - bw / 2, mid - bh / 2, active, T.display, _C("accent_text"), bold=True)


def _draw_country_rows(cr, state, rows, texts: list[str], scroll: float) -> None:
    pin = L.country_rail_visible(state)
    pinned_ids = {r.id for r in L.split_country_rows(rows, pin)[0]}
    query = (getattr(state, "search_query", "") or "") if not pin else ""
    clip = L.country_clip_bottom(state)
    list_top = L.country_list_top()
    scroll_top = L.country_pinned_bottom(state, rows)
    # pinned band
    cr.save()
    list_w = L.LEFT + L.country_list_width(state)
    cr.rectangle(0, list_top, list_w, max(0.0, scroll_top - list_top))
    cr.clip()
    boxes, _ = L.country_row_boxes(state, rows, scroll=scroll)
    for row, rect in boxes:
        if row.id in pinned_ids:
            _draw_row(cr, row, rect, texts, flash=(getattr(state, "flash", None) == row.id),
                      query="", right=list_w)
    cr.restore()
    # scrolling list
    cr.save()
    list_w = L.LEFT + L.country_list_width(state)
    cr.rectangle(0, scroll_top, list_w, max(0.0, clip - scroll_top))
    cr.clip()
    for row, rect in boxes:
        if row.id not in pinned_ids:
            _draw_row(cr, row, rect, texts, flash=(getattr(state, "flash", None) == row.id),
                      query=query, right=list_w)
    cr.restore()


def _draw_intro(cr, row, rect, texts: list[str]) -> None:
    """About page: the Capstan wordmark (as on the splash) centred in the theme's
    text accent, then one plain paragraph in the normal text colour."""
    from . import logo

    x, y, w, h = rect
    cx = float(L.LEFT0) + float(L.INNER0) / 2
    top = y + L.INTRO_TOP
    logo.paint(cr, cx - L.INTRO_LOGO_W / 2, top, L.INTRO_LOGO_W, _C("accent_text"))
    ly = top + L.intro_logo_h() + L.INTRO_GAP
    lh = L.intro_line_h()
    for line in L.intro_lines(row):
        _show(cr, float(L.LEFT0) + 4.0, ly, line, int(T.body), _C("text"), weight=400)
        texts.append(line)
        ly += lh


def _draw_about_intro(cr, rows, texts: list[str]) -> None:
    """About page free space: the theme's seal when it has one ([look] seal, small,
    as drawn), the Capstan wordmark (theme accent text) and one centred sentence
    in the normal text colour."""
    from capstan_ui import look

    from . import logo

    top = L.about_intro_top(rows)
    if top is None:
        return
    seal = L.about_seal_box(rows)
    if seal is not None:
        look.paint_seal(cr, *seal)
    cx = float(L.LEFT0) + float(L.INNER0) / 2
    logo.paint(cr, cx - L.INTRO_LOGO_W / 2, top, L.INTRO_LOGO_W, _C("accent_text"))
    ly = top + L.intro_logo_h() + L.INTRO_GAP
    lh = L.intro_line_h()
    for line in L.about_intro_lines():
        _show(cr, cx - text_width(line, int(T.body)) / 2, ly, line, int(T.body), _C("text"), weight=400)
        texts.append(line)
        ly += lh
    notice = L.about_notice_lines()
    if notice:
        ly += L.INTRO_NOTICE_GAP
        nlh = L.intro_notice_line_h()
        for line in notice:
            _show(cr, cx - text_width(line, int(T.small)) / 2, ly, line, int(T.small), _C("text_dim"), weight=400)
            texts.append(line)
            ly += nlh


def _draw_brand(cr, row, rect, texts: list[str], *, right: float | None = None) -> None:
    """Hub About row: the Capstan emblem (never tinted), the model line, a grey version line, a chevron."""
    x, y, w, h = rect
    value_r = L.value_right() if right is None else float(right)
    cy = y + h / 2
    size = float(L.ABOUT_LOGO)
    x0, y0, x1, y1 = _logo_ink(size)
    draw_capstan_mark(cr, float(L.LEFT) - x0, cy - (y0 + y1) / 2, size)   # fill=None: the theme's asset as-is
    tx = float(L.LEFT) + (x1 - x0) + float(L.ABOUT_LOGO_GAP)
    l1, l2 = row.label, row.value
    wt = int(T.body_weight)
    h1 = text_size(l1, T.body, weight=wt)[1]
    h2 = text_size(l2 or "Ay", T.body, weight=int(T.content_weight))[1]
    ty = cy - (h1 + 4 + h2) / 2
    _show(cr, tx, ty, l1, T.body, _C("text"), weight=wt)
    texts.append(l1)
    if l2:
        _show(cr, tx, ty + h1 + 4, l2, T.body, _C("text_dim"), weight=int(T.content_weight))
        texts.append(l2)
    _chevron_right(cr, L.chevron_x() if right is None else value_r, cy, _C("text_dim"))
    _divider(cr, y + h, right=right)


_LOGO_INK: dict = {}


def _logo_ink(size: float) -> tuple[float, float, float, float]:
    """Ink box of the Capstan mark at `size`, relative to its draw origin (to centre it on the row)."""
    import cairo

    key = (round(size, 2), id(theme.current()) if hasattr(theme, "current") else 0)
    if key in _LOGO_INK:
        return _LOGO_INK[key]
    n = int(size * 2)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
    draw_capstan_mark(cairo.Context(s), size / 2, size / 2, size)
    s.flush()
    data, stride = s.get_data(), s.get_stride()
    xs: list[int] = []
    ys: list[int] = []
    for yy in range(n):
        line = data[yy * stride:(yy + 1) * stride]
        for xx in range(n):
            if line[xx * 4 + 3]:
                xs.append(xx)
                ys.append(yy)
    if not xs:
        box = (0.0, 0.0, size, size)
    else:
        box = (min(xs) - size / 2, min(ys) - size / 2, max(xs) + 1 - size / 2, max(ys) + 1 - size / 2)
    _LOGO_INK.clear()
    _LOGO_INK[key] = box
    return box


def _draw_meter(cr, row, rect, texts: list[str], *, right: float | None = None) -> None:
    """About storage row: label left, 'used / free' right, a thin bar under both."""
    x, y, w, h = rect
    value_r = L.value_right() if right is None else float(right)
    lw, vw_ = int(T.body_weight), int(T.content_weight)
    top = y + 24.0
    lh = text_size("Storage", T.body, weight=lw)[1]
    label = row.label[:1].upper() + row.label[1:]
    _show(cr, L.LEFT, top, label, T.body, _C("text"), weight=lw)
    texts.append(label)
    val = row.value
    vw = text_width(val, T.body, weight=vw_)
    _show(cr, value_r - vw, top, val, T.body, _C("text_dim"), weight=vw_)
    texts.append(val)
    by = top + lh + 16.0
    bx, bw = float(L.LEFT), value_r - float(L.LEFT)
    bh = float(L.METER_BAR_H)
    set_source(cr, _C("bar_track"))
    draw_round_rect(cr, bx, by, bw, bh, bh / 2)
    cr.fill()
    set_source(cr, _C("accent"))
    draw_round_rect(cr, bx, by, max(bh, bw * max(0, min(100, row.pct)) / 100.0), bh, bh / 2)
    cr.fill()
    _divider(cr, y + h, right=right)


@dataclass(frozen=True)
class _RowCtx:
    """What _draw_row has worked out for every row kind before it paints."""
    value_r: float
    listed: bool
    lw: int | None
    cy: float
    flash: bool
    query: str
    right: float | None
    state: object
    S: object   # capstan_ui.listskin when the page is list-style, else None


def _row_section_listed(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    S = c.S
    size = S.section_size()
    _sec = row.label.rstrip(":")
    _show(cr, float(L.LEFT0) + 4.0, y + S.SECTION_TOP, _sec[:1].upper() + _sec[1:], size, _C("text_dim"), weight=400)
    texts.append(row.label)


def _row_section(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    # Same role as the player's section labels (render_sound._paint_section_label):
    # small / 400 / dim text, no colon (settings-match 2026-11-23).
    size = int(T.small)
    label = row.label.rstrip(":")
    label = label[:1].upper() + label[1:]   # sentence case in every theme (0.8.0), as the list skin
    th = text_size(label, size, weight=400)[1]
    _show(cr, L.LEFT, y + (h - th) / 2 + 6, label, size, _C("text_dim"), weight=400)
    texts.append(label)


def _row_note(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    listed = c.listed
    label = _label(row)   # sentence case in every theme (0.8.0)
    lines = wrap_text(label, float(w), T.body) or [label]
    texts.extend(lines[1:])
    lh = text_size("Ay", T.body)[1]
    ty = y + (h - lh * len(lines)) / 2
    nx = float(L.LEFT0) + 4.0 if listed else L.LEFT
    for line in lines:
        _show(cr, nx, ty, line, T.body, _C("text_dim"))
        ty += lh


def _row_scan(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    value_r = c.value_r
    lw = c.lw
    cy = c.cy
    right = c.right
    trail = _scan_trail_width(bool(row.on))
    avail = max(40.0, value_r - trail - 16 - L.LEFT)
    label = shorten_no_ellipsis(row.label, lambda s: text_width(s, T.body, bold=row.selected), avail) or row.label
    lh = text_size(label, T.body, bold=row.selected)[1]
    col = _C("accent_text") if row.selected else _C("text")
    detail = (getattr(row, "detail", "") or "").strip()
    icy = cy
    if detail:
        # The network we are on: accent name, dim "connected" under it (as wifi-net rows).
        dh = text_size(detail, T.body)[1]
        ty = y + (h - (lh + 4 + dh)) / 2
        _show(cr, L.LEFT, ty, label, T.body, col, bold=row.selected, weight=lw)
        _show(cr, L.LEFT, ty + lh + 4, detail, T.body, _C("text_dim"))
        texts.append(detail)
        icy = ty + (lh + 4 + dh) / 2
    else:
        _show(cr, L.LEFT, cy - lh / 2, label, T.body, col, bold=row.selected, weight=lw)
    _draw_scan_trail(cr, value_r, icy, bars=row.pct, locked=bool(row.on), accent=row.selected)
    _divider(cr, y + h, right=right)


def _row_wifi_net(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    value_r = c.value_r
    lw = c.lw
    cy = c.cy
    right = c.right
    locked = bool(row.on)
    trail = _wifi_trail_width(locked)
    chev = 28.0 if row.chevron else 0.0
    avail = max(40.0, value_r - trail - 16 - chev - L.LEFT)
    detail = (getattr(row, "detail", "") or "").strip()
    disabled = bool(getattr(row, "disabled", False))
    col = _C("text_dim") if disabled else (_C("accent_text") if row.selected else _C("text"))
    icon_col = _C("text_dim") if disabled else col
    label = shorten_no_ellipsis(row.label, lambda s: text_width(s, T.body, bold=row.selected), avail) or row.label
    lh = text_size(label, T.body, bold=row.selected)[1]
    if detail:
        dh = text_size(detail, T.body)[1]
        ty = y + (h - (lh + 4 + dh)) / 2
        _show(cr, L.LEFT, ty, label, T.body, col, bold=row.selected, weight=lw)
        _show(cr, L.LEFT, ty + lh + 4, detail, T.body, _C("text_dim"))
        texts.append(detail)
        icy = ty + (lh + 4 + dh) / 2
    else:
        _show(cr, L.LEFT, cy - lh / 2, label, T.body, col, bold=row.selected, weight=lw)
        icy = cy
    trail_r = value_r - (chev if row.chevron else 0.0)
    if row.pct >= 0:
        _draw_wifi_trail(cr, trail_r, icy, level=row.pct, locked=locked, color=icon_col)
    elif locked:
        theme_icons.paint(cr, "lock", trail_r - 11, icy, 22, icon_col, fit="ink")
    if row.chevron:
        _chevron_right(cr, L.chevron_x() if right is None else value_r, icy, _C("text_dim"))
    _divider(cr, y + h, right=right)


def _row_prompt(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    listed = c.listed
    label = _label(row)   # sentence case in every theme (0.8.0)
    lines = wrap_text(label, float(w), T.body) or [label]
    texts.extend(lines[1:])
    lh = text_size("Ay", T.body)[1]
    ty = y + (h - lh * len(lines)) / 2
    px = float(L.LEFT0) + 4.0 if listed else L.LEFT
    for line in lines:
        _show(cr, px, ty, line, T.body, _C("text"))
        ty += lh


def _row_passkey(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    label = row.label
    tw, th = text_size(label, T.display, bold=True)
    _show(cr, x + (w - tw) / 2, y + (h - th) / 2, label, T.display, _C("text"), bold=True)


def _row_qr(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    from capstan_ui.qrcode import paint_qr

    x, y, w, h = rect
    url = (getattr(row, "value", "") or "").strip()
    if not url:
        return
    sz = min(float(w), float(h) - 16.0)
    paint_qr(cr, x + (w - sz) / 2.0, y + (h - sz) / 2.0, sz, url)


def _row_bt_dev(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    value_r = c.value_r
    lw = c.lw
    cy = c.cy
    right = c.right
    from .bt_pair import kind_icon

    trail = 36.0
    chev = 28.0 if row.chevron else 0.0
    avail = max(40.0, value_r - trail - 16 - chev - L.LEFT)
    detail = (getattr(row, "detail", "") or "").strip()
    unnamed = (getattr(row, "status", "") or "") == "unnamed"
    col = _C("text_dim") if unnamed else (_C("accent_text") if row.selected else _C("text"))
    label = shorten_no_ellipsis(row.label, lambda s: text_width(s, T.body, bold=row.selected and not unnamed), avail) or row.label
    lh = text_size(label, T.body, bold=row.selected and not unnamed)[1]
    if detail:
        dh = text_size(detail, T.body)[1]
        ty = y + (h - (lh + 4 + dh)) / 2
        _show(cr, L.LEFT, ty, label, T.body, col, bold=row.selected and not unnamed, weight=lw)
        _show(cr, L.LEFT, ty + lh + 4, detail, T.body, _C("text_dim"))
        texts.append(detail)
        icy = ty + (lh + 4 + dh) / 2
    else:
        _show(cr, L.LEFT, cy - lh / 2, label, T.body, col, bold=row.selected and not unnamed, weight=lw)
        icy = cy
    icon = kind_icon(getattr(row, "value", "") or "other")
    icon_x = value_r - (chev if row.chevron else 0.0) - 14
    theme_icons.paint(cr, icon, icon_x, icy, 28, _C("text"), fit="ink")
    if row.chevron:
        _chevron_right(cr, L.chevron_x() if right is None else value_r, icy, _C("text_dim"))
    _divider(cr, y + h, right=right)


def _row_field(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    listed = c.listed
    state = c.state
    shown, hint, focused = _field_display(state, row)
    if listed:
        x, w = float(L.LEFT0), float(L.INNER0)
        rect = (x, y, w, h)
    _paint_input_box(cr, rect, focused=focused, listed=listed)
    eye = row.id in ("wifi-psk", "bt-pin", "qobuz-password")
    right_lim = (L.field_eye_rect(rect)[0] - 8) if eye else (x + w - 16)
    tx = x + 20.0
    wt = int(T.body_weight)
    tw = 0.0
    if shown:
        text = shown
        while text and text_width(text, T.title, weight=wt) > right_lim - tx - 6:
            text = text[1:]
        if text:
            lh = text_size("Ag", T.title, weight=wt)[1]
            tw = _show(cr, tx, y + (h - lh) / 2.0, text, T.title, _C("text"), weight=wt)[0]
            # Never append the raw passphrase; bullets or the visible name are fine.
            # The Qobuz e-mail is personal data too: only bullets go into the text list.
            secret_field = row.id in ("wifi-psk", "bt-pin", "qobuz-password", "qobuz-email")
            shown_secret = (
                (row.id == "wifi-psk" and getattr(state, "wifi_show_psk", True))
                or (row.id == "bt-pin" and getattr(state, "bt_show_pin", True))
                or (row.id == "qobuz-password" and getattr(state, "qobuz_show_password", False))
                or row.id == "qobuz-email"
            )
            if not secret_field or not shown_secret:
                texts.append(text)
            else:
                texts.append("•" * len(shown))
    elif hint:
        lh = text_size(hint, T.body)[1]
        _show(cr, tx, y + (h - lh) / 2.0, hint, T.body, _C("text_dim"))
        texts.append(hint)
    if focused and getattr(state, "caret_on", True):
        caret_h = min(h - 24.0, float(text_size("Ag", T.title, weight=wt)[1]))
        cx = round(tx + tw + (2.0 if shown else 0.0))
        cy = round(y + (h - caret_h) / 2.0)
        set_source(cr, _C("accent"))
        cr.rectangle(cx, cy, 2.0, round(caret_h))
        cr.fill()
    if eye:
        ex, ey, ew, eh = L.field_eye_rect(rect)
        visible = (
            getattr(state, "bt_show_pin", True) if row.id == "bt-pin"
            else getattr(state, "qobuz_show_password", False) if row.id == "qobuz-password"
            else getattr(state, "wifi_show_psk", True)
        )
        icon = "eye" if visible else "eye_off"
        theme_icons.paint(cr, icon, ex + ew / 2, ey + eh / 2, 28, _C("text"), fit="ink")


def _row_action(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    listed = c.listed
    right = c.right
    from capstan_ui.controls import draw_named_pad, uses_pads
    disabled = bool(getattr(row, "disabled", False))
    label = _label(row)   # sentence case in every theme (0.8.0)
    if L.form_action_row(row):
        # Consistent form buttons (Sign in / Cancel / Try again / Join / Pair):
        # matches Theme's Options (outlined) + Apply (primary accent fill).
        draw_theme_pad(cr, rect, label, primary=bool(row.selected), disabled=disabled)
    elif listed:
        lh = text_size(label, T.body)[1]
        col = _C("text_dim") if disabled else _C("accent_text")
        _show(cr, L.LEFT, y + (h - lh) / 2, label, T.body, col, weight=int(T.body_weight))
        _divider(cr, y + h, right=right)
    elif uses_pads():
        draw_named_pad(cr, (x, y, w, h), label, bool(row.selected) and not disabled, dimmed=disabled)
    else:
        col = _C("text_dim") if disabled else (_C("accent_text") if row.selected else _C("text"))
        lh = text_size(label, T.body, bold=True)[1]
        _show(cr, L.LEFT, y + (h - lh) / 2, label, T.body, col, bold=True)
    texts.append(label)


def _row_pad_toggle(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    from capstan_ui.controls import PAD_H, draw_named_pad, named_pad_h
    detail = _detail_text((getattr(row, "detail", "") or "").strip())
    status = (getattr(row, "status", "") or "").strip()
    # A side-by-side USB pair is half-width; help is drawn once under the row.
    pair = w < float(L.INNER_W) - 1
    if pair:
        pad_h = h  # layout already gave both pads the same height
    else:
        pad_h = max(
            float(PAD_H),
            L.row_h(),
            named_pad_h(_label(row), status=status, width=w),
        )
    draw_named_pad(
        cr, (x, y, w, pad_h), _label(row), bool(row.on),
        status=status, help=bool(row.help), chevron=False, icon_layout="ends",
        dimmed=_inactive(row),
    )
    texts.append(row.label)
    if status:
        texts.append(status)
    if detail and not pair:
        def _detail() -> None:
            _draw_usb_help_lines(
                cr, L.LEFT, y + pad_h + 4, detail, T.body, texts, width=w, max_lines=2,
            )
        _paint_dim(cr, _detail) if _inactive(row) else _detail()
    if not pair:
        _draw_usb_footer(cr, row, y + pad_h + L.detail_h(row), texts)


def _row_toggle(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    x, y, w, h = rect
    listed = c.listed
    lw = c.lw
    cy = c.cy
    # Sound-hub convention: on = warm white, bold; off = dim.
    detail = _detail_text((getattr(row, "detail", "") or "").strip())
    status = (getattr(row, "status", "") or "").strip()
    has_extra = bool(detail or status or L.usb_footer_paras(row))
    band_h = L.usb_switch_band_h(row) if has_extra else h
    band_cy = y + band_h / 2 if has_extra else cy
    lh = text_size(row.label, T.body, bold=row.on and not listed)[1]
    inactive = _inactive(row)
    # Dimmed/disabled labels use text_dim in every theme. In list style an
    # active label stays text even when the switch is off.
    lab_col = _C("text") if ((listed or row.on) and not inactive) else _C("text_dim")
    lab_bold = row.on and not listed
    if status:
        slh = text_size(status, T.body)[1]
        ty = y + (band_h - (lh + 4 + slh)) / 2
        _show(cr, L.LEFT, ty, row.label, T.body, lab_col, bold=lab_bold, weight=lw)
        _show(cr, L.LEFT, ty + lh + 4, status, T.body, _C("text_dim"))
        texts.append(status)
    else:
        _show(cr, L.LEFT, band_cy - lh / 2, row.label, T.body, lab_col, bold=lab_bold, weight=lw)
    def _switch() -> None:
        _toggle(cr, L.toggle_rect((x, y, w, band_h)), row.on)
    _paint_dim(cr, _switch) if inactive else _switch()
    if detail:
        avail = max(40.0, L.toggle_x() - 16 - L.LEFT)
        def _detail() -> None:
            _draw_usb_help_lines(
                cr, L.LEFT, y + band_h, detail, T.body, texts, width=avail, max_lines=2,
            )
        _paint_dim(cr, _detail) if inactive else _detail()
    if L.usb_footer_paras(row):
        _draw_usb_footer(cr, row, y + band_h + L.detail_h(row), texts)


def _row_choice(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    value_r = c.value_r
    listed = c.listed
    lw = c.lw
    cy = c.cy
    query = c.query
    S = c.S
    sel_bold = row.selected and not listed
    lh = text_size(row.label, T.body, bold=sel_bold)[1]
    col = _C("accent_text") if (row.selected and not listed) else _C("text")
    lx = float(L.LEFT)
    if listed:  # single choice: a radio on the left, regular-weight label
        S.paint_radio(cr, lx + S.RADIO_R, cy, bool(row.selected))
        lx += 2 * S.RADIO_R + 16.0
    if query:
        _marked(cr, lx, cy - lh / 2, row.label, query, T.body, col, bold=sel_bold)
    else:
        _show(cr, lx, cy - lh / 2, row.label, T.body, col, bold=sel_bold, weight=lw)
    if row.selected and not listed:
        _draw_check(cr, value_r - L.CHECK_SIZE / 2, cy, L.CHECK_SIZE)


def _row_slider(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    value_r = c.value_r
    listed = c.listed
    lw = c.lw
    cy = c.cy
    lh = text_size(row.label, T.body)[1]
    _show(cr, L.LEFT, cy - lh / 2, row.label, T.body, _C("text"), weight=lw)
    vwt = int(T.content_weight) if listed else None   # list values: content weight, as the player
    vw = text_width(row.value, T.body, bold=not listed, weight=vwt)
    _show(cr, value_r - vw, cy - lh / 2, row.value, T.body, _C("text_dim") if listed else _C("accent_text"),
          bold=not listed, weight=vwt)
    texts.append(row.value)
    sx, sw = L.slider_track(row)
    pct = max(0.0, min(100.0, float(row.pct)))
    fill_w = max(1.0, sw * pct / 100.0)
    set_source(cr, _C("bar_track"))
    cr.rectangle(sx, cy - 1.5, sw, 3)
    cr.fill()
    set_source(cr, _C("accent"))
    cr.rectangle(sx, cy - 1.5, fill_w, 3)
    cr.fill()
    from capstan_ui.controls import paint_slider_knob

    st = c.state
    dragging = bool(st is not None and getattr(st, "brightness_drag", None) is not None and row.id == "brightness")
    kx = sx + sw * pct / 100.0
    paint_slider_knob(cr, kx, cy, radius=7.5, color=_C("text"), dragging=dragging, halo_color=_C("accent"))


def _row_value(cr, row, rect, texts: list[str], c: _RowCtx) -> None:
    value_r = c.value_r
    listed = c.listed
    lw = c.lw
    cy = c.cy
    inactive = _inactive(row)
    lh = text_size(row.label, T.body)[1]
    lab_col = _C("text_dim") if inactive else _C("text")

    def _draw() -> None:
        _show(cr, L.LEFT, cy - lh / 2, row.label, T.body, lab_col, weight=lw)
        lines = value_lines(row.label, row.value, value_bold=row.selected and not inactive)
        if lines:
            texts.extend(lines)
            vh = text_size("Ay", T.body, bold=row.selected and not inactive)[1]
            ty = cy - vh * len(lines) / 2
            col = _C("text_dim") if (listed or inactive) else (_C("accent_text") if row.selected else _C("text"))
            vb = row.selected and not listed and not inactive
            vwt = int(T.content_weight) if listed else None   # as the player's list values (300 grey)
            for line in lines:
                vw = text_width(line, T.body, bold=vb, weight=vwt)
                _show(cr, value_r - vw, ty, line, T.body, col, bold=vb, weight=vwt)
                ty += vh

    _paint_dim(cr, _draw) if inactive else _draw()


def _draw_row(cr, row, rect, texts: list[str], *, flash: bool = False, query: str = "", right: float | None = None, state=None) -> None:
    x, y, w, h = rect
    if row.kind == "intro":
        _draw_intro(cr, row, rect, texts)
        return
    if row.kind == "gap":
        return
    if row.kind == "brand":
        _draw_brand(cr, row, rect, texts, right=right)
        return
    if row.kind == "meter":
        _draw_meter(cr, row, rect, texts, right=right)
        return
    value_r = L.value_right() if right is None else float(right)
    listed = _list()
    # list style: row labels are body weight (as on the Sound page), values stay content weight
    lw = int(T.body_weight) if listed else None
    import dataclasses
    from capstan_ui import listskin as S

    # Sentence case in every theme (0.8.0); names, addresses and countries stay as given.
    row = dataclasses.replace(row, label=_label(row), value=_value_text(row))
    c = _RowCtx(value_r=value_r, listed=listed, lw=lw, cy=y + h / 2, flash=flash, query=query,
                right=right, state=state, S=S if listed else None)
    if row.kind == "section" and listed:
        _row_section_listed(cr, row, rect, texts, c)
        return
    if row.kind == "section":
        _row_section(cr, row, rect, texts, c)
        return
    if flash:
        set_source(cr, _C("accent"), 0.14)
        if listed:
            cr.rectangle(float(L.LEFT0), y + 1, float(L.INNER0), h - 2)
        else:
            cr.rectangle(x, y + 1, w, h - 2)
        cr.fill()
    cy = y + h / 2
    texts.append(row.label)
    if row.kind == "note":
        _row_note(cr, row, rect, texts, c)
        return
    if row.kind == "scan":
        _row_scan(cr, row, rect, texts, c)
        return

    if row.kind == "wifi-net":
        _row_wifi_net(cr, row, rect, texts, c)
        return

    if row.kind == "prompt":
        _row_prompt(cr, row, rect, texts, c)
        return
    if row.kind == "passkey":
        _row_passkey(cr, row, rect, texts, c)
        return
    if row.kind == "qr":
        _row_qr(cr, row, rect, texts, c)
        return
    if row.kind == "bt-dev":
        _row_bt_dev(cr, row, rect, texts, c)
        return
    if row.kind == "field":
        _row_field(cr, row, rect, texts, c)
        return
    if row.kind == "action":
        _row_action(cr, row, rect, texts, c)
        return
    if row.kind == "toggle" and L.pad_toggle_row(row):
        _row_pad_toggle(cr, row, rect, texts, c)
        return
    if row.kind == "toggle":
        _row_toggle(cr, row, rect, texts, c)
    elif row.kind == "choice":
        _row_choice(cr, row, rect, texts, c)
    elif row.kind == "slider":
        _row_slider(cr, row, rect, texts, c)
    else:  # value / nav
        _row_value(cr, row, rect, texts, c)
    if row.help:
        _info(cr, L.help_rect(rect, row))
    if row.chevron:
        _chevron_right(cr, L.chevron_x() if right is None else value_r, cy, _C("text_dim"))
    # Keep the unplug note below the row rule, not underlined by it.
    if row.kind == "toggle" and L.usb_footer_paras(row):
        _divider(cr, y + L.usb_switch_band_h(row) + L.detail_h(row), right=right)
    else:
        _divider(cr, y + h, right=right)


def _draw_usb_help_lines(cr, x: float, y: float, para: str, font, texts: list[str], *, width: float, max_lines: int | None = None) -> float:
    """USB help: lead-in title in the primary text colour, the rest dim."""
    from .model import usb_help_lead

    lead, _rest = usb_help_lead(para)
    lines = wrap_text(para, width, font) or [para]
    if max_lines is not None:
        lines = lines[:max_lines]
    texts.extend(lines)
    dlh = text_size("Ay", font)[1]
    dy = y
    for i, line in enumerate(lines):
        if i == 0 and lead and line.startswith(lead):
            _show(cr, x, dy, lead, font, _C("text"))
            tail = line[len(lead):]
            if tail:
                _show(cr, x + text_width(lead, font), dy, tail, font, _C("text_dim"))
        else:
            _show(cr, x, dy, line, font, _C("text_dim"))
        dy += dlh
    return dy


def _draw_usb_blocks(cr, blocks, top: float, texts: list[str], *, lead: float) -> float:  # noqa: ANN001
    """USB help blocks. Lead-in titles are bright; the rest stays dim."""
    if not blocks:
        return top
    dy = top + lead
    prev = None
    for kind, para in blocks:
        if prev is not None:
            dy += L.usb_help_gap()
        dy = _draw_usb_help_lines(cr, L.LEFT, dy, para, T.body, texts, width=L.INNER_W)
        prev = kind
    return dy


def _draw_usb_footer(cr, row, top: float, texts: list[str]) -> float:  # noqa: ANN001
    """Dim unplug note under a USB control. Returns the new bottom."""
    blocks = [(k, t) for k, t in L.usb_text_blocks(row) if k != "help"]
    if not blocks:
        return top
    return _draw_usb_blocks(cr, blocks, top, texts, lead=L.usb_help_gap())


def _draw_usb_pair_help(cr, a, b, pad_bottom: float, texts: list[str]) -> float:  # noqa: ANN001
    """Dim help under a side-by-side USB pad row."""
    return _draw_usb_blocks(
        cr, L.usb_text_blocks(a, b), pad_bottom, texts, lead=L.usb_help_lead(),
    )


def _overscroll(state, is_current: bool) -> float:
    """Rubber-band offset of the current page (0 for a page in a transition)."""
    if not is_current:
        return 0.0
    try:
        return float(getattr(state, "page_overscroll", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _draw_rows(cr, rows, texts: list[str], flash: str | None = None, scroll: float = 0.0, state=None) -> float:
    cr.save()
    clip_h = max(0.0, L.rows_clip_bottom() - float(L.ROWS_TOP))
    cr.rectangle(0, L.ROWS_TOP, L.W, clip_h)
    cr.clip()
    bottom = float(L.ROWS_TOP)
    boxes = L.row_boxes(rows, scroll=scroll)
    last_in_card: set[int] = set()
    if _list():
        from capstan_ui import listskin as S

        run: list[int] = []
        for i, (row, rect) in enumerate(boxes + [(None, None)]):
            if row is not None and row.kind in L.CARD_KINDS and not L.form_action_row(row):
                run.append(i)
                continue
            if run:
                first, last = boxes[run[0]][1], boxes[run[-1]][1]
                S.paint_card(cr, (float(L.LEFT0), first[1], float(L.INNER0), last[1] + last[3] - first[1]))
                last_in_card.add(run[-1])
                run = []
    global _NO_DIVIDER
    for i, (row, rect) in enumerate(boxes):
        _NO_DIVIDER = i in last_in_card
        _draw_row(cr, row, rect, texts, flash=(flash == row.id), state=state)
        _NO_DIVIDER = False
        bottom = rect[1] + rect[3]
        if (
            i + 1 < len(boxes)
            and getattr(row, "id", "") == "usb-data"
            and getattr(boxes[i + 1][0], "id", "") == "usb-dac"
            and abs(boxes[i + 1][1][1] - rect[1]) < 0.5
        ):
            bottom = _draw_usb_pair_help(cr, row, boxes[i + 1][0], rect[1] + rect[3], texts)
    cr.restore()
    return bottom


def help_layout(title: str, body: str) -> dict:
    """Lines for a help sheet at body size; a long text scrolls (help_scroll
    with a vertical drag). Never cut."""
    x, y, w, h = L.help_sheet_rect()
    title_h = text_size(title, T.title, bold=True)[1]
    body_y = y + L.SHEET_PAD + title_h + 20
    close_top = y + h - L.CLOSE_H
    body_h = close_top - body_y - L.BODY_GAP
    body_w = w - 2 * L.SHEET_PAD
    size = T.body
    # Licence texts keep their own line breaks as paragraph breaks.
    text = "\n\n".join(p.replace("\n", " ") for p in (body or "").split("\n\n"))
    lines = wrap_text(text, body_w, size)
    line_h = text_size("Ay", size)[1] + 8
    content = sum(line_h / 2 if not ln else line_h for ln in lines)
    return {"lines": lines, "size": size, "line_h": line_h, "body_x": x + L.SHEET_PAD,
            "body_y": body_y, "body_w": body_w, "body_h": body_h,
            "max_scroll": max(0.0, content - body_h), "close_top": close_top}


def _draw_help(cr, state) -> None:
    from .help import help_body, help_title

    topic = state.help_topic or ""
    title = _sheet_text(help_title(topic), topic)
    join = bool(getattr(state, 'wifi_join_available', False) and not getattr(state, 'wifi_join_denied', False))
    pairing = bool(getattr(state, 'bt_pair_available', False) and not getattr(state, 'bt_pair_denied', False))
    body = help_body(topic, state.about, wifi_join=join, bt_pair=pairing)
    if not title:
        return
    set_source(cr, _C("bg"), 0.6)
    cr.paint()
    x, y, w, h = L.help_sheet_rect()
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, RADIUS)
    set_source(cr, _C("surface"))
    cr.fill_preserve()
    set_source(cr, _C("frame"))
    cr.set_line_width(BORDER_THIN)
    cr.stroke()
    _show(cr, x + L.SHEET_PAD, y + L.SHEET_PAD, title, T.title, _C("text"), bold=True)
    lay = help_layout(title, body)
    close_top = lay["close_top"]
    set_source(cr, _C("text_dim"))
    cr.set_line_width(BORDER_THIN)
    cr.move_to(x + L.SHEET_PAD, close_top)
    cr.line_to(x + w - L.SHEET_PAD, close_top)
    cr.stroke()
    close = _sheet_text("close")
    cw = text_width(close, T.body, bold=True)
    ch = text_size(close, T.body, bold=True)[1]
    _show(cr, x + (w - cw) / 2, L.close_label_y(close_top, ch), close, T.body, _C("accent_text"), bold=True)
    scroll = max(0.0, min(float(state.help_scroll or 0.0), lay["max_scroll"]))
    state.help_scroll = scroll
    cr.save()
    cr.rectangle(lay["body_x"], lay["body_y"], lay["body_w"], lay["body_h"])
    cr.clip()
    ty = lay["body_y"] - scroll
    for line in lay["lines"]:
        if not line:
            ty += lay["line_h"] / 2
            continue
        _show(cr, lay["body_x"], ty, line, lay["size"], _C("text"))
        ty += lay["line_h"]
    cr.restore()
    check_no_ellipsis([title, close, *lay["lines"]], "settings help")


def header_battery(state) -> str | None:
    sys = state.effective_system() if hasattr(state, "effective_system") else {}
    pct = sys.get("battery_pct")
    if pct is None:
        return None
    try:
        return f"{int(pct)}%"
    except (TypeError, ValueError):
        return None


# --- theme page: carousel of cached player previews + appearance ---------------

def _theme_desc(rec: ThemeRecord | None) -> str:
    if rec is not None and rec.modes:
        names = list(rec.modes)
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"{rec.name} comes in {joined}"
    return "Swipe to preview a theme, then apply"


def _thumb_source(state, rec: ThemeRecord, mode: str | None):  # noqa: ANN001
    getter = getattr(state, "theme_thumb", None)
    p = getter(rec, mode) if getter else None
    return p or rec.preview


def _paint_preview(cr, state, rec: ThemeRecord, mode: str | None, x, y, w, h, radius) -> None:  # noqa: ANN001
    cr.save()
    cr.new_path()
    draw_round_rect(cr, x, y, w, h, radius)
    cr.clip()
    set_source(cr, _C("bg"))
    cr.paint()
    src = _thumb_source(state, rec, mode)
    surf = _scaled_png(Path(src), int(round(w)), int(round(h))) if src else None
    if surf is not None:
        cr.set_source_surface(surf, x + (w - surf.get_width()) / 2, y + (h - surf.get_height()) / 2)
        cr.paint()
    else:
        _draw_fallback(cr, rec, x, y, w, h)
    cr.restore()


def _ring(cr, x, y, w, h, radius, color, width) -> None:
    cr.new_path()
    draw_round_rect(cr, x + width / 2, y + width / 2, w - width, h - width, max(0.0, radius - width / 2))
    set_source(cr, color)
    cr.set_line_width(width)
    cr.stroke()


def _centered(cr, cx, y, text, size, color, bold=False, weight=None) -> float:
    tw, th = text_size(text, size, bold=bold)
    _show(cr, cx - tw / 2, y, text, size, color, bold=bold, weight=weight)
    return th


def _draw_theme_page(cr, state, texts: list[str]) -> None:  # noqa: ANN001
    themes = list(state.themes)
    focus = state.theme_index() if hasattr(state, "theme_index") else 0
    drag = float(getattr(state, "theme_drag", 0.0) or 0.0)
    geo = L.theme_geometry(themes, focus, drag)
    cur = themes[focus] if themes else None
    desc = _theme_desc(cur)
    big = L.large_title() or _list()
    _show(cr, L.LEFT0 + 4 if big else L.LEFT, geo["desc_y"], desc, T.body, _C("text_dim"),
          weight=int(T.content_weight) if big else None)   # description role, as the player's
    texts.append(desc)
    if state.error:
        lines = wrap_text(state.error, L.INNER_W, T.body)
        lh = text_size("Ay", T.body)[1]
        ty = geo["desc_y"] + lh + 4
        for line in lines[:1]:
            _show(cr, L.LEFT0 + 4 if _list() else L.LEFT, ty, line, T.body, _C("text_dim"))
        texts.extend(lines[:1])
    card_w, card_h = geo["card"]
    cx = L.W / 2.0
    accent, frame = _C("accent"), _C("frame")
    radius = float(L.CARD_RADIUS)
    cr.save()
    cr.rectangle(0, geo["content_top"] - 8, L.W, card_h + geo["name_h"] + 24)
    cr.clip()
    for tid, _i, (x, y, w, h) in geo["cards"]:
        rec = next(t for t in themes if t.id == tid)
        d = min(1.0, abs((x + w / 2) - cx) / geo["step"])
        mode = state.draft_mode(rec) if hasattr(state, "draft_mode") else rec.mode
        _paint_preview(cr, state, rec, mode, x, y, w, h, radius)
        if d > 0:
            set_source(cr, _C("bg"), 0.55 * d)
            cr.new_path()
            draw_round_rect(cr, x, y, w, h, radius)
            cr.fill()
        if d < 0.5:
            _ring(cr, x, y, w, h, radius, accent, 3.0)
        else:
            _ring(cr, x, y, w, h, radius, frame, BORDER_THIN)
        selected = d < 0.5
        lines = _fit_lines(rec.name, w + L.CARD_GAP - 8, T.body, L.NAME_LINES)
        ty = geo["name_y"]
        for line in lines:
            ty += _centered(cr, x + w / 2, ty, line, T.body,
                            _C("text") if selected else _C("text_dim"), bold=selected)
        texts.extend(lines)
    cr.restore()
    for i, (dx, dy) in enumerate(geo["dots"]):
        set_source(cr, accent if i == focus else _C("text_dim"), 1.0 if i == focus else 0.45)
        cr.new_path()
        cr.arc(dx, dy, 4.0, 0, 6.283185307179586)
        cr.fill()
    if geo.get("options") is not None:
        draw_theme_pad(cr, geo["options"], "options")
        texts.append("options")
    if geo.get("apply") is not None:
        pending = bool(getattr(state, "theme_pending", lambda: True)())
        draw_theme_pad(cr, geo["apply"], "apply", primary=True, disabled=not pending)
        texts.append("apply")


def draw_theme_pad(cr, rect, label: str, *, primary: bool = False, disabled: bool = False,  # noqa: ANN001
                   pressed: bool = False) -> None:
    """The theme pages' pads, one look in every theme (the shade's pad style):
    options is an outlined pad; apply is the primary pad, filled with the theme
    accent (gold) and an on-accent label. Pressed: an outlined pad fills gold;
    the already-gold apply gets the press ring. Disabled apply (nothing to
    change): outlined and dimmed, not tappable."""
    from capstan_ui.controls import action_button_radius, draw_action_button, paint_press_ring

    from capstan_ui import listskin as S

    label = S.sentence(label)        # sentence case in every theme (0.8.0)
    if primary and not disabled:
        draw_action_button(cr, rect, label, pressed=True)
        if pressed:
            paint_press_ring(cr, rect, min(action_button_radius(), rect[3] / 2))
        return
    draw_action_button(cr, rect, label, pressed=pressed and not disabled)
    if disabled:
        x, y, w, h = rect
        set_source(cr, _C("bg"), 0.55)
        cr.new_path()
        cr.rectangle(x - 2, y - 2, w + 4, h + 4)
        cr.fill()


def _draw_theme_options_apply(cr, state, texts: list[str]) -> None:  # noqa: ANN001
    """The options page's apply: a page-level primary pad at the carousel's
    apply rect (layout.theme_apply_rect), outside every group card."""
    themes = getattr(state, "themes", None) or []
    if not themes or not hasattr(state, "theme_index"):
        return
    rect = L.theme_apply_rect(themes, state.theme_index())
    if rect is None:
        return
    pending = bool(getattr(state, "theme_pending", lambda: False)())
    draw_theme_pad(cr, rect, "apply", primary=True, disabled=not pending)
    texts.append("apply")


def _draw_wallpaper_page(cr, state, texts: list[str]) -> None:  # noqa: ANN001
    """The wallpaper picker: the centred theme's wallpapers as portrait
    thumbnails with their names, three to a row. The one in effect gets the
    theme accent ring and check (gold in modern), as the carousel's selection."""
    from .themes import wallpaper_thumb_file

    getter = getattr(state, "wallpaper_choices", None)
    opts, chosen = getter() if getter else ((), None)
    if not opts:
        msg = "This theme has one wallpaper"
        _show(cr, L.LEFT, L.wallpaper_geometry(0)["top"], msg, T.body, _C("text_dim"))
        texts.append(msg)
        return
    rec = state.focused_theme() if hasattr(state, "focused_theme") else None
    geo = L.wallpaper_geometry(len(opts))
    radius = geo["radius"]
    accent, frame = _C("accent"), _C("frame")
    for (_i, (x, y, w, h)), opt in zip(geo["cells"], opts):
        selected = opt.id == chosen
        cr.save()
        cr.new_path()
        draw_round_rect(cr, x, y, w, h, radius)
        cr.clip()
        set_source(cr, _C("surface"))
        cr.paint()
        src = wallpaper_thumb_file(rec, opt.id)
        surf = _scaled_png(src, int(round(w)), int(round(h))) if src is not None else None
        if surf is not None:
            cr.set_source_surface(surf, x + (w - surf.get_width()) / 2, y + (h - surf.get_height()) / 2)
            cr.paint()
        cr.restore()
        if selected:
            _ring(cr, x, y, w, h, radius, accent, 3.0)
            size = 30.0
            _draw_check(cr, x + w - size / 2 - 10, y + size / 2 + 10, size)
        else:
            _ring(cr, x, y, w, h, radius, frame, BORDER_THIN)
        lines = _fit_lines(opt.name, geo["cell_w"] - 4, T.body, L.NAME_LINES)
        ty = y + h + 10
        for line in lines:
            ty += _centered(cr, x + w / 2, ty, line, T.body,
                            _C("text") if selected else _C("text_dim"), bold=selected)
        texts.extend(lines)


_PULSE_ALPHAS = (1.0, 0.78, 0.52, 0.34, 0.52, 0.78)


def _draw_pending_indicator(cr, state, texts: list[str]) -> None:
    """Restrained pulsing accent dot + label in the header while a hardware action is in flight."""
    if not hasattr(state, "pending_action_label"):
        return
    label = state.pending_action_label()
    if not label:
        return
    import math

    phase = int(getattr(state, "pulse_phase", 0)) % len(_PULSE_ALPHAS)
    alpha = _PULSE_ALPHAS[phase]
    acc = _C("accent")
    r = 5.0
    tw, th = text_size(label, T.body)
    right = float(L.RIGHT)
    cy = 48.0 if _list() else 42.0
    lx = right - tw
    dx = lx - 12.0 - r
    cr.save()
    cr.new_path()
    cr.set_source_rgba(acc[0], acc[1], acc[2], alpha)
    cr.arc(dx, cy, r, 0.0, 2.0 * math.pi)
    cr.fill()
    _show(cr, lx, cy - th / 2.0, label, T.body, _C("accent_text"))
    cr.restore()
    texts.append(label)


def _draw_pull_refresh_indicator(cr, state, gap: float, texts: list[str]) -> None:
    """Pull-to-scan ring + label centred in the rubber-band gap on Wi-Fi / Bluetooth."""
    radio = state.can_pull_refresh() if hasattr(state, "can_pull_refresh") else None
    if not radio or gap <= 6.0:
        return
    import math

    import cairo
    from capstan_ui.scroll import rubber_band_inverse

    pull_px = float(getattr(state, "PULL_REFRESH_PX", 90.0))
    scanning = bool((getattr(state, "scanning", None) or {}).get(radio))
    armed = bool(getattr(state, "pull_refresh_armed", False)) and not scanning
    frac = 1.0 if scanning else min(1.0, rubber_band_inverse(gap) / pull_px)
    fade = max(0.0, min(1.0, (gap - 6.0) / 28.0))
    label = "Scanning" if scanning else ("Release to scan" if armed else "Pull to scan")
    r = max(4.0, min(11.0, gap / 2.0 - 4.0))
    cy = float(L.ROWS_TOP) + gap / 2.0
    tw, th = text_size(label, T.body)
    ring_w = r * 2.0
    total_w = ring_w + 12.0 + tw
    x0 = (float(L.W) - total_w) / 2.0
    cx = x0 + r

    cr.save()
    cr.rectangle(0, float(L.ROWS_TOP), float(L.W), gap)
    cr.clip()
    # Subtle track ring
    dim = _C("text_dim")
    acc = _C("accent") if (armed or scanning) else dim
    cr.set_line_width(2 * BORDER_THIN)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_source_rgba(dim[0], dim[1], dim[2], 0.30 * fade)
    cr.arc(cx, cy, r, 0.0, 2.0 * math.pi)
    cr.stroke()
    # Progress arc (matches Library's pull_indicator)
    top = -math.pi / 2.0
    sweep = 2.0 * math.pi * (0.75 if scanning else max(0.05, frac))
    cr.set_source_rgba(acc[0], acc[1], acc[2], 0.95 * fade)
    cr.arc(cx, cy, r, top, top + sweep)
    cr.stroke()
    # Label beside ring
    col = (*acc[:3], 0.95 * fade) if armed else (*dim[:3], 0.90 * fade)
    _show(cr, x0 + ring_w + 12.0, cy - th / 2.0, label, T.body, col)
    cr.restore()
    texts.append(label)


def draw_settings(cr, state, *, battery: str | None = None, page: str | None = None) -> None:
    """Draw a page (default: the top of the stack): header, rows or theme
    grid, the rollback note, home indicator, and the help sheet when open.
    Every page except the hub has a back chevron."""
    from .pages import HUB, title_for

    current = getattr(state, "page", "theme")
    page = page or current
    is_current = page == current
    back = page != HUB
    title = title_for(page, state)
    if battery is None:
        battery = header_battery(state)
    large = page == "theme" and L.large_title()
    from capstan_ui import listskin as S

    from .pages import TITLES
    # Sentence case in every theme (0.8.0). A network / device name stays as the
    # device gave it; the plain fallback title is sentence case.
    if page not in L.WIFI_NAME_PAGES or title == TITLES.get(page):
        title = _PLAIN_LABEL.get(title.strip().lower(), S.sentence(title))
    if _list():
        # Speakers style: big bold title + grey description, back arrow only on subpages
        geo = L.list_header(page, title, back=back)
        if page == "theme":
            geo = dict(geo, desc_lines=[])   # the theme page draws its own, dynamic description
        S.paint_header(cr, geo)
    elif large:
        title = title[:1].upper() + title[1:]
        _chrome_large(cr, title, battery=battery)
    else:
        _chrome(cr, title, battery=battery, back=back)
    texts: list[str] = [title]
    if is_current:
        _draw_pending_indicator(cr, state, texts)
    if page == "theme":
        _draw_theme_page(cr, state, texts)
        bottom = None
    else:
        rows = state.rows(page) if hasattr(state, "rows") else []
        scroll = float(getattr(state, "page_scroll", 0.0) or 0.0) if is_current else 0.0
        if page == L.COUNTRY_PAGE:
            max_s = L.country_max_scroll(state, rows)
            scroll = max(0.0, min(scroll, max_s))
            if is_current and hasattr(state, "page_scroll"):
                state.page_scroll = scroll
            _draw_search_field(cr, state, texts)
            _draw_country_rows(cr, state, rows, texts, scroll + _overscroll(state, is_current))
            names = [r.label for r in rows
                     if r.id.startswith("country:") and r.id not in ("country:auto", "country:00")]
            _draw_rail(cr, state, names)
            bottom = L.country_clip_bottom(state)
        else:
            max_s = L.max_scroll(rows)
            note = getattr(state, "note", None)
            if note:
                n_lines = wrap_text(note, L.INNER_W, T.body)
                n_h = text_size("Ay", T.body)[1] * len(n_lines) + 20
                max_s = max(max_s, max(0.0, L.rows_bottom(rows) + n_h - L.rows_clip_bottom()))
            scroll = max(0.0, min(scroll, max_s))
            if is_current and hasattr(state, "page_scroll"):
                state.page_scroll = scroll
            over = _overscroll(state, is_current)
            scroll += over   # rubber band: a pure translation
            bottom = _draw_rows(cr, rows, texts, getattr(state, "flash", None) if is_current else None, scroll=scroll, state=state)
            if is_current and over < -6.0:
                _draw_pull_refresh_indicator(cr, state, -over, texts)
            if page == "about" and scroll == 0.0:
                _draw_about_intro(cr, rows, texts)
        if page == L.THEME_OPTIONS_PAGE_ID:
            _draw_theme_options_apply(cr, state, texts)
        elif page == L.WALLPAPER_PAGE_ID:
            _draw_wallpaper_page(cr, state, texts)
    note = getattr(state, "note", None)
    if note:
        lines = wrap_text(note, L.INNER_W, T.body)
        lh = text_size("Ay", T.body)[1]
        y = ((L.rows_bottom(rows) + 20) - scroll) if bottom is not None else L.GRID_BOTTOM - 36 - lh * (len(lines) - 1)
        cr.save()
        if bottom is not None:
            cr.rectangle(0, L.ROWS_TOP, L.W, max(0.0, L.rows_clip_bottom() - float(L.ROWS_TOP)))
            cr.clip()
        for line in lines:
            _show(cr, L.LEFT, y, line, T.body, _C("text_dim"))
            y += lh
        cr.restore()
        texts.extend(lines)
    draw_home_indicator(cr)
    if is_current and getattr(state, "help_topic", None):
        _draw_help(cr, state)
    check_no_ellipsis([t for t in texts if t], "settings")


def settings_frame_key(state, *, battery: str | None = None, page: str | None = None) -> tuple:
    """Freshness key for a pre-rendered page: everything the frame shows."""
    try:
        from capstan_ui.controls import layout_signature
        tid = str(theme.current().id or "")
        layout = layout_signature()
    except Exception:
        tid = ""
        layout = ("toggle", 0)
    current = getattr(state, "page", None)
    page = page or current
    is_current = page == current
    themes = tuple(
        (getattr(t, "id", None), bool(getattr(t, "current", False)), getattr(t, "preview", None),
         getattr(t, "mode", None))
        for t in (getattr(state, "themes", None) or [])
    )
    rows = tuple(state.rows(page)) if hasattr(state, "rows") and page != "theme" else ()
    if battery is None and hasattr(state, "effective_system"):
        battery = header_battery(state)
    return (
        tid,
        layout,
        page,
        getattr(state, "error", None) if page == "theme" else None,
        getattr(state, "note", None),
        getattr(state, "help_topic", None) if is_current else None,
        getattr(state, "help_scroll", None) if is_current else None,
        getattr(state, "page_scroll", None) if is_current else None,
        getattr(state, "flash", None) if is_current else None,
        getattr(state, "search_query", None) if is_current else None,
        getattr(state, "search_focused", None) if is_current else None,
        getattr(state, "rail_letter", None) if is_current else None,
        (getattr(state, "brightness_drag", None) is not None) if is_current else False,
        battery,
        themes if page == "theme" else (),
        (state.theme_index(), round(float(state.theme_drag), 1), tuple(sorted((k, str(v)) for k, v in state.theme_thumbs.items())),
         tuple(sorted((k, tuple(sorted(v.items()))) for k, v in (getattr(state, "theme_draft", None) or {}).items())),
         bool(getattr(state, "theme_pending", lambda: False)())) if page in ("theme", L.THEME_OPTIONS_PAGE_ID) and hasattr(state, "theme_index") else (),
        rows,
        state.wallpaper_key() if page == L.WALLPAPER_PAGE_ID and hasattr(state, "wallpaper_key") else (),
        getattr(state, "wifi_field", None) if is_current else None,
        getattr(state, "wifi_show_psk", None) if is_current else None,
        len(getattr(state, "_wifi_psk", "") or "") if is_current else None,
        getattr(state, "wifi_other_ssid", None) if is_current else None,
        getattr(state, "wifi_join_phase", None) if is_current else None,
        getattr(state, "wifi_join_error", None) if is_current else None,
        getattr(state, "bt_pair_available", None) if is_current else None,
        getattr(state, "bt_phase", None) if is_current else None,
        getattr(state, "bt_error", None) if is_current else None,
        getattr(state, "bt_passkey", None) if is_current else None,
        getattr(state, "bt_show_pin", None) if is_current else None,
        getattr(state, "bt_field", None) if is_current else None,
        len(getattr(state, "_bt_pin", "") or "") if is_current else None,
        getattr(state, "qobuz_field", None) if is_current else None,
        getattr(state, "qobuz_show_password", None) if is_current else None,
        len(getattr(state, "_qobuz_pw", "") or "") if is_current else None,
        hash(getattr(state, "_qobuz_email", "") or "") if is_current else None,
        (bool(getattr(state, "caret_on", True))
         if is_current and (getattr(state, "search_focused", False) or getattr(state, "wifi_field", "")
                            or getattr(state, "bt_field", "") or getattr(state, "qobuz_field", ""))
         else None),
        ((state.pending_action_label(), int(getattr(state, "pulse_phase", 0)) % 6)
         if is_current and hasattr(state, "pending_action_label") and state.pending_action_label()
         else None),
        tuple((d.get("address"), d.get("name"), d.get("connected"), d.get("kind")) for d in (getattr(state, "bt_paired", None) or [])),
        tuple((d.get("address"), d.get("name"), d.get("kind")) for d in (getattr(state, "bt_scan", None) or [])),
    )


def capture_settings_frame(state, cache=None, *, battery: str | None = None, page: str | None = None):
    """Draw a page into a 720x1280 ARGB cache (about 3.7 MB)."""
    from capstan_ui.framecache import FrameCache

    if cache is None:
        cache = FrameCache()
    cache.capture(
        lambda cr: draw_settings(cr, state, battery=battery, page=page),
        key=settings_frame_key(state, battery=battery, page=page),
    )
    return cache


def paint_settings_frame(cr, state, cache, *, battery: str | None = None) -> bool:  # noqa: ANN001
    """Blit the cached current page when the key still matches."""
    if cache is None or not cache.valid(settings_frame_key(state, battery=battery)):
        return False
    return cache.paint(cr)


class FramePool:
    """Pre-rendered frames for the hub and the most recent pages (LRU).

    Each frame is one FrameCache (about 3.7 MB). The hub is always kept;
    up to `recent` other pages are kept besides it.
    """

    def __init__(self, recent: int = 3) -> None:
        from capstan_ui.framecache import FrameCache

        self._FrameCache = FrameCache
        self.recent = int(recent)
        self.frames: dict[str, object] = {}
        self.order: list[str] = []

    def get(self, page: str):
        cache = self.frames.get(page)
        if cache is None:
            cache = self._FrameCache()
            self.frames[page] = cache
        if page in self.order:
            self.order.remove(page)
        self.order.append(page)
        others = [p for p in self.order if p != "hub"]
        while len(others) > self.recent:
            drop = others.pop(0)
            self.order.remove(drop)
            self.frames.pop(drop, None)
        return cache

    def pages(self) -> list[str]:
        return list(self.order)

    def clear(self) -> None:
        self.frames.clear()
        self.order.clear()
