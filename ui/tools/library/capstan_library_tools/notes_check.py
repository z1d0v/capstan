"""Checks every generated bio or album note must pass before it is written.

Two families of checks, shared by every writer (local model, cloud model,
extractive templates):

* fact check: every number and every capitalised word in the draft must
  appear in the source corpus (the fetched source excerpts plus the
  structured facts and file tags). A draft that names something the
  sources do not contain fails.
* rule check: the writing rules of docs/ARTIST-ALBUM-NOTES.md that can be
  tested mechanically (no ellipsis, no library references, no listening
  advice in a bio, no second person, no hype words, length, no long
  verbatim runs copied from a source).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

# Words that may open a sentence or join names without being facts.
COMMON_CAPS = frozenset(
    """
    a an the and or but nor so yet for of in on at to by from with without into onto over under after before
    during while since until when where which who whom whose what why how this that these those it its it's
    he she they them their theirs his her hers we our i you your there here then than also both each every
    many most more much some such other another one two three four five six seven eight nine ten first second
    third later early earlier late across along among around as about through throughout between beyond
    following followed recorded released produced written made mixed issued reissued is was were are be been
    being has have had do did does not no only just still even all any few several its album albums record
    records song songs single singles track tracks side sides edition editions live studio band group trio
    quartet duo artist singer songwriter pianist guitarist drummer bassist producer composer musician
    born died formed founded joined left active best known notable include includes including played plays
    playing labels label members member players player line-up lineup original release releases catalogue
    music career works work credits engineering engineer liner notes wrote writes his hers her its their
    january february march april may june july august september october november december
    """.split()
)
# Small number words a template may use for counts.
NUMBER_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12"}

LIBRARY_PHRASES = (
    "in this library", "this library", "in this copy", "the album in this library", "on the player",
    "the record here", "this collection holds",
)
BIO_ONLY_PHRASES = (
    "this album", "this record", "start with", "start there", "go first to", "the doorway",
    "the place to begin", "a way in",
)
HYPE_WORDS = ("legendary", "must-hear", "must hear", "iconic", "timeless masterpiece", "essential listening")

MIN_TOTAL_WORDS = 20
MAX_PARAGRAPH_WORDS = 110
MAX_PARAGRAPHS = 3
VERBATIM_RUN = 10  # words in a row copied from one source


def fold(text: str) -> str:
    """Compare form: no diacritics (Estúdio = Estudio), straight quotes, ASCII dashes, ß/æ/ø spelled out,
    case folded."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("´", "'")
    t = t.replace("–", "-").replace("—", "-").replace("‐", "-")
    t = t.replace("ß", "ss").replace("æ", "ae").replace("Æ", "AE").replace("ø", "o").replace("Ø", "O")
    t = t.replace("ł", "l").replace("Ł", "L").replace("đ", "d").replace("Đ", "D")
    return t.casefold()


_WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-ž0-9][\w'’\-]*", re.UNICODE)


def words(text: str) -> list[str]:
    return _WORD.findall(text or "")


@dataclass
class CheckResult:
    ok: bool
    unsupported: list[str] = field(default_factory=list)
    rule_errors: list[str] = field(default_factory=list)

    def reasons(self) -> list[str]:
        out = [f"unsupported: {', '.join(self.unsupported)}"] if self.unsupported else []
        return out + self.rule_errors


# Demonyms count as supported when the country is in the corpus.
DEMONYMS = {
    "united states": ["american"], "united kingdom": ["british"], "england": ["english"], "scotland": ["scottish"],
    "wales": ["welsh"], "ireland": ["irish"], "iceland": ["icelandic"], "portugal": ["portuguese"],
    "brazil": ["brazilian"], "france": ["french"], "germany": ["german"], "italy": ["italian"], "spain": ["spanish"],
    "jamaica": ["jamaican"], "sweden": ["swedish"], "norway": ["norwegian"], "denmark": ["danish"],
    "finland": ["finnish"], "netherlands": ["dutch"], "belgium": ["belgian"], "canada": ["canadian"],
    "australia": ["australian"], "new zealand": ["new zealander"], "japan": ["japanese"], "mexico": ["mexican"],
    "cuba": ["cuban"], "argentina": ["argentine", "argentinian"], "austria": ["austrian"], "poland": ["polish"],
    "greece": ["greek"], "russia": ["russian"], "india": ["indian"], "nigeria": ["nigerian"], "mali": ["malian"],
    "south africa": ["south african"], "switzerland": ["swiss"], "cape verde": ["cape verdean"], "angola": ["angolan"],
}


def _corpus_words(corpus: str) -> set[str]:
    out: set[str] = set()
    low = fold(corpus)
    for country, names in DEMONYMS.items():
        if country in low:
            for n in names:
                out.update(n.split())
    for w in words(fold(corpus)):
        w = w.strip("'-")
        out.add(w)
        # possessives, hyphen and dotted parts (dates 1926-05-26, E.S.P.), apostrophe-less forms
        if w.endswith("'s"):
            out.add(w[:-2])
        for part in re.split(r"[-.'/]", w):
            if part:
                out.add(part)
        out.add(w.replace("'", ""))
    return out


def _known(token: str, known: set[str]) -> bool:
    if token in known or token.replace("'", "") in known:
        return True
    if token in NUMBER_WORDS and NUMBER_WORDS[token] in known:
        return True
    # simple plurals and possessives: Beatles/Beatle, Records/Record
    if token.endswith("s") and token[:-1] in known:
        return True
    return token + "s" in known


def _sentence_starts(text: str) -> set[int]:
    starts = {0}
    for m in re.finditer(r"[.!?:;]\s+|\n+", text):
        starts.add(m.end())
    return starts


def fact_check(paragraphs: Iterable[str], corpus: str) -> list[str]:
    """Return the capitalised words and numbers that the corpus lacks."""
    known = _corpus_words(corpus)
    missing: list[str] = []
    for para in paragraphs:
        starts = _sentence_starts(para)
        for m in _WORD.finditer(para):
            raw = m.group(0).strip("'’-")
            if not raw:
                continue
            token = fold(raw)
            if token.endswith("'s"):
                token = token[:-2]
            is_number = any(ch.isdigit() for ch in token)
            is_cap = raw[0].isupper()
            if not (is_number or is_cap):
                continue
            if is_cap and not is_number and (token in COMMON_CAPS or len(token) == 1):
                continue
            if is_cap and not is_number and m.start() in starts and token in COMMON_CAPS:
                continue
            parts = [p for p in re.split(r"[-.'/]", token) if p]
            if _known(token, known) or (parts and all(_known(p, known) or p in COMMON_CAPS for p in parts)):
                continue
            # Decades written as 1990s / 1950s must have their year in the corpus.
            if re.fullmatch(r"\d{4}s", token) and token[:-1] in known:
                continue
            if raw not in missing:
                missing.append(raw)
    return missing


def sourced_sentences(sentences: Iterable[str], corpus: str) -> tuple[list[str], list[str]]:
    """Split sentences into (sourced, dropped): a sentence is kept only when every name and number in it is in
    the corpus. The extractive writer builds its text from these, so it never emits an unsourced fact."""
    keep: list[str] = []
    drop: list[str] = []
    for sent in sentences:
        (drop if fact_check([sent], corpus) else keep).append(sent)
    return keep, drop


def verbatim_runs(paragraphs: Iterable[str], sources: Iterable[str], run: int = VERBATIM_RUN) -> list[str]:
    """Spans of `run` or more words copied in order from one source text."""
    grams: set[tuple[str, ...]] = set()
    for text in sources:
        ws = [w.casefold() for w in words(fold(text))]
        for i in range(len(ws) - run + 1):
            grams.add(tuple(ws[i:i + run]))
    hits: list[str] = []
    if not grams:
        return hits
    for para in paragraphs:
        ws = [w.casefold() for w in words(fold(para))]
        for i in range(len(ws) - run + 1):
            if tuple(ws[i:i + run]) in grams:
                hits.append(" ".join(ws[i:i + run]))
                break
    return hits


def rule_check(paragraphs: list[str], kind: str) -> list[str]:
    errs: list[str] = []
    if not paragraphs:
        return ["empty"]
    if len(paragraphs) > MAX_PARAGRAPHS:
        errs.append(f"{len(paragraphs)} paragraphs (max {MAX_PARAGRAPHS})")
    text = "\n\n".join(paragraphs)
    low = fold(text)
    if "..." in text or "…" in text:
        errs.append("ellipsis")
    for phrase in LIBRARY_PHRASES:
        if phrase in low:
            errs.append(f"library reference: {phrase!r}")
    if kind == "bio":
        for phrase in BIO_ONLY_PHRASES:
            if phrase in low:
                errs.append(f"not allowed in a bio: {phrase!r}")
    for word in HYPE_WORDS:
        if word in low:
            errs.append(f"hype word: {word!r}")
    # Second person: lower-case you/your outside song titles (titles are capitalised).
    if re.search(r"\byou(r|rs|rself)?\b", text):
        errs.append("second person")
    total = 0
    for para in paragraphs:
        n = len(words(para))
        total += n
        if n > MAX_PARAGRAPH_WORDS:
            errs.append(f"paragraph of {n} words (max {MAX_PARAGRAPH_WORDS})")
    if total < MIN_TOTAL_WORDS:
        errs.append(f"only {total} words")
    if re.search(r"https?://|www\.", text):
        errs.append("contains a URL")
    for para in paragraphs:
        if not re.search(r"[.!?][\"'’”)]*$", para.strip()):
            errs.append("unfinished sentence")
            break
    return errs


def check(paragraphs: list[str], kind: str, corpus: str, source_texts: Iterable[str] = ()) -> CheckResult:
    unsupported = fact_check(paragraphs, corpus)
    errs = rule_check(paragraphs, kind)
    copied = verbatim_runs(paragraphs, source_texts)
    errs.extend(f"copied from a source: {c!r}" for c in copied)
    return CheckResult(ok=not unsupported and not errs, unsupported=unsupported, rule_errors=errs)
