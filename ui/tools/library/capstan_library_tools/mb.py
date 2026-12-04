"""MusicBrainz and Cover Art Archive lookups.

Honours a descriptive User-Agent and the MusicBrainz 1 request/second
limit. official_urls() leaves Wikipedia, Wikidata and similar
encyclopaedia links out; the notes generator reads those itself
(notes_sources) for basic facts only, never as text to copy.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from . import USER_AGENT
from .http import Client, HTTPError, mb_url

WIKI_REL_TYPES = {
    "wikipedia",
    "wikidata",
    "wikimedia commons",
    "biography",  # often a Wikipedia link in the wild
}
WIKI_HOST_BITS = ("wikipedia.org", "wikidata.org", "wikimedia.org", "dbpedia.org")


def is_wiki_url(url: str) -> bool:
    low = (url or "").lower()
    return any(bit in low for bit in WIKI_HOST_BITS)


class MusicBrainz:
    def __init__(
        self,
        client: Client | None = None,
        mb_base: str = "https://musicbrainz.org/ws/2",
        caa_base: str = "https://coverartarchive.org",
        user_agent: str = USER_AGENT,
        min_interval: float = 1.0,
    ) -> None:
        self.mb_base = mb_base.rstrip("/")
        self.caa_base = caa_base.rstrip("/")
        self.client = client or Client(user_agent=user_agent, min_interval=min_interval)

    # --- search / lookup ---------------------------------------------------

    def search_release(self, artist: str, album: str, limit: int = 5) -> dict[str, Any] | None:
        query = f'release:"{album}" AND artist:"{artist}"'
        url = mb_url(self.mb_base, "release", {"query": query, "fmt": "json", "limit": str(limit)})
        data = self.client.get_json_or_none(url)
        if not data:
            return None
        releases = data.get("releases") or []
        return releases[0] if releases else None

    def search_artist(self, name: str, limit: int = 5) -> dict[str, Any] | None:
        url = mb_url(self.mb_base, "artist", {"query": f'artist:"{name}"', "fmt": "json", "limit": str(limit)})
        data = self.client.get_json_or_none(url)
        if not data:
            return None
        artists = data.get("artists") or []
        return artists[0] if artists else None

    def lookup_artist(self, mbid: str) -> dict[str, Any] | None:
        inc = "aliases+tags+annotation+url-rels+area+begin-area+end-area"
        url = mb_url(self.mb_base, f"artist/{mbid}", {"fmt": "json", "inc": inc})
        return self.client.get_json_or_none(url)

    def lookup_release(self, mbid: str) -> dict[str, Any] | None:
        inc = "aliases+labels+release-groups+annotation+url-rels+media+artist-credits"
        url = mb_url(self.mb_base, f"release/{mbid}", {"fmt": "json", "inc": inc})
        return self.client.get_json_or_none(url)

    def lookup_release_group(self, mbid: str) -> dict[str, Any] | None:
        inc = "aliases+annotation+url-rels+artist-credits+releases"
        url = mb_url(self.mb_base, f"release-group/{mbid}", {"fmt": "json", "inc": inc})
        return self.client.get_json_or_none(url)

    def find_artist(self, name: str) -> dict[str, Any] | None:
        hit = self.search_artist(name)
        if not hit:
            return None
        mbid = hit.get("id")
        if not mbid:
            return hit
        full = self.lookup_artist(mbid)
        return full or hit

    def find_release(self, artist: str, album: str) -> dict[str, Any] | None:
        hit = self.search_release(artist, album)
        if not hit:
            return None
        mbid = hit.get("id")
        if not mbid:
            return hit
        full = self.lookup_release(mbid)
        return full or hit

    # --- cover art ---------------------------------------------------------

    def cover_bytes(self, release: dict[str, Any], size: int = 640) -> tuple[bytes, str] | None:
        """Return (image_bytes, source_url) for a release, or None.

        Tries Cover Art Archive front at a size close to `size`, then the
        release-group front. Does not write any files.
        """
        release_id = release.get("id") or ""
        rg = release.get("release-group") or {}
        rg_id = rg.get("id") or ""
        caa_size = _caa_front_size(size)
        candidates: list[str] = []
        if release_id:
            candidates.append(f"{self.caa_base}/release/{quote(release_id)}/front-{caa_size}")
            candidates.append(f"{self.caa_base}/release/{quote(release_id)}/front")
        if rg_id:
            candidates.append(f"{self.caa_base}/release-group/{quote(rg_id)}/front-{caa_size}")
            candidates.append(f"{self.caa_base}/release-group/{quote(rg_id)}/front")
        for url in candidates:
            try:
                body = self.client.get_bytes(url, accept="image/*")
            except HTTPError as exc:
                if exc.status in {404, 400, 405}:
                    continue
                raise
            if body and (body.startswith(b"\xff\xd8") or body.startswith(b"\x89PNG")):
                return body, url
        return None


def _caa_front_size(size: int) -> int:
    """Cover Art Archive serves front-250, front-500, front-1200."""
    if size <= 250:
        return 250
    if size <= 500:
        return 500
    return 1200


def official_urls(entity: dict[str, Any]) -> list[dict[str, str]]:
    """Attribution links, excluding encyclopaedia sources."""
    out: list[dict[str, str]] = []
    for rel in entity.get("relations") or []:
        if not isinstance(rel, dict):
            continue
        typ = str(rel.get("type") or "").strip().lower()
        url = ""
        target = rel.get("url")
        if isinstance(target, dict):
            url = str(target.get("resource") or "")
        elif isinstance(target, str):
            url = target
        if not url or typ in WIKI_REL_TYPES or is_wiki_url(url):
            continue
        out.append({"name": typ or "url", "url": url})
    return out


def area_name(entity: dict[str, Any], *keys: str) -> str:
    for key in keys or ("area", "begin-area"):
        area = entity.get(key) or {}
        if isinstance(area, dict) and area.get("name"):
            return str(area["name"])
    return ""


def life_span_text(entity: dict[str, Any]) -> str:
    span = entity.get("life-span") or {}
    if not isinstance(span, dict):
        return ""
    begin = str(span.get("begin") or "").strip()
    end = str(span.get("end") or "").strip()
    begin_year = begin[:4] if begin else ""
    end_year = end[:4] if end else ""
    if begin_year and end_year:
        return f"{begin_year}–{end_year}"
    if begin_year and span.get("ended"):
        return f"{begin_year}–"
    if begin_year:
        return f"{begin_year}–"
    return ""


def tag_names(entity: dict[str, Any], limit: int = 3) -> list[str]:
    tags = entity.get("tags") or []
    ranked = []
    for tag in tags:
        if not isinstance(tag, dict):
            continue
        name = str(tag.get("name") or "").strip()
        count = int(tag.get("count") or 0)
        if name:
            ranked.append((count, name))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    # Keep short, specific-looking tags; drop very generic ones if we have better.
    return [name for _, name in ranked[:limit]]


def label_name(release: dict[str, Any]) -> str:
    infos = release.get("label-info") or []
    for info in infos:
        if not isinstance(info, dict):
            continue
        label = info.get("label") or {}
        name = str(label.get("name") or "").strip()
        if name:
            return name
    return ""


def release_year(release: dict[str, Any]) -> str:
    for key in ("date",):
        date = str(release.get(key) or "").strip()
        if date:
            return date[:4]
    rg = release.get("release-group") or {}
    date = str(rg.get("first-release-date") or "").strip()
    return date[:4] if date else ""


def annotation_text(entity: dict[str, Any]) -> str:
    """Return a cleaned MusicBrainz annotation, or empty if it is unusable.

    Annotations that contain an ellipsis, or that look like a Wikipedia
    extract, are dropped rather than copied.
    """
    raw = entity.get("annotation")
    if isinstance(raw, dict):
        text = str(raw.get("text") or "")
    else:
        text = str(raw or "")
    text = text.strip()
    if not text:
        return ""
    low = text.lower()
    if "..." in text or "…" in text:
        return ""
    if "wikipedia" in low or "wikidata" in low:
        return ""
    # Keep it short: first two paragraphs, no markup-heavy dumps.
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    keep = [p for p in paras if not p.startswith("=") and "http://" not in p.lower()]
    return "\n\n".join(keep[:2]).strip()


def artist_credit_name(entity: dict[str, Any]) -> str:
    credit = entity.get("artist-credit") or []
    if not credit:
        return str(entity.get("name") or entity.get("title") or "")
    parts: list[str] = []
    for item in credit:
        if isinstance(item, str):
            parts.append(item)
            continue
        if not isinstance(item, dict):
            continue
        name = item.get("name") or (item.get("artist") or {}).get("name") or ""
        parts.append(str(name))
        parts.append(str(item.get("joinphrase") or ""))
    return "".join(parts).strip()
