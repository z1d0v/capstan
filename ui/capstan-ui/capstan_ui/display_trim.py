#!/usr/bin/env python3
"""Display-only album and track name trim (canonical: capstan_ui.display_trim).

MPD tags and files stay unchanged. The UI shows the trimmed form everywhere
(including the album info page). Search still matches the original name as
well as the trimmed form. MPRIS metadata keeps the original tags.

Album names keep Deluxe and Anniversary mentions, and still strip quality,
remaster, year-mix, reissue, edition years, disc numbers and (Mono).
Track names strip all of those, deluxe, anniversary and bonus included.
"""
from __future__ import annotations

import os

import re
from dataclasses import dataclass, field
from capstan_ui import config as _config

DASH_CHARS = r"\-\u2013\u2014"

# Protect these before splitting a segment on "/".
# Sample-rate/bit-depth like 96/24 or 24/96 — not "Take 1 / 2023".
_RATE = r"(?:44(?:\.1)?|48|88(?:\.2)?|96|176(?:\.4)?|192|352(?:\.8)?|384)"
_BITS = r"(?:16|24|32)"
_RATIO_CORE = rf"(?:{_RATE}\s*/\s*{_BITS}|{_BITS}\s*/\s*{_RATE})"
_PROTECT = [
    re.compile(r"\bmix\s*/\s*master\b", re.I),
    re.compile(_RATIO_CORE, re.I),
]

# "96/24", "24/96", "88.2/24"
_RATIO = re.compile(rf"^{_RATIO_CORE}$", re.I)

_QUALITY = re.compile(
    r"""
    (?:
        \bhi[\s\-]?res(?:olution)?\b
        | \bhigh[\s\-]?res(?:olution)?\b
        | \b\d{1,3}(?:\.\d+)?\s*k(?:hz)?\b
        | \b\d{1,2}\s*[\- ]?bit\b
        | \b\d{2,3}\s*kbps\b
        | \blossless\b
        | \b(?:flac|alac|wav|aiff|dsd|dsf|dff|dxd|mqa|pcm)\b
    )
    """,
    re.I | re.X,
)

# "2012 Mix/Master", "2023 Mix", "2017 Remix", "2012 Mix - Master"
_YEAR_MIX = re.compile(
    r"^\d{4}\s*(?:mix(?:\s*/\s*master|\s*[\-\u2013\u2014]\s*master)?|remix|master)$",
    re.I,
)
_MIX_MASTER = re.compile(r"^(?:mix\s*/\s*master|mix\s*[\-\u2013\u2014]\s*master)$", re.I)

_REMASTER = re.compile(
    r"""
    (?:
        \bremaster(?:ed)?\b
        | \brudy\s+van\s+gelder(?:\s+edition)?\b
        | \brvg\b
    )
    """,
    re.I | re.X,
)
_ANNIVERSARY = re.compile(r"\b(?:\d+(?:st|nd|rd|th)\s+)?anniversary\b", re.I)
_DELUXE = re.compile(r"\b(?:super\s+)?deluxe(?:\s+edition)?\b", re.I)
_REISSUE = re.compile(r"\breissue\b", re.I)
_BONUS = re.compile(r"\bbonus(?:\s+(?:track|tracks|disc|discs))?\b", re.I)
_EDITION = re.compile(
    r"""
    (?:
        \b(?:expanded|limited|special|collector'?s?|japanese)(?:\s+edition)?\b
        | \b(?:\d{4}\s+)?edition\b
    )
    """,
    re.I | re.X,
)

_EDITION_SUFFIX = re.compile(
    r"""
    ^(?:
        (?:\d+(?:st|nd|rd|th)\s+)?anniversary\b
        | remaster(?:ed)?\b
        | (?:deluxe|expanded|limited|special|collector'?s?)\b
        | (?:\d{4}\s+)?edition\b
        | reissue\b
        | bonus\b
        | mix\s*/\s*master\b
    )
    """,
    re.I | re.X,
)

