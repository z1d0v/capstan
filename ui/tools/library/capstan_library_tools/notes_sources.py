"""Gather sources for one artist bio or album note.

Sources are ranked by what they are good for (see
docs/NOTES-GENERATOR-DESIGN.md):

* identity and basic facts: MusicBrainz (always), Wikidata and Wikipedia
  (dates, lineup, discography only);
* credits: Discogs (API; a token is optional), file tags such as
  PRODUCER, ENGINEER, LABEL;
* descriptive pages: Bandcamp, the artist's official site, label pages,
  liner notes and reviews that MusicBrainz links to.

Every URL comes from a MusicBrainz relation, so nothing is guessed. Web
pages (not APIs) are read only when robots.txt allows it, and a site that
refuses is skipped. Every page used is kept as a source with its URL so the
written file can list it.
"""
from __future__ import annotations

import json
import re
import struct
import urllib.robotparser
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote, unquote, urlencode, urlparse

from .http import Client, mb_url
from .mb import MusicBrainz, area_name, artist_credit_name, label_name, life_span_text, tag_names
from .notes_check import fold
from .notes_state import Cache

WD_API = "https://www.wikidata.org/w/api.php?"
ARTIST_WD = {"P21": "Gender", "P106": "Occupation", "P1303": "Instrument", "P800": "Notable work", "P19": "Place of birth",
             "P569": "Date of birth", "P570": "Date of death", "P264": "Record label", "P571": "Inception",
             "P740": "Formed in", "P27": "Citizenship"}
ALBUM_WD = {"P162": "Producer", "P264": "Record label", "P483": "Recorded at", "P577": "Publication date",
            "P175": "Performer"}
# MusicBrainz relation attributes that are not instruments.
NOT_INSTRUMENT = {"guest", "additional", "solo", "minor", "lead", "background", "co", "executive", "assistant",
                  "associate", "instrument", "vocal", "task", "translated", "transliterated"}
CREDIT_TYPES = {"producer": "producer", "engineer": "engineer", "recording": "engineer", "mix": "mix",
                "mastering": "mastering", "arranger": "arranger", "audio": "engineer", "sound": "engineer"}
ALL_SOURCES = ("musicbrainz", "wikidata", "wikipedia", "discogs", "bandcamp", "label", "official", "reviews", "tags")
DEFAULT_SOURCES = ALL_SOURCES
MAX_SOURCE_CHARS = 5000

# MusicBrainz URL relation types we read, and which source family they are.
REL_FAMILY = {
    "official homepage": "official",
    "bandcamp": "bandcamp",
    "review": "reviews",
    "discography entry": "label",
    "liner notes": "label",
    "allmusic": "reviews",
    "discogs": "discogs",
    "wikidata": "wikidata",
    "wikipedia": "wikipedia",
}


class CachedFetch:
    """Wrap a Client fetch function with the on-disk cache (200 and 404 only)."""

    def __init__(self, cache: Cache, inner: Callable[..., tuple[int, dict[str, str], bytes]]):
        self.cache = cache
        self.inner = inner

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, str], bytes]:
        hit = self.cache.get(url)
        if hit is not None:
            return hit[0], {}, hit[1]
        status, hdrs, body = self.inner(url, headers, timeout)
        if status in (200, 404, 410):
            self.cache.put(url, status, body)
        return status, hdrs, body


# ---------------------------------------------------------------------------
# HTML to text
# ---------------------------------------------------------------------------

class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "form", "svg", "button", "select"}
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "div", "section", "article", "br", "td", "dd", "dt"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.meta: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            a = {k.lower(): (v or "") for k, v in attrs}
            name = (a.get("name") or a.get("property") or "").lower()
            if name in ("description", "og:description", "twitter:description") and a.get("content"):
                if a["content"] not in self.meta:
                    self.meta.append(a["content"])
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str, limit: int = MAX_SOURCE_CHARS) -> str:
    p = _TextExtractor()
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass
    lines = []
    for chunk in "".join(p.parts).split("\n"):
        line = " ".join(chunk.split())
        # Keep sentence-like lines; drop menus and button labels.
        if len(line) >= 40 or (line.endswith(".") and len(line) >= 20):
            lines.append(line)
    head = [" ".join(m.split()) for m in p.meta]
    text = "\n".join(dict.fromkeys(head + lines))
    return text[:limit]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class Source:
    name: str
    url: str
    family: str
    text: str = ""
    mbid: str = ""

    def attribution(self) -> dict[str, str]:
        out = {"name": self.name}
        if self.url:
            out["url"] = self.url
        if self.mbid:
            out["mbid"] = self.mbid
        return out


