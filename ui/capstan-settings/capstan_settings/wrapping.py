"""Word wrap for Settings text at a given size and width: never shortens,
breaks an over-long word only after the given characters. Measurement only;
layout and render both use it."""
from __future__ import annotations

from capstan_ui.text import text_width


def _split_long(word: str, width: float, size: int, bold: bool, break_chars: str) -> list[str]:
    """Break one over-long word after '-' or '/' so it can wrap; never cut."""
    if not break_chars or text_width(word, size, bold=bold) <= width:
        return [word]
    parts, cur = [], ""
    for ch in word:
        cur += ch
        if ch in break_chars:
            parts.append(cur)
            cur = ""
    if cur:
        parts.append(cur)
    out, line = [], ""
    for part in parts:
        if line and text_width(line + part, size, bold=bold) > width:
            out.append(line)
            line = part
        else:
            line += part
    if line:
        out.append(line)
    return out


def wrap_text(text: str, width: float, size: int, *, bold: bool = False, break_chars: str = "") -> list[str]:
    """Word wrap; never shortens. Blank lines separate paragraphs."""
    out: list[str] = []
    for i, para in enumerate((text or "").split("\n\n")):
        if i:
            out.append("")
        cur = ""
        words: list[str] = []
        for word in para.split():
            words.extend(_split_long(word, width, size, bold, break_chars))
        for word in words:
            sep = "" if cur.endswith(tuple(break_chars)) and break_chars else " "
            trial = word if not cur else f"{cur}{sep}{word}"
            if cur and text_width(trial, size, bold=bold) > width:
                out.append(cur)
                cur = word
            else:
                cur = trial
        if cur:
            out.append(cur)
    return out