_BARE_YEAR = re.compile(r"^\d{4}$")
_MONO = re.compile(r"^(?:mono|stereo)$", re.I)
_DISC = re.compile(r"^disc\s*\d+$", re.I)
_LIVE_AT = re.compile(r"\blive\s+(?:at|from|in)\b", re.I)
_FEAT = re.compile(r"^(?:feat\.?|ft\.?|featuring)\b", re.I)
_BRACKET = re.compile(r"([\(\[\{])([^\)\]\}]*)([\)\]\}])")
_DASH_SPLIT = re.compile(rf"^(.*?)(\s+[{DASH_CHARS}]\s+)(.+)$")
_YEAR_IN = re.compile(r"\b((?:19|20)\d{2})\b")


KIND_QUALITY = "quality"
KIND_YEAR_MIX = "year_mix"
KIND_REMASTER = "remaster"
KIND_ANNIVERSARY = "anniversary"
KIND_DELUXE = "deluxe"
KIND_REISSUE = "reissue"
KIND_BONUS = "bonus"
KIND_EDITION = "edition"
KIND_YEAR = "year"
KIND_MONO = "mono"
KIND_DISC = "disc"
KIND_KEEP = "keep"

# Track names strip all edition-like marks, including deluxe/anniversary/bonus
# and (Mono). Album names keep deluxe and anniversary.
TRACK_STRIP_KINDS = {
    KIND_QUALITY, KIND_YEAR_MIX, KIND_REMASTER, KIND_ANNIVERSARY, KIND_DELUXE,
    KIND_REISSUE, KIND_BONUS, KIND_EDITION, KIND_YEAR, KIND_MONO, KIND_DISC,
}
ALBUM_STRIP_KINDS = {
    KIND_QUALITY, KIND_YEAR_MIX, KIND_REMASTER, KIND_REISSUE,
    KIND_EDITION, KIND_YEAR, KIND_MONO, KIND_DISC,
}
# Back-compat alias used by older call sites.
STRIP_KINDS = set(TRACK_STRIP_KINDS)


@dataclass
class Clause:
    text: str
    kind: str
    stripped: bool


@dataclass
class Segment:
    raw: str
    style: str  # "paren", "bracket", "dash"
    clauses: list[Clause]
    keep_whole: bool = False

    @property
    def kept(self) -> list[Clause]:
        return [c for c in self.clauses if not c.stripped]


@dataclass
class TrimResult:
    original: str
    display: str
    changed: bool
    segments: list[Segment] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    years: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)


def classify_clause(text: str) -> str:
    c = re.sub(r"\s+", " ", text).strip()
    if not c:
        return KIND_KEEP
    if _RATIO.match(c) or _QUALITY.search(c):
        return KIND_QUALITY
    if _YEAR_MIX.match(c) or _MIX_MASTER.match(c):
        return KIND_YEAR_MIX
    if _REMASTER.search(c):
        return KIND_REMASTER
    if _ANNIVERSARY.search(c):
        return KIND_ANNIVERSARY
    if _DELUXE.search(c):
        return KIND_DELUXE
    if _REISSUE.search(c):
        return KIND_REISSUE
    if _BONUS.search(c):
        return KIND_BONUS
    if _EDITION.search(c):
        return KIND_EDITION
    if _BARE_YEAR.match(c):
        return KIND_YEAR
    if _MONO.match(c):
        return KIND_MONO
    if _DISC.match(c):
        return KIND_DISC
    return KIND_KEEP


def _protect_slashes(text: str) -> tuple[str, list[str]]:
    holders: list[str] = []

    def repl(m: re.Match) -> str:
        holders.append(m.group(0))
        return f"\x00{len(holders) - 1}\x00"

    out = text
    for pat in _PROTECT:
        out = pat.sub(repl, out)
    return out, holders


def _restore(text: str, holders: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda m: holders[int(m.group(1))], text)


def split_clauses(inner: str) -> list[str]:
    protected, holders = _protect_slashes(inner)
    parts = re.split(r"\s*/\s*", protected)
    return [_restore(p.strip(), holders) for p in parts if p.strip()]


def _is_keep_whole(inner: str) -> bool:
    s = inner.strip()
    return bool(_LIVE_AT.search(s) or _FEAT.search(s))


def _is_edition_suffix(text: str) -> bool:
    return bool(_EDITION_SUFFIX.search(text.strip()))