@dataclass
class Dossier:
    kind: str  # "bio" or "album"
    subject: dict[str, Any]
    facts: list[str] = field(default_factory=list)  # one fact per line, all from sources
    sources: list[Source] = field(default_factory=list)
    extra_corpus: list[str] = field(default_factory=list)  # names from the tags

    def corpus(self) -> str:
        return "\n".join([*self.facts, *(s.text for s in self.sources), *self.extra_corpus])

    def descriptive_texts(self) -> list[str]:
        return [s.text for s in self.sources if s.text]

    def attribution(self) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for s in self.sources:
            a = s.attribution()
            if a not in out:
                out.append(a)
        return out


# ---------------------------------------------------------------------------
# File tags beyond the ones the library scanner keeps
# ---------------------------------------------------------------------------

CREDIT_TAGS = ("date", "originaldate", "label", "organization", "publisher", "producer", "engineer",
               "mixer", "genre", "copyright", "composer", "conductor", "performer")


def read_credit_tags(path: Path) -> dict[str, list[str]]:
    """Read credit-style Vorbis comments (FLAC) or easy tags via mutagen. Never writes."""
    out: dict[str, list[str]] = {}

    def add(key: str, val: str) -> None:
        key = key.strip().lower()
        val = val.strip()
        if key in CREDIT_TAGS and val and val.lower() != "undefined":
            out.setdefault(key, [])
            if val not in out[key]:
                out[key].append(val)

    try:
        import mutagen  # type: ignore

        audio = mutagen.File(str(path), easy=True)
        if audio is not None and audio.tags:
            for key in CREDIT_TAGS:
                for val in audio.get(key) or []:
                    add(key, str(val))
            if out:
                return out
    except Exception:
        pass
    try:
        with open(path, "rb") as fh:
            data = fh.read(512 * 1024)
    except OSError:
        return out
    off = 0
    if data.startswith(b"ID3") and len(data) > 10:
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        off = 10 + size
    if data[off:off + 4] != b"fLaC":
        return out
    off += 4
    for _ in range(64):
        if off + 4 > len(data):
            break
        head = data[off:off + 4]
        last, kind = head[0] & 0x80, head[0] & 0x7F
        size = int.from_bytes(b"\x00" + head[1:], "big")
        block = data[off + 4:off + 4 + size]
        off += 4 + size
        if kind == 4 and len(block) >= 8:
            try:
                vlen = struct.unpack_from("<I", block, 0)[0]
                p = 4 + vlen
                n = struct.unpack_from("<I", block, p)[0]
                p += 4
                for _ in range(n):
                    ln = struct.unpack_from("<I", block, p)[0]
                    p += 4
                    raw = block[p:p + ln].decode("utf-8", "replace")
                    p += ln
                    if "=" in raw:
                        k, _, v = raw.partition("=")
                        add(k, v)
            except Exception:
                pass
        if last:
            break
    return out


def album_tag_facts(paths: Iterable[Path]) -> dict[str, list[str]]:
    merged: dict[str, list[str]] = {}
    for i, path in enumerate(paths):
        if i >= 3:  # credits repeat on every track; three files are enough
            break
        for k, vals in read_credit_tags(path).items():
            merged.setdefault(k, [])
            for v in vals:
                if v not in merged[k]:
                    merged[k].append(v)
    return merged


# ---------------------------------------------------------------------------
# Gatherer
# ---------------------------------------------------------------------------

def strip_edition(title: str) -> str:
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*$", "", title or "").strip()
    t = re.sub(r"\s+-\s+.*\b(remaster(ed)?|edition|deluxe|anniversary|expanded|mono|stereo)\b.*$", "", t, flags=re.I)
    return t.strip() or (title or "").strip()


def title_variants(title: str) -> list[str]:
    out: list[str] = []
    for t in (title, strip_edition(title), strip_edition(strip_edition(title))):
        t = (t or "").replace("…", "").replace("...", "").strip()
        if t and t not in out:
            out.append(t)
    return out


def names_match(a: str, b: str) -> bool:
    fa, fb = fold(a).replace("&", "and"), fold(b).replace("&", "and")
    fa, fb = re.sub(r"^the ", "", fa), re.sub(r"^the ", "", fb)
    fa, fb = re.sub(r"[^\w]+", " ", fa).strip(), re.sub(r"[^\w]+", " ", fb).strip()
    return bool(fa and fb) and (fa == fb or fa.startswith(fb + " ") or fb.startswith(fa + " "))


