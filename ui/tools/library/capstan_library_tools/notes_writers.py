"""Who writes the prose: the extractive writer, from sourced facts only.

The generator looks the artist or album up on the web (MusicBrainz, Wikidata,
Wikipedia, Discogs, and the label, Bandcamp, official and review pages
MusicBrainz links to), then builds two short paragraphs from those structured
facts. Every sentence is fact-checked against the fetched sources
(notes_check); a sentence that names anything the sources lack is left out,
and an item with nothing that passes is skipped. There is no cloud API and no
local-model (Ollama) writer: the player is self-contained.

Hand-written notes are never overwritten (the caller leaves existing
index.json entries alone).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .notes_check import fold, sourced_sentences
from .notes_sources import Dossier, names_match


@dataclass
class Writer:
    name: str = "extractive"
    is_model: bool = False
    budget: int = 0

    def write(self, d: Dossier, feedback: list[str] | None = None) -> list[str]:
        return extractive(d)


def detect_writer(settings: object = None, **_unused) -> tuple[Writer, list[str]]:
    """Always the extractive writer (the only one shipped)."""
    return Writer(), ["writer: extractive"]


# ---------------------------------------------------------------------------
# Extractive writer
# ---------------------------------------------------------------------------

def _list(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _spread(albums: list[tuple[str, str]], n: int = 5) -> list[tuple[str, str]]:
    if len(albums) <= n:
        return albums
    idx = sorted({round(i * (len(albums) - 1) / (n - 1)) for i in range(n)})
    return [albums[i] for i in idx]


THE_COUNTRIES = {"united states", "united kingdom", "netherlands", "philippines", "czech republic",
                 "dominican republic", "bahamas", "united arab emirates", "gambia"}
ORDINALS = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
            "eleventh", "twelfth"]


def _place(where: str) -> str:
    return f"the {where}" if where.lower() in THE_COUNTRIES else where


def extractive(d: Dossier) -> list[str]:
    """Sourced sentences only: every candidate sentence is fact-checked against everything fetched, and one
    that names anything the sources lack is left out (the rest of the paragraph stays)."""
    corpus = d.corpus() + "\n" + "\n".join(s.name for s in d.sources)
    paras = extractive_bio(d) if d.kind == "bio" else extractive_album(d)
    out: list[str] = []
    for para in paras:
        keep, _ = sourced_sentences(para, corpus)
        if keep:
            out.append(" ".join(keep))
    return out


def _article(phrase: str) -> str:
    return "an" if re.match(r"[aeiou]|hon|heir", phrase.lower()) and not re.match(r"u[nk]i|eu|one", phrase.lower()) else "a"


def _description(desc: str, name: str) -> str:
    """A Wikidata description usable after "X was": short, no dates in brackets, not about Wikimedia."""
    d = re.sub(r"\s*\([^)]*\)", "", desc or "").strip().rstrip(".")
    if not d or "wikimedia" in d.lower() or len(d.split()) > 12 or fold(name) in fold(d):
        return ""
    return d


def _year(v: str) -> str:
    m = re.match(r"-?(\d{4})", v or "")
    return m.group(1) if m else ""


def _mentions(title: str, text: str) -> int:
    t = fold(title).strip()
    if len(t) < 4 or not text:
        return 0
    return len(re.findall(r"(?<![\w])" + re.escape(t) + r"(?![\w])", text))


def pick_albums(d: Dossier, n: int = 5) -> tuple[list[tuple[str, str]], str]:
    """(albums, how): Wikidata's notable works that are studio albums ("notable"), else the studio albums the
    Wikipedia article mentions most ("mentioned"), else a spread over the years ("spread")."""
    s = d.subject
    albums: list[tuple[str, str]] = []
    for y, t in s.get("albums") or []:
        if fold(t) not in {fold(x) for _, x in albums}:  # one entry per title (repeated self-titled LPs)
            albums.append((y, t))
    died = _year(((s.get("wd") or {}).get("Date of death") or [""])[0]) or _year(s.get("end", ""))
    if died:  # posthumous compilations filed as studio albums are not what the artist made
        albums = [(y, t) for y, t in albums if not (y[:4].isdigit() and int(y[:4]) > int(died) + 1)]
    if not albums:
        return [], ""
    notable = (s.get("wd") or {}).get("Notable work") or []
    picked = []
    for w in notable:
        for y, t in albums:
            if fold(t) == fold(w) and (y, t) not in picked:
                picked.append((y, t))
                break
    if len(picked) >= 2:
        return sorted(picked)[:n], "notable"
    wiki = fold(" ".join(x.text for x in d.sources if x.family == "wikipedia"))
    counted = [(c, y, t) for y, t in albums if (c := _mentions(t, wiki)) > 0]
    if len(counted) >= 2:
        counted.sort(key=lambda x: (-x[0], x[1]))
        return sorted((y, t) for _, y, t in counted[:n]), "mentioned"
    return _spread(albums, n), "spread"


MUSIC_ROLE = re.compile(r"music|compos|conduct|sing|song|produc|arrang|bandleader|ist\b|rapper|\bdj\b|lyric", re.IGNORECASE)


def _rank_by_mentions(items: list[str], text: str) -> list[str]:
    """Items the Wikipedia article mentions, most mentioned first; all of them, in order, when it mentions
    fewer than two."""
    counted = [(_mentions(x, text), i, x) for i, x in enumerate(items)]
    hit = [c for c in counted if c[0] > 0]
    if len(hit) < 2:
        return items
    return [x for _, _, x in sorted(hit, key=lambda c: (-c[0], c[1]))]


def extractive_bio(d: Dossier) -> list[list[str]]:
    s = d.subject
    wd = s.get("wd") or {}
    name, typ = s["name"], (s.get("type") or "").lower()
    ended = bool(s.get("end")) or bool(wd.get("Date of death"))
    tense = "was" if ended else "is"
    desc = _description(str(wd.get("description") or ""), name)
    occupations = [o for o in wd.get("Occupation") or []
                   if o and MUSIC_ROLE.search(o) and fold(o) not in fold(desc)
                   and not any(w in fold(desc) for w in fold(o).split() if len(w) > 4)]
    gender = fold(" ".join(wd.get("Gender") or []))
    he = "He" if gender in ("male", "trans man") else "She" if gender in ("female", "trans woman") else name
    wiki = fold(" ".join(x.text for x in d.sources if x.family == "wikipedia"))
    where = s.get("origin") or s.get("country") or ""
    first: list[str] = []
    if desc:
        first.append(f"{name} {tense} {_article(desc)} {desc}.")
    elif typ == "person":
        first.append(f"{name} {tense} {_article(occupations[0]) + ' ' + occupations[0] if occupations else 'a musician'}"
                     + (f" from {_place(where)}" if where else "") + ".")
        occupations = occupations[1:]
    elif typ in ("group", "orchestra", "choir"):
        first.append(f"{name} {tense} a {typ}" + (f" from {_place(where)}" if where else "") + ".")
    else:
        first.append(f"{name} {tense} an act" + (f" from {_place(where)}" if where else "") + ".")
    if typ == "person":
        place = (wd.get("Place of birth") or [s.get("origin") or ""])[0]
        born = _year((wd.get("Date of birth") or [""])[0]) or _year(s.get("begin", ""))
        died = _year((wd.get("Date of death") or [""])[0]) or _year(s.get("end", ""))
        if born or place:
            sent = f"{he} was born" + (f" in {place}" if place else "") + (f" in {born}" if born else "")
            first.append(sent + (f" and died in {died}." if died else "."))
        if occupations[:3]:
            verb = "worked" if ended else "works"
            roles = [f"{_article(o)} {o.lower()}" for o in occupations[:2]]
            first.append(f"{he} {'also ' if desc else ''}{verb} as {_list(roles)}.")
        instruments = [i for i in wd.get("Instrument") or [] if fold(i) not in ("voice", "vocals", "human voice")]
        if instruments:
            first.append(f"{he} {'played' if ended else 'plays'} {_list([i.lower() for i in instruments[:3]])}.")
    else:
        formed = _year(s.get("begin", "")) or _year((wd.get("Inception") or [""])[0])
        if formed:
            first.append(f"{name} formed" + (f" in {_place(where)}" if where else "") + f" in {formed}"
                         + (f" and split in {_year(s['end'])}." if s.get("end") else "."))
        if s.get("members"):
            first.append(f"Members have included {_list(s['members'][:6])}.")
    if s.get("genres"):
        first.append(f"The music is usually filed under {_list(s['genres'])}.")
    second: list[str] = []
    albums, how = pick_albums(d)
    if albums:
        listed = _list([f"{t} ({y})" for y, t in albums])
        if len(albums) == 1:
            second.append(f"The studio albums include {listed}.")
        elif how == "notable":
            second.append(f"The best-known records include {listed}.")
        else:
            second.append(f"Studio albums include {listed}.")
    labels = _rank_by_mentions(list(wd.get("Record label") or []), wiki)
    if labels:
        second.append(f"Labels have included {_list(labels[:4])}." if len(labels) > 1 else f"The main label is {labels[0]}.")
    return [first, second] if second else [first]


def extractive_album(d: Dossier) -> list[list[str]]:
    s = d.subject
    title, artist = s.get("short_title") or s["title"], s["artist"]
    sec = [x.lower() for x in s.get("secondary") or []]
    if "compilation" in sec:
        kind = "compilation"
    elif "live" in sec:
        kind = "live album"
    elif "soundtrack" in sec:
        kind = "soundtrack album"
    elif (s.get("primary") or "").lower() == "ep":
        kind = "EP"
    else:
        kind = "album"
    year = s.get("first", "")[:4]
    pos = int(s.get("position") or 0)
    if kind == "album" and 0 < pos < len(ORDINALS):
        lead = f"{title} is the {ORDINALS[pos]} studio album by {artist}"
    else:
        lead = f"{title} is {_article(year or kind)} {year + ' ' if year else ''}{kind} by {artist}"
    ordinal = kind == "album" and 0 < pos < len(ORDINALS)
    if s.get("label"):
        lead += f", released on {s['label']}" + (f" in {year}" if year and ordinal else "")
    elif year and ordinal:
        lead += f", released in {year}"
    first = [lead + "."]
    credits: dict[str, list[str]] = {}
    for role, who in s.get("credits") or []:
        credits.setdefault(role, [])
        if who and who not in credits[role]:
            credits[role].append(who)
    tags = s.get("tags") or {}
    for role in ("producer", "engineer"):
        if role not in credits and tags.get(role):
            credits[role] = [x.strip() for v in tags[role] for x in re.split(r",\s*", v) if x.strip()]
    prod, places, eng = credits.get("producer") or [], s.get("places") or [], credits.get("engineer") or []
    if prod:
        first.append(f"{_list(prod[:3])} produced it" + (f" at {_list(places[:2])}" if places else "")
                     + (f", with {_list(eng[:2])} as {'engineers' if len(eng[:2]) > 1 else 'engineer'}." if eng else "."))
    elif places:
        first.append(f"It was recorded at {_list(places[:2])}"
                     + (f", with {_list(eng[:2])} as {'engineers' if len(eng[:2]) > 1 else 'engineer'}." if eng else "."))
    if s.get("genres"):
        first.append(f"It is usually filed under {_list(s['genres'])}.")
    second: list[str] = []
    people = sorted((s.get("personnel") or {}).items(), key=lambda p: not names_match(p[0], artist))
    if people:
        def tidy(instr: list[str]) -> list[str]:  # "double bass" makes a bare "bass" redundant
            return [i for i in instr if not any(o != i and o.endswith(" " + i) for o in instr)]

        shown = [f"{who} ({_list(tidy(instr)[:2])})" if instr else who for who, instr in people[:8]]
        second.append(("The players are " if len(people) <= 8 else "The players include ") + _list(shown) + ".")
    for who in (s.get("liner") or [])[:1]:
        second.append(f"{who} wrote the liner notes.")
    if s.get("tracks"):
        discs = s.get("discs") or 1
        second.append(f"The original release has {s['tracks']} tracks" + (f" on {discs} discs." if discs > 1 else "."))
    rdate = s.get("edition_year", "")
    tag_title = (s.get("tag_title") or "").lower()
    edition = re.search(r"[\(\[]([^\)\]]*\bedition)[\)\]]", s.get("tag_title") or "", re.I)
    if rdate and year and rdate != year:
        if edition:
            second.append(f"The {rdate} release is the {edition.group(1)}.")
        else:
            what = "a remaster" if "remaster" in tag_title else "a later edition"
            second.append(f"The {rdate} release is {what} of the {year} original.")
    return [first, second] if second else [first]