def _parse(name: str) -> list[tuple]:
    """Return a list of ('text', s) | ('paren', open, inner, close) | ('dash', inner)."""
    pieces: list[tuple] = []
    pos = 0
    for m in _BRACKET.finditer(name):
        if m.start() > pos:
            pieces.append(("text", name[pos : m.start()]))
        pieces.append(("paren", m.group(1), m.group(2).strip(), m.group(3)))
        pos = m.end()
    if pos < len(name):
        pieces.append(("text", name[pos:]))
    out: list[tuple] = []
    for p in pieces:
        if p[0] != "text":
            out.append(p)
            continue
        text = p[1]
        dm = _DASH_SPLIT.match(text.rstrip())
        if dm and _is_edition_suffix(dm.group(3)):
            if dm.group(1).strip():
                out.append(("text", dm.group(1)))
            out.append(("dash", dm.group(3).strip()))
            if text.endswith(" "):
                out.append(("text", " "))
        else:
            out.append(p)
    return out


def _style(open_ch: str) -> str:
    return {"(": "paren", "[": "bracket", "{": "brace"}.get(open_ch, "paren")


def _wrap(style: str, inner: str, open_ch: str = "(", close_ch: str = ")") -> str:
    if style == "dash":
        return f" - {inner}"
    if style == "bracket":
        return f"[{inner}]"
    if style == "brace":
        return f"{{{inner}}}"
    return f"{open_ch}{inner}{close_ch}"


def _rule_label(kind: str) -> str:
    return {
        KIND_QUALITY: "quality/format",
        KIND_YEAR_MIX: "year mix/master",
        KIND_REMASTER: "remaster",
        KIND_ANNIVERSARY: "anniversary",
        KIND_DELUXE: "deluxe",
        KIND_REISSUE: "reissue",
        KIND_BONUS: "bonus",
        KIND_EDITION: "edition",
        KIND_YEAR: "edition year",
        KIND_MONO: "mono/stereo",
        KIND_DISC: "disc number",
        KIND_KEEP: "kept",
    }.get(kind, kind)


def trim_name(
    name: str,
    *,
    kind: str = "track",
    strip_mono: bool | None = None,
    strip_disc: bool = True,
) -> TrimResult:
    """Trim a display name. `kind` is "track" or "album" (albums keep
    deluxe and anniversary). (Mono) is stripped unless strip_mono is False.
    """
    original = name or ""
    if not original.strip():
        return TrimResult(original=original, display=original, changed=False)

    strip = set(ALBUM_STRIP_KINDS if kind == "album" else TRACK_STRIP_KINDS)
    if not strip_disc:
        strip.discard(KIND_DISC)
    if strip_mono is False:
        strip.discard(KIND_MONO)
    elif strip_mono is True:
        strip.add(KIND_MONO)

    segments: list[Segment] = []
    parts: list[str] = []
    rules: list[str] = []
    kept: list[str] = []
    years: list[str] = []
    kinds: list[str] = []

    for piece in _parse(original):
        if piece[0] == "text":
            parts.append(piece[1])
            continue
        if piece[0] == "dash":
            inner = piece[1]
            style, open_ch, close_ch = "dash", "", ""
        else:
            open_ch, inner, close_ch = piece[1], piece[2], piece[3]
            style = _style(open_ch)

        keep_whole = _is_keep_whole(inner)
        if keep_whole:
            clauses = [Clause(text=inner, kind=KIND_KEEP, stripped=False)]
        else:
            clauses = []
            for raw in split_clauses(inner):
                kind = classify_clause(raw)
                clauses.append(Clause(text=raw, kind=kind, stripped=kind in strip))

        seg = Segment(
            raw=_wrap(style, inner, open_ch or "(", close_ch or ")"),
            style=style,
            clauses=clauses,
            keep_whole=keep_whole,
        )
        segments.append(seg)
        for c in clauses:
            kinds.append(c.kind)
            for y in _YEAR_IN.findall(c.text):
                years.append(y)
            if c.stripped:
                rules.append(_rule_label(c.kind))
            else:
                kept.append(c.text)

        kept_clauses = [c.text for c in clauses if not c.stripped]
        if not kept_clauses:
            continue
        if keep_whole or len(kept_clauses) == len(clauses):
            # Unchanged segment: keep original punctuation/spacing inside.
            parts.append(_wrap(style, inner, open_ch or "(", close_ch or ")"))
        else:
            parts.append(_wrap(style, " / ".join(kept_clauses), open_ch or "(", close_ch or ")"))

    display = "".join(parts)
    display = re.sub(r"[ \t]{2,}", " ", display)
    display = re.sub(r"\s+([,.;:!?])", r"\1", display)
    display = display.strip(" -–—\t")
    display = re.sub(r"\s{2,}", " ", display).strip()
    if not display:
        display = original
    # unique rule labels, stable order
    seen: set[str] = set()
    uniq: list[str] = []
    for r in rules:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return TrimResult(
        original=original,
        display=display,
        changed=display != original,
        segments=segments,
        rules=uniq,
        kept=kept,
        years=years,
        kinds=kinds,
    )


