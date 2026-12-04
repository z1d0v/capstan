"""Tab-bar icons shipped with the player.

Original SVGs live in ``tab_icons/`` (viewBox 0 0 24 24, currentColor).
They are painted at the dock icon size with the theme stroke token
(2 design px after scale) and a caller-supplied colour (GOLD / MUTED).
"""
from __future__ import annotations

import math
import re
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

import cairo

from capstan_ui.style import STROKE, set_source

ICON_DIR = Path(__file__).resolve().parent / "tab_icons"
TAB_NAMES = ("player", "sound", "search", "library")

_CMD = re.compile(r"([MmLlHhVvCcZz])|([-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?)")
_ARGC = {"M": 2, "L": 2, "C": 6, "H": 1, "V": 1, "Z": 0}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if tag else tag


def _floats(*vals: str | None) -> list[float]:
    out: list[float] = []
    num = re.compile(r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")
    for v in vals:
        if v is None or v == "":
            continue
        out.extend(float(m.group(0)) for m in num.finditer(v))
    return out


def _path_commands(d: str):
    tokens = [m.group(0) for m in _CMD.finditer(d or "")]
    i = 0
    cmd = "M"
    while i < len(tokens):
        t = tokens[i]
        if t.isalpha():
            cmd = t
            i += 1
        n = _ARGC.get(cmd.upper(), 0)
        if cmd.upper() == "Z":
            yield cmd, ()
            continue
        nums: list[float] = []
        while i < len(tokens) and not tokens[i].isalpha() and len(nums) < n:
            nums.append(float(tokens[i]))
            i += 1
        if len(nums) < n:
            break
        yield cmd, tuple(nums)
        if cmd == "M":
            cmd = "L"
        elif cmd == "m":
            cmd = "l"


def _trace_path(cr: cairo.Context, d: str) -> None:
    cx = cy = sx = sy = 0.0
    for cmd, n in _path_commands(d):
        rel = cmd.islower()
        op = cmd.upper()
        if op == "M":
            x, y = n
            if rel:
                x += cx
                y += cy
            cr.move_to(x, y)
            cx, cy = x, y
            sx, sy = x, y
        elif op == "L":
            x, y = n
            if rel:
                x += cx
                y += cy
            cr.line_to(x, y)
            cx, cy = x, y
        elif op == "H":
            x = n[0] + (cx if rel else 0.0)
            cr.line_to(x, cy)
            cx = x
        elif op == "V":
            y = n[0] + (cy if rel else 0.0)
            cr.line_to(cx, y)
            cy = y
        elif op == "C":
            a, b, c, d_, e, f = n
            if rel:
                a, b, c, d_, e, f = a + cx, b + cy, c + cx, d_ + cy, e + cx, f + cy
            cr.curve_to(a, b, c, d_, e, f)
            cx, cy = e, f
        elif op == "Z":
            cr.close_path()
            cx, cy = sx, sy


def _paint_element(cr: cairo.Context, el: ET.Element, color) -> None:
    tag = _local(el.tag)
    fill = (el.get("fill") or "").strip()
    stroke = (el.get("stroke") or "").strip()
    do_fill = fill not in ("", "none")
    do_stroke = stroke != "none"
    if not stroke and not do_fill:
        do_stroke = True
    if stroke == "none":
        do_stroke = False

    cr.new_path()
    if tag == "path":
        _trace_path(cr, el.get("d") or "")
    elif tag == "circle":
        vals = _floats(el.get("cx"), el.get("cy"), el.get("r"))
        if len(vals) == 3:
            cr.arc(vals[0], vals[1], vals[2], 0, 2 * math.pi)
    elif tag == "ellipse":
        vals = _floats(el.get("cx"), el.get("cy"), el.get("rx"), el.get("ry"))
        if len(vals) == 4:
            cx, cy, rx, ry = vals
            cr.save()
            cr.translate(cx, cy)
            cr.scale(max(rx, 1e-6), max(ry, 1e-6))
            cr.arc(0, 0, 1, 0, 2 * math.pi)
            cr.restore()
    elif tag == "rect":
        vals = _floats(el.get("x"), el.get("y"), el.get("width"), el.get("height"))
        rr = _floats(el.get("rx") or "0")
        if len(vals) == 4:
            x, y, w, h = vals
            r = rr[0] if rr else 0.0
            if r <= 0:
                cr.rectangle(x, y, w, h)
            else:
                from capstan_ui.style import draw_round_rect
                draw_round_rect(cr, x, y, w, h, r)
    elif tag == "line":
        vals = _floats(el.get("x1"), el.get("y1"), el.get("x2"), el.get("y2"))
        if len(vals) == 4:
            cr.move_to(vals[0], vals[1])
            cr.line_to(vals[2], vals[3])
    else:
        return

    if do_fill:
        set_source(cr, color)
        if do_stroke:
            cr.fill_preserve()
        else:
            cr.fill()
    if do_stroke:
        set_source(cr, color)
        cr.stroke()


_WARNED: set[str] = set()


def _warn_once(name: str, exc: Exception) -> None:
    if name not in _WARNED:
        _WARNED.add(name)
        print(f"capstan-ui: tab icon {name!r} unavailable: {exc}", file=sys.stderr)


@lru_cache(maxsize=8)
def _tree(name: str) -> ET.Element:
    path = ICON_DIR / f"{name}.svg"
    return ET.parse(path).getroot()


def paint(cr: cairo.Context, name: str, cx: float, cy: float, size: float, color) -> None:
    """Paint a shipped tab SVG centred at (cx, cy), size design px, theme colour."""
    if name not in TAB_NAMES:
        raise ValueError(f"unknown tab icon {name!r}")
    scale = float(size) / 24.0
    try:
        root = _tree(name)
    except (OSError, ET.ParseError) as exc:
        # A missing or broken icon must never take the whole dock down.
        _warn_once(name, exc)
        return
    cr.save()
    cr.new_path()
    cr.translate(cx, cy)
    cr.scale(scale, scale)
    cr.translate(-12, -12)
    cr.set_line_width(float(STROKE) / scale)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for el in root.iter():
        if el is root:
            continue
        if _local(el.tag) in {"path", "circle", "ellipse", "rect", "line"}:
            _paint_element(cr, el, color)
    cr.restore()


def _retheme() -> None:
    _tree.cache_clear()
