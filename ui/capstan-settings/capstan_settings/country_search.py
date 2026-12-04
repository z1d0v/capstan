"""Country picker search and A–Z jump. Pure functions: no I/O, no GTK.

Matching is case- and accent-insensitive, and looks at both the English
name and the ISO 3166 alpha-2 code. Short query words (one or two
letters) only match at the start of a name word, or as a prefix of the
code, so "de" hits Germany and Denmark but not Sweden.
"""
from __future__ import annotations

import string
import unicodedata

LETTERS = tuple(string.ascii_uppercase)
MIN_INNER = 3


def fold(text: str) -> str:
    """NFKD, strip combining marks, casefold (emiliana finds Emilíana)."""
    out: list[str] = []
    for ch in text or "":
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        out.append(base.casefold())
    return "".join(out)


def tokens(query: str) -> list[str]:
    return fold(" ".join((query or "").split())).split()


def _word_start(s: str, i: int) -> bool:
    return i == 0 or not s[i - 1].isalnum()


def _name_hit(folded_name: str, tok: str) -> bool:
    i = folded_name.find(tok)
    while i >= 0:
        if _word_start(folded_name, i):
            return True
        if len(tok) >= MIN_INNER:
            return True
        i = folded_name.find(tok, i + 1)
    return False


def _code_hit(folded_code: str, tok: str) -> bool:
    if not tok:
        return False
    if folded_code.startswith(tok):
        return True
    return len(tok) >= MIN_INNER and tok in folded_code


def matches(code: str, name: str, query: str) -> bool:
    """True when every query word hits the name or the ISO code."""
    toks = tokens(query)
    if not toks:
        return True
    folded_name, folded_code = fold(name), fold(code)
    return all(_name_hit(folded_name, tok) or _code_hit(folded_code, tok) for tok in toks)


def country_letter(name: str) -> str:
    """A–Z of the folded name, or '#' if it does not start with a letter."""
    for ch in fold(name):
        if ch.isalpha():
            return ch.upper()
    return "#"


def first_index_for_letter(names: list[str], letter: str) -> int | None:
    """First name whose letter is `letter`, else the next letter after it."""
    if not names:
        return None
    want = (letter or "").upper()[:1]
    if not want:
        return None
    keys = [country_letter(n) for n in names]
    for i, k in enumerate(keys):
        if k == want:
            return i
    for i, k in enumerate(keys):
        if k != "#" and k > want:
            return i
    return len(names) - 1


def letters_present(names: list[str]) -> set[str]:
    return {country_letter(n) for n in names if country_letter(n) in LETTERS}