def rule_summary(result: TrimResult) -> str:
    if not result.changed:
        kept = []
        for s in result.segments:
            for c in s.clauses:
                if c.kind in (KIND_KEEP, KIND_MONO) or (c.kind == KIND_DISC and not c.stripped):
                    label = "subtitle/version" if c.kind == KIND_KEEP else _rule_label(c.kind)
                    if label not in kept:
                        kept.append(label)
        return "kept (" + ", ".join(kept) + ")" if kept else "kept"
    return ", ".join(result.rules) if result.rules else "trimmed"


def trim_enabled() -> bool:
    return _config.get("CAPSTAN_DISPLAY_TRIM", "1") not in ("0", "off", "no")


_DISPLAY_CACHE: dict[tuple[str, str], str] = {}


def display_name(name: str, *, kind: str = "track") -> str:
    """The string the UI shows. Never writes tags or files.

    Memoized: list renderers call this for every visible row on every frame,
    and the trim rules are pure functions of (name, kind)."""
    if not trim_enabled():
        return name or ""
    key = (name or "", kind)
    hit = _DISPLAY_CACHE.get(key)
    if hit is None:
        if len(_DISPLAY_CACHE) > 20000:
            _DISPLAY_CACHE.clear()
        hit = _DISPLAY_CACHE[key] = trim_name(name, kind=kind).display
    return hit


# --- leading track numbers (display only) ------------------------------------
# Files without a title tag show their filename ("06 - The In Crowd"). When
# every title in a list carries the same "NN - " / "NN. " prefix, it is the
# track number, not part of the name. A separator plus a space is required,
# so "7 Rings", "99 Luftballons" and "1999" are never touched.

TRACK_NO_PREFIX = re.compile(r"^\s*\d{1,3}\s*[-.\u2013\u2014_]\s+")


def strip_track_number(title: str) -> str | None:
    """title without its leading track number, or None if it has none (or
    stripping would leave nothing)."""
    m = TRACK_NO_PREFIX.match(title or "")
    if not m:
        return None
    rest = title[m.end():].strip()
    return rest or None


def _is_filename(title: str, path: str) -> bool:
    if not title or not path:
        return False
    stem = os.path.splitext(os.path.basename(path.rstrip("/")))[0]
    return stem.strip() == title.strip()


def strip_track_numbers(titles: list[str]) -> list[str]:
    """Strip the prefix from every title only when all of them (two or more)
    carry one; otherwise return the titles unchanged."""
    titles = [t or "" for t in titles]
    if len(titles) < 2:
        return titles
    cut = [strip_track_number(t) for t in titles]
    if any(c is None for c in cut):
        return titles
    return [c for c in cut if c is not None]


def track_titles(tracks: list[dict]) -> list[str]:
    """Display titles for a list of track dicts, index-aligned.

    Per album (artist + album) group: if every title in the group carries
    a leading track number, it is stripped. A single track whose title is
    its own filename stem with a number prefix is stripped too. Then the
    usual display_name() trim applies. Tags, search keys and MPD stay on
    the original title."""
    raw = [(t.get("title") or "") for t in tracks]
    out = list(raw)
    groups: dict[tuple[str, str], list[int]] = {}
    for i, t in enumerate(tracks):
        key = ((t.get("albumartist") or t.get("artist") or "").casefold(), (t.get("album") or "").casefold())
        groups.setdefault(key, []).append(i)
    for idx in groups.values():
        stripped = strip_track_numbers([raw[i] for i in idx])
        for i, s in zip(idx, stripped):
            out[i] = s
    for i, t in enumerate(tracks):
        if out[i] == raw[i] and _is_filename(raw[i], t.get("path") or t.get("file") or ""):
            out[i] = strip_track_number(raw[i]) or raw[i]
    return [display_name(s, kind="track") for s in out]