def _dname(name: str) -> str:
    """Discogs disambiguates names as 'Name (2)'; drop the number."""
    return re.sub(r" \(\d+\)$", "", str(name))


def dedupe_genres(names: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for n in names:
        k = re.sub(r"[\s\-]+", " ", fold(n)).strip()
        if k and k not in seen:
            seen.add(k)
            out.append(n)
    return out


def rel_url(rel: dict[str, Any]) -> str:
    target = rel.get("url")
    if isinstance(target, dict):
        return str(target.get("resource") or "")
    return str(target or "")


def release_credits(ent: dict[str, Any]) -> tuple[list[tuple[str, str]], list[str], dict[str, list[str]], list[str]]:
    """(credits [(role, name)], studios, personnel {name: [instruments]}, liner-note writers) from a release
    and, when it was fetched with recording-level-rels, its recordings."""
    rel_level = [r for r in ent.get("relations") or [] if isinstance(r, dict)]
    rec_level: list[dict[str, Any]] = []
    for m in ent.get("media") or []:
        for t in (m or {}).get("tracks") or []:
            rec_level += [r for r in ((t or {}).get("recording") or {}).get("relations") or [] if isinstance(r, dict)]
    rels = rel_level + rec_level
    credits: list[tuple[str, str]] = []
    places: list[str] = []
    personnel: dict[str, list[str]] = {}
    liner: list[str] = []
    for r in rels:
        typ = str(r.get("type") or "")
        who = str((r.get("artist") or {}).get("name") or "")
        if who and typ in CREDIT_TYPES:
            # Recordings are shared by every edition, so their credits can include a reissue's producer:
            # marked "rec:" and used only when the release itself has none for that role (see album()).
            c = (CREDIT_TYPES[typ] if r in rel_level else "rec:" + CREDIT_TYPES[typ], who)
            if c not in credits:
                credits.append(c)
        elif who and typ in ("instrument", "vocal"):
            instr = [re.sub(r"\s*\([^)]*\)|\s+family$", "", a).strip() for a in r.get("attributes") or []
                     if a and a.lower() not in NOT_INSTRUMENT]
            if typ == "vocal":
                instr = ["vocals"]
            lst = personnel.setdefault(who, [])
            for i in instr:
                if i not in lst:
                    lst.append(i)
        elif who and typ == "liner notes" and who not in liner:
            liner.append(who)
        place = str((r.get("place") or {}).get("name") or "")
        if place and typ in ("recorded at", "recorded in") and place not in places:
            places.append(place)
    return credits, places, personnel, liner


class Gatherer:
    def __init__(
        self,
        mb: MusicBrainz,
        web: Client,
        *,
        sources: Iterable[str] = DEFAULT_SOURCES,
        language: str = "en",
        discogs_token: str = "",
        review_sites: Iterable[str] = (),
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.mb = mb
        self.web = web
        self.enabled = {s.strip().lower() for s in sources if s.strip()} or set(DEFAULT_SOURCES)
        self.lang = (language or "en").strip() or "en"
        self.discogs_token = discogs_token.strip()
        self.review_sites = [s.strip().lower() for s in review_sites if s.strip()]
        self.log = log or (lambda _msg: None)
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    # --- generic helpers ---------------------------------------------------

    def _get(self, url: str, accept: str | None = None) -> bytes | None:
        try:
            status, _, body = self.web.request(url, accept=accept)
        except Exception as exc:  # network down, DNS, TLS
            self.log(f"fetch failed: {url}: {exc}")
            raise
        if status != 200:
            return None
        return body

    def _get_json(self, url: str) -> Any | None:
        body = self._get(url, accept="application/json")
        if body is None:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def allowed_by_robots(self, url: str) -> bool:
        parts = urlparse(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._robots:
            rp: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
            try:
                status, _, body = self.web.request(host + "/robots.txt", accept="text/plain")
                if status == 200:
                    rp.parse(body.decode("utf-8", "replace").splitlines())
                elif status in (401, 403):
                    rp = None  # robots.txt itself refused: treat the site as closed
                else:
                    rp.parse([])
            except Exception:
                rp = None
            self._robots[host] = rp
        rp = self._robots[host]
        return bool(rp and rp.can_fetch(self.web.user_agent, url))

    def page_source(self, name: str, url: str, family: str) -> Source | None:
        if family not in self.enabled:
            return None
        if family == "reviews" and self.review_sites:
            host = urlparse(url).netloc.lower()
            if not any(host == s or host.endswith("." + s) for s in self.review_sites):
                return None
        if not self.allowed_by_robots(url):
            self.log(f"robots.txt disallows or site refuses: {url}")
            return None
        try:
            body = self._get(url, accept="text/html,application/xhtml+xml")
        except Exception:
            return None
        if not body:
            return None
        text = html_to_text(body.decode("utf-8", "replace"))
        if len(text) < 80:
            return None
        return Source(name=name, url=url, family=family, text=text)

    # --- Wikipedia / Wikidata ---------------------------------------------

    def wikipedia_title(self, rels: list[dict[str, Any]]) -> tuple[str, str]:
        """Return (title, page_url) from wikipedia or wikidata relations."""
        for rel in rels:
            url = rel_url(rel)
            host = urlparse(url).netloc
            if str(rel.get("type")) == "wikipedia" and host.startswith(self.lang + "."):
                return unquote(url.rsplit("/wiki/", 1)[-1]).replace("_", " "), url
        if "wikidata" not in self.enabled:
            return "", ""
        for rel in rels:
            if str(rel.get("type")) != "wikidata":
                continue
            qid = rel_url(rel).rstrip("/").rsplit("/", 1)[-1]
            if not re.fullmatch(r"Q\d+", qid):
                continue
            data = self._get_json(
                "https://www.wikidata.org/w/api.php?" + urlencode(
                    {"action": "wbgetentities", "ids": qid, "props": "sitelinks", "format": "json"}
                )
            )
            try:
                title = data["entities"][qid]["sitelinks"][f"{self.lang}wiki"]["title"]
            except (TypeError, KeyError):
                continue
            return title, f"https://{self.lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        return "", ""

    def wikidata_qid(self, rels: list[dict[str, Any]]) -> str:
        for rel in rels:
            if str(rel.get("type")) == "wikidata":
                qid = rel_url(rel).rstrip("/").rsplit("/", 1)[-1]
                if re.fullmatch(r"Q\d+", qid):
                    return qid
        return ""

    def wikidata_facts(self, rels: list[dict[str, Any]], props: dict[str, str]) -> tuple[dict[str, Any], Source | None]:
        """Claims of the linked Wikidata item (CC0): {"description": str, label: [values]} for the wanted
        properties ({"P106": "Occupation", ...}), items resolved to their labels, times as YYYY-MM-DD.
        Deprecated statements are skipped and preferred ones come first."""
        if "wikidata" not in self.enabled:
            return {}, None
        qid = self.wikidata_qid(rels)
        if not qid:
            return {}, None
        data = self._get_json(WD_API + urlencode({
            "action": "wbgetentities", "ids": qid, "props": "claims|descriptions", "languages": self.lang,
            "format": "json"}))
        try:
            ent = data["entities"][qid]
        except (TypeError, KeyError):
            return {}, None
        out: dict[str, Any] = {"qid": qid}
        desc = ((ent.get("descriptions") or {}).get(self.lang) or {}).get("value") or ""
        if desc:
            out["description"] = desc
        raw: dict[str, list[tuple[str, str]]] = {}
        ids: list[str] = []
        for pid in props:
            stmts = [c for c in (ent.get("claims") or {}).get(pid) or [] if c.get("rank") != "deprecated"]
            stmts.sort(key=lambda c: 0 if c.get("rank") == "preferred" else 1)
            for c in stmts:
                dv = ((c.get("mainsnak") or {}).get("datavalue") or {})
                val = dv.get("value")
                if dv.get("type") == "wikibase-entityid" and isinstance(val, dict) and val.get("id"):
                    raw.setdefault(pid, []).append(("item", val["id"]))
                    if val["id"] not in ids:
                        ids.append(val["id"])
                elif dv.get("type") == "time" and isinstance(val, dict):
                    t = str(val.get("time") or "").lstrip("+")
                    prec = int(val.get("precision") or 0)
                    t = t[:10] if prec >= 11 else t[:7] if prec == 10 else t[:4]
                    raw.setdefault(pid, []).append(("time", t))
        labels: dict[str, str] = {}
        for i in range(0, len(ids), 50):
            ld = self._get_json(WD_API + urlencode({
                "action": "wbgetentities", "ids": "|".join(ids[i:i + 50]), "props": "labels",
                "languages": self.lang, "format": "json"})) or {}
            for k, e in (ld.get("entities") or {}).items():
                lab = ((e.get("labels") or {}).get(self.lang) or {}).get("value")
                if lab:
                    labels[k] = lab
        lines = [f"Description: {desc}"] if desc else []
        for pid, name in props.items():
            vals: list[str] = []
            for kind, v in raw.get(pid) or []:
                v = labels.get(v, "") if kind == "item" else v
                if v and v not in vals and not re.fullmatch(r"Q\d+", v):
                    vals.append(v)
            if vals:
                out[name] = vals
                lines.append(f"{name}: {', '.join(vals)}")
        if not lines:
            return out, None
        return out, Source("Wikidata", f"https://www.wikidata.org/wiki/{qid}", "wikidata", "\n".join(lines), "")

    def wikipedia_source(self, rels: list[dict[str, Any]]) -> Source | None:
        if "wikipedia" not in self.enabled:
            return None
        title, page = self.wikipedia_title(rels)
        if not title:
            return None
        data = self._get_json(
            f"https://{self.lang}.wikipedia.org/w/api.php?" + urlencode(
                {"action": "query", "prop": "extracts", "explaintext": "1", "redirects": "1",
                 "format": "json", "titles": title}
            )
        )
        try:
            pages = data["query"]["pages"]
            text = next(iter(pages.values())).get("extract") or ""
        except (TypeError, KeyError, StopIteration):
            return None
        text = re.split(r"\n=+ (References|See also|External links|Notes|Track listing)", text)[0]
        if not text.strip():
            return None
        return Source(name=f"Wikipedia: {title}", url=page, family="wikipedia", text=text[:MAX_SOURCE_CHARS * 2])

    # --- Discogs -----------------------------------------------------------

    def discogs_source(self, rels: list[dict[str, Any]]) -> Source | None:
        if "discogs" not in self.enabled:
            return None
        for rel in rels:
            if str(rel.get("type")) != "discogs":
                continue
            url = rel_url(rel)
            m = re.search(r"discogs\.com/(?:[a-z]{2}/)?(artist|master|release)/(\d+)", url)
            if not m:
                continue
            kind, did = m.group(1), m.group(2)
            api = {"artist": "artists", "master": "masters", "release": "releases"}[kind]
            data = self._discogs(f"https://api.discogs.com/{api}/{did}")
            if not data:
                continue
            if kind == "master" and data.get("main_release"):
                data = self._discogs(f"https://api.discogs.com/releases/{data['main_release']}") or data
            lines: list[str] = []
            if data.get("profile"):
                lines.append(re.sub(r"\[[a-z]=?([^\]]*)\]", r"\1", str(data["profile"])))
            for m_ in data.get("members") or []:
                if m_.get("name"):
                    lines.append("Member: " + _dname(m_["name"]))
            if data.get("year"):
                lines.append(f"Year: {data['year']}")
            for lab in data.get("labels") or []:
                if lab.get("name"):
                    lines.append("Label: " + _dname(lab["name"]))
            for ea in data.get("extraartists") or []:
                if ea.get("name") and ea.get("role"):
                    lines.append(str(ea["role"]) + ": " + _dname(ea["name"]))
            if data.get("notes"):
                lines.append(str(data["notes"]))
            text = "\n".join(lines)[:MAX_SOURCE_CHARS]
            if text:
                return Source(name="Discogs", url=url, family="discogs", text=text)
        return None

    def _discogs(self, url: str) -> Any | None:
        if self.discogs_token:
            url += ("&" if "?" in url else "?") + urlencode({"token": self.discogs_token})
        data = self._get_json(url)
        return data if isinstance(data, dict) else None

    def page_sources(self, rels: list[dict[str, Any]], limit: int = 4) -> list[Source]:
        out: list[Source] = []
        for rel in rels:
            if len(out) >= limit:
                break
            typ = str(rel.get("type") or "").lower()
            url = rel_url(rel)
            if not url.startswith("http"):
                continue
            family = REL_FAMILY.get(typ)
            if typ in ("purchase for download", "download for free", "streaming") and "bandcamp.com" in url:
                family = "bandcamp"
            if family not in ("official", "bandcamp", "reviews", "label"):
                continue
            host = urlparse(url).netloc.lower().removeprefix("www.")
            name = {"bandcamp": "Bandcamp", "official": "Official site"}.get(family, host)
            if family == "reviews":
                name = f"Review: {host}"
            if family == "label":
                name = f"{typ.capitalize()}: {host}"
            src = self.page_source(name, url, family)
            if src:
                out.append(src)
        return out

    # --- artist ------------------------------------------------------------

    def artist(self, name: str) -> tuple[Dossier | None, str]:
        hit = self.mb.search_artist(name)
        if not hit or not hit.get("id"):
            return None, "no MusicBrainz artist"
        cand = [hit.get("name", ""), hit.get("sort-name", "")] + [a.get("name", "") for a in hit.get("aliases") or []]
        if not any(names_match(name, c) for c in cand if c):
            return None, f"no confident MusicBrainz match (got {hit.get('name')!r})"
        mbid = hit["id"]
        ent = self.mb.client.get_json_or_none(mb_url(
            self.mb.mb_base, f"artist/{mbid}",
            {"fmt": "json", "inc": "aliases+tags+annotation+url-rels+artist-rels"},
        )) or hit
        display = str(ent.get("name") or name)
        rels = [r for r in ent.get("relations") or [] if isinstance(r, dict)]
        typ = str(ent.get("type") or "")
        origin = area_name(ent, "begin-area", "area")
        country = area_name(ent, "area")
        years = life_span_text(ent)
        span = ent.get("life-span") or {}
        genres = dedupe_genres(tag_names(ent, limit=5))[:3]
        members: list[str] = []
        for r in rels:
            if r.get("type") == "member of band" and r.get("direction") == "backward":
                n = (r.get("artist") or {}).get("name")
                if n and n not in members:
                    members.append(n)
        rgs = self.mb.client.get_json_or_none(mb_url(
            self.mb.mb_base, "release-group",
            {"artist": mbid, "type": "album", "fmt": "json", "limit": "100"},
        )) or {}
        albums: list[tuple[str, str]] = []
        for rg in rgs.get("release-groups") or []:
            if rg.get("secondary-types"):
                continue
            date = str(rg.get("first-release-date") or "")[:4]
            if rg.get("title") and date:
                albums.append((date, rg["title"]))
        albums.sort()
        facts = [f"Name: {display}", f"Type: {typ}" if typ else ""]
        if origin:
            facts.append(f"From: {origin}")
        if country and country != origin:
            facts.append(f"Country: {country}")
        if span.get("begin"):
            facts.append(f"{'Born' if typ == 'Person' else 'Formed'}: {span['begin']}")
        if span.get("end"):
            facts.append(f"{'Died' if typ == 'Person' else 'Ended'}: {span['end']}")
        if genres:
            facts.append("Genres: " + ", ".join(genres))
        if members:
            facts.append("Members: " + ", ".join(members))
        for date, title in albums:
            facts.append(f"Studio album: {title} ({date})")
        sources = [Source("MusicBrainz", f"https://musicbrainz.org/artist/{mbid}", "musicbrainz",
                          "\n".join(f for f in facts if f), mbid)]
        wd, wd_src = self.wikidata_facts(rels, ARTIST_WD)
        if wd_src:
            sources.append(wd_src)
        for fn in (self.wikipedia_source, self.discogs_source):
            s = fn(rels)
            if s:
                sources.append(s)
        sources.extend(self.page_sources(rels))
        subject = {
            "name": display, "mbid": mbid, "type": typ, "origin": origin, "country": country,
            "years": years, "begin": str(span.get("begin") or ""), "end": str(span.get("end") or ""),
            "ended": bool(span.get("ended")), "genres": genres, "members": members, "albums": albums,
            "aliases": [a.get("name") for a in ent.get("aliases") or [] if a.get("name")][:8],
            "wd": wd,
        }
        return Dossier("bio", subject, [f for f in facts if f], sources, [name]), ""

    # --- album -------------------------------------------------------------

    RELEASE_INC = "labels+media+recordings+artist-rels+place-rels+recording-level-rels+artist-credits"

    def original_release(self, rgid: str, first: str) -> dict[str, Any] | None:
        """The first edition: of the release group's releases from its first year, the official one on the
        label most of them carry (Parlophone over a one-off Japanese EMI pressing), with the usual track
        count (not a deluxe edition), earliest full date first. The first of those with credits, of two
        tried. None when the group has no release dated in its first year."""
        if not rgid or not first[:4].isdigit():
            return None
        y = first[:4]
        data = self.mb.client.get_json_or_none(mb_url(
            self.mb.mb_base, "release",
            {"query": f"rgid:{rgid} AND date:[{y} TO {y}-12-31]", "fmt": "json", "limit": "50"},
        )) or {}
        cands = [r for r in data.get("releases") or [] if str(r.get("date") or "")[:4] == y and r.get("id")]
        if not cands:
            return None

        def labels_of(r: dict[str, Any]) -> list[str]:
            out = [str((li.get("label") or {}).get("name") or "") for li in r.get("label-info") or [] if li]
            return [x for x in out if x and x.lower() != "[no label]"]

        labels: dict[str, int] = {}
        counts: dict[int, int] = {}
        for r in cands:
            for lab in set(labels_of(r)):
                labels[lab] = labels.get(lab, 0) + 1
            n = int(r.get("track-count") or 0)
            counts[n] = counts.get(n, 0) + 1
        main = max(labels, key=lambda k: labels[k]) if labels else ""
        usual = max(counts, key=lambda k: counts[k]) if counts else 0

        def key(r: dict[str, Any]) -> tuple:
            date = str(r.get("date") or "")
            return (str(r.get("status") or "") != "Official", bool(main) and main not in labels_of(r),
                    int(r.get("track-count") or 0) != usual, len(date) < 10, date)

        cands.sort(key=key)
        fallback = None
        for r in cands[:2]:
            ent = self.mb.client.get_json_or_none(mb_url(
                self.mb.mb_base, f"release/{r['id']}", {"fmt": "json", "inc": self.RELEASE_INC}))
            if not ent:
                continue
            fallback = fallback or ent
            cr = release_credits(ent)
            if cr[0] or cr[2]:
                return ent
        return fallback

    def album(self, artist: str, title: str, files: list[Path] | None = None,
              track_titles: list[str] | None = None) -> tuple[Dossier | None, str]:
        hit = None
        for variant in title_variants(title):
            cand = self.mb.search_release(artist, variant)
            if cand and cand.get("id") and names_match(variant, str(cand.get("title") or "")):
                hit = cand
                break
        if not hit:
            return None, "no MusicBrainz release"
        rid = hit["id"]
        rel_ent = self.mb.client.get_json_or_none(mb_url(
            self.mb.mb_base, f"release/{rid}",
            {"fmt": "json", "inc": "labels+release-groups+url-rels+media+artist-credits"},
        )) or hit
        rg = rel_ent.get("release-group") or {}
        rg_ent: dict[str, Any] = {}
        if rg.get("id"):
            rg_ent = self.mb.client.get_json_or_none(mb_url(
                self.mb.mb_base, f"release-group/{rg['id']}",
                {"fmt": "json", "inc": "url-rels+artist-credits+tags"},
            )) or {}
        credit = artist_credit_name(rel_ent) or artist
        if not names_match(artist, credit) and not names_match(strip_edition(artist), credit):
            return None, f"no confident MusicBrainz match (credit {credit!r})"
        display = str(rg.get("title") or rel_ent.get("title") or strip_edition(title))
        first = str(rg_ent.get("first-release-date") or rg.get("first-release-date") or "")
        rdate = str(rel_ent.get("date") or "")
        year = first[:4] or rdate[:4]
        primary = str(rg.get("primary-type") or "")
        secondary = [str(s) for s in rg.get("secondary-types") or []]
        # Credits, label, studio and track count come from the first edition, never from a later reissue
        # (whose producer, remastering engineer or label can differ). No first edition found: only the
        # matched release when it is from the first year, otherwise no credits at all.
        orig = self.original_release(str(rg.get("id") or ""), first)
        if orig is None and rdate[:4] and rdate[:4] == first[:4]:
            orig = self.mb.client.get_json_or_none(mb_url(
                self.mb.mb_base, f"release/{rid}", {"fmt": "json", "inc": self.RELEASE_INC}))
        orig = orig or {}
        label = label_name(orig)
        if label.lower() == "[no label]":
            label = ""
        media = orig.get("media") or []
        tracks = sum(int(m.get("track-count") or 0) for m in media if isinstance(m, dict))
        credits, places, personnel, liner = release_credits(orig)
        roles_on_release = {t for t, _ in credits if not t.startswith("rec:")}
        credits = [(t.removeprefix("rec:"), w) for t, w in credits
                   if not t.startswith("rec:") or t[4:] not in roles_on_release]
        rec_only = {t for t, _ in credits} - roles_on_release
        tags = album_tag_facts(files or [])
        rg_tags = dedupe_genres(tag_names(rg_ent, limit=4))[:2]
        position, total = 0, 0
        ac = (rel_ent.get("artist-credit") or [{}])[0]
        aid = (ac.get("artist") or {}).get("id") if isinstance(ac, dict) else ""
        if aid and primary == "Album" and not secondary and rg.get("id"):
            browse = self.mb.client.get_json_or_none(mb_url(
                self.mb.mb_base, "release-group", {"artist": aid, "type": "album", "fmt": "json", "limit": "100"},
            )) or {}
            studio = sorted(
                (str(x.get("first-release-date") or ""), x.get("id"))
                for x in browse.get("release-groups") or [] if not x.get("secondary-types") and x.get("first-release-date")
            )
            ids = [i for _, i in studio]
            if rg["id"] in ids:
                position, total = ids.index(rg["id"]) + 1, len(ids)
        facts = [f"Title: {display}", f"Artist: {credit}"]
        if position:
            facts.append(f"Studio album number {position} of {total} by {credit}")
        if rg_tags:
            facts.append("Genres: " + ", ".join(rg_tags))
        if first:
            facts.append(f"First released: {first}")
        # The edition the user has: the year in the file tags, or MusicBrainz's
        # release date only when its title matches the tagged title exactly.
        tag_date = (tags.get("date") or tags.get("originaldate") or [""])[0][:4]
        edition_year = tag_date if tag_date.isdigit() and tag_date != first[:4] else ""
        if edition_year:
            facts.append(f"This edition released: {edition_year}")
        if label:
            facts.append(f"Label: {label}")
        if primary:
            facts.append(f"Type: {' '.join([*secondary, primary])}")
        if orig.get("id"):
            facts.append(f"First edition: {orig.get('date') or first} {orig.get('country') or ''}".rstrip())
        if tracks:
            facts.append(f"Tracks: {tracks} on {len(media)} disc(s)")
        for typ, who in credits:
            facts.append(f"{typ.capitalize()}: {who}")
        for p in places:
            facts.append(f"Recorded at: {p}")
        for who, instr in personnel.items():
            facts.append(f"Performer: {who}" + (f" ({', '.join(instr)})" if instr else ""))
        for who in liner:
            facts.append(f"Liner notes: {who}")
        rels = [r for r in (rg_ent.get("relations") or []) + (rel_ent.get("relations") or []) if isinstance(r, dict) and r.get("url")]
        wd, wd_src = self.wikidata_facts([r for r in rg_ent.get("relations") or [] if isinstance(r, dict)], ALBUM_WD)
        # Wikidata describes the work, so its producer is the original's: when it names one, it wins over
        # recording credits (which can carry a reissue producer). Studio and label only fill gaps.
        if wd.get("Producer"):
            credits = [c for c in credits if c[0] != "producer"] + [("producer", x) for x in wd["Producer"]]
        if not places:
            places = list(wd.get("Recorded at") or [])[:2]
        if not label and wd.get("Record label"):
            label = wd["Record label"][0]
        sources = [Source("MusicBrainz", f"https://musicbrainz.org/release-group/{rg.get('id') or rid}", "musicbrainz",
                          "\n".join(facts), str(rg.get("id") or rid))]
        if wd_src:
            sources.append(wd_src)
        if tags and "tags" in self.enabled:
            tag_lines = [f"{k.capitalize()}: {', '.join(v)}" for k, v in sorted(tags.items())]
            sources.append(Source("File tags", "", "tags", "\n".join(tag_lines)))
        for fn in (self.wikipedia_source, self.discogs_source):
            s = fn(rels)
            if s:
                sources.append(s)
        sources.extend(self.page_sources(rels))
        # Recording-only credits for a role: when the article names some of those people, keep only those
        # (a reissue producer credited on the shared recordings is rarely in the article about the album).
        wiki = fold(" ".join(x.text for x in sources if x.family == "wikipedia"))
        if wiki:
            for role in rec_only:
                names = [w for t, w in credits if t == role]
                named = [w for w in names if fold(w) in wiki]
                if named and len(named) < len(names):
                    credits = [(t, w) for t, w in credits if t != role or w in named]
        subject = {
            "title": display, "tag_title": title, "artist": credit, "tag_artist": artist,
            "mbid": str(rg.get("id") or rid), "year": year, "first": first, "release_date": rdate,
            "label": label, "primary": primary, "secondary": secondary, "tracks": tracks,
            "discs": len(media), "credits": credits, "places": places, "tags": tags,
            "short_title": strip_edition(title), "edition_year": edition_year, "position": position, "studio_total": total, "genres": rg_tags,
            "personnel": personnel, "liner": liner, "original_release": str(orig.get("id") or ""),
        }
        extra = [artist, title, *(track_titles or [])]
        return Dossier("album", subject, facts, [s for s in sources if s.text or s.url], extra), ""
