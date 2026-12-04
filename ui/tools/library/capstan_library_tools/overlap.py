"""Overlap check between artist bios and album notes.

RULE: the bio covers the artist only (career, style,
significance, collaborators). The album note covers only that album
(recording, personnel, context, reception, standout tracks). No fact or
sentence is repeated between them and neither paraphrases the other. A bio may
end with a pointer that names the library album by title, nothing more (no
tracks, no recording details). Anyone or anything filling bios/albums
(capstan-fetch-notes, a model prompt, by hand) must follow this rule, and
`capstan-check-notes` (exit 1 if flagged) enforces it.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Iterator, Sequence

RULE = (
    "Bio: the artist only (career, style, significance). Album note: that album only "
    "(recording, personnel, context, reception, standout tracks). No repeated facts or "
    "sentences, no paraphrase. A bio may only point to the library album by title."
)
STOP = set("a an and the of in on at to for with by from as is was were are be it its this that which who whose into out over than then but or not so his her their he she they them has had have one two".split())


def words(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s.lower().replace("\u2019", "'"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9']+", s)


def sentences(t: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", t) if x.strip()]


def _ngrams(ws: list[str], n: int) -> set[tuple]:
    return {tuple(ws[i : i + n]) for i in range(len(ws) - n + 1)}


def _content(ws: Sequence[str]) -> list[str]:
    return [w for w in ws if w not in STOP]


def pair_score(bio: str, note: str, album_title: str = "") -> dict:
    """Score one bio/note pair. Album-title mentions are removed first."""
    base = re.split(r"\s*[(:]", album_title)[0] if album_title else ""
    variants = sorted({" ".join(words(v)) for v in (album_title, base,
                       re.sub(r"[()]", " ", album_title)) if v.strip()}, key=len, reverse=True)

    def strip_title(s: str) -> list[str]:
        j = " ".join(words(s))
        for t in variants:
            j = j.replace(t, " ")
        return j.split()

    bw, nw = strip_title(bio), strip_title(note)
    shared3 = {g for g in _ngrams(bw, 3) & _ngrams(nw, 3) if len(_content(g)) >= 2}
    bc, nc = set(_content(bw)), set(_content(nw))
    jac = len(bc & nc) / max(1, len(bc | nc))
    best, pair = 0.0, None
    for a in sentences(bio):
        sa = set(_content(words(a)))
        for b in sentences(note):
            sb = set(_content(words(b)))
            if min(len(sa), len(sb)) < 4:
                continue
            j = len(sa & sb) / len(sa | sb)
            if j > best:
                best, pair = j, (a, b)
    return {"jaccard": round(jac, 3), "shared3": sorted(" ".join(g) for g in shared3),
            "best_sentence": round(best, 3), "pair": pair}


def is_flagged(r: dict) -> bool:
    return bool(r["shared3"]) or r["best_sentence"] >= 0.4 or r["jaccard"] >= 0.22


def _n(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower().replace("&", "and")).strip()


def load_pairs(data: Path) -> Iterator[tuple[dict, dict]]:
    """Yield (bio, album) for every title in each bio's `library` list."""
    albums = []
    for f in sorted((data / "albums").glob("*.json")):
        if f.name != "index.json":
            albums.append(json.loads(f.read_text(encoding="utf-8")))
    for f in sorted((data / "bios").glob("*.json")):
        if f.name == "index.json":
            continue
        b = json.loads(f.read_text(encoding="utf-8"))
        for t in b.get("library", []):
            nt = _n(t)
            for a in albums:
                names = [_n(a.get("title", ""))] + [_n(x) for x in a.get("aliases", [])]
                if any(nt == x or x.startswith(nt) or nt.startswith(x) for x in names if x):
                    yield b, a
                    break


def check_dir(data: Path) -> tuple[int, list[str]]:
    n, out = 0, []
    for b, a in load_pairs(data):
        n += 1
        r = pair_score(b.get("bio", ""), a.get("notes", ""), a.get("title", ""))
        if is_flagged(r):
            out.append(f"{b.get('name')} / {a.get('title')}: jaccard={r['jaccard']} "
                       f"sentence={r['best_sentence']} shared={r['shared3'][:5]}")
    return n, out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="capstan-check-notes", description=RULE)
    ap.add_argument("--data", default=str(Path(__file__).resolve().parents[3] / "capstan-player" / "data"))
    ns = ap.parse_args(argv)
    n, flagged = check_dir(Path(ns.data))
    for line in flagged:
        print("OVERLAP", line)
    print(f"{n} bio/album pairs checked, {len(flagged)} flagged")
    return 1 if flagged else 0


if __name__ == "__main__":
    sys.exit(main())
