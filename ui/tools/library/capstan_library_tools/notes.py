"""Generate artist bios and album notes as the on-device loader's JSON.

For every artist and album in the music folder that has no entry yet in
``<data_dir>/{bios,albums}/index.json``, the generator:

1. gathers sources (notes_sources): MusicBrainz first, then Wikipedia and
   Wikidata for basic facts, Discogs for credits, file tags, and the
   Bandcamp, official, label and review pages MusicBrainz links to;
2. writes two short paragraphs with the extractive writer (sourced
   sentences built from the structured facts, no cloud or local model);
3. checks the draft (notes_check): every capitalised word and number must
   be in the sources, and the rules of docs/ARTIST-ALBUM-NOTES.md must
   hold. If the draft fails, nothing is written;
4. writes the JSON and merges index.json, or with --dry-run only prints it.

Entries already in the index are never touched, so hand-written files stay
as they are. --overwrite regenerates only files this tool wrote (they carry
a ``writer`` field). Skipped items are recorded in
``<data_dir>/.notes-state.json`` and tried again after notes_retry_days.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import Settings, fill_from_args, load
from .http import Client, HTTPError
from .mb import MusicBrainz
from .music import scan_library
from .notes_check import check
from .notes_sources import ALL_SOURCES, CachedFetch, Dossier, Gatherer
from .notes_state import Cache, State, default_cache_dir
from .notes_writers import Writer, detect_writer
from .overlap import check_dir
from .util import (
    album_keys,
    artist_keys,
    atomic_write_json,
    contains_ellipsis,
    expand,
    normalise,
    refuse_under_source,
    slugify,
)

INDEX = "index.json"


# ---------------------------------------------------------------------------
# Index helpers (shared with earlier versions of this tool)
# ---------------------------------------------------------------------------

def load_index(directory: Path) -> dict[str, str]:
    path = directory / INDEX
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def merge_index(index: dict[str, str], keys: list[str], slug: str) -> dict[str, str]:
    out = dict(index)
    for key in keys:
        existing = out.get(key)
        if existing and existing != slug:
            # Leave a different mapping alone so a hand-written file is not hijacked.
            continue
        out[key] = slug
    return out


def unique_slug(directory: Path, name: str, index: dict[str, str]) -> str:
    base = slugify(name)
    slug, n = base, 2
    while (directory / f"{slug}.json").is_file() or slug in index.values():
        slug = f"{base}-{n}"
        n += 1
        if n > 50:
            raise ValueError(f"could not allocate a slug for {name}")
    return slug


def write_record(directory: Path, slug: str, record: dict[str, Any], keys: list[str], *, overwrite: bool = False) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{slug}.json"
    if dest.is_file():
        if not overwrite:
            return "exists"
        if not is_generated(dest):
            return "hand-written"
    if contains_ellipsis(json.dumps(record, ensure_ascii=False)):
        return "ellipsis"
    atomic_write_json(dest, record)
    index = merge_index(load_index(directory), keys, slug)
    atomic_write_json(directory / INDEX, dict(sorted(index.items())))
    return "wrote"


def is_generated(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and bool(data.get("writer"))


def existing_slug(directory: Path, index: dict[str, str], keys: list[str]) -> str:
    for k in keys:
        if k in index:
            return index[k]
    return ""


# ---------------------------------------------------------------------------
# Compose and check
# ---------------------------------------------------------------------------

@dataclass
class Draft:
    paragraphs: list[str]
    writer: str
    notes: list[str] = field(default_factory=list)  # why earlier attempts failed


def compose(d: Dossier, writer: Writer) -> tuple[Draft | None, list[str]]:
    corpus = d.corpus() + "\n" + "\n".join(s.name for s in d.sources)
    copied_from = [s.text for s in d.sources if s.family not in ("musicbrainz", "tags")]
    failures: list[str] = []
    paras = (writer or Writer()).write(d)
    res = check(paras, d.kind, corpus, copied_from)
    if res.ok:
        return Draft(paras, (writer or Writer()).name, failures), failures
    failures.append("extractive: " + "; ".join(res.reasons()))
    return None, failures


def bio_record(d: Dossier, draft: Draft, tag_name: str, library: list[str], today: str) -> dict[str, Any]:
    s = d.subject
    aliases = [s["name"]]
    for a in [tag_name, *s.get("aliases", [])]:
        if a and a not in aliases and len(aliases) < 6:
            aliases.append(a)
    return {
        "name": s["name"],
        "aliases": aliases,
        "origin": s.get("origin") or s.get("country") or "",
        "years": s.get("years") or "",
        "genres": list(s.get("genres") or []),
        "paragraphs": draft.paragraphs,
        "bio": "\n\n".join(draft.paragraphs),
        "source": d.attribution(),
        "library": library,
        "writer": draft.writer,
        "generated": today,
    }


def album_record(d: Dossier, draft: Draft, today: str) -> dict[str, Any]:
    s = d.subject
    title = s.get("tag_title") or s["title"]
    aliases = [a for a in dict.fromkeys([s["title"]]) if a and a != title]
    artist = s.get("tag_artist") or s["artist"]
    artist_aliases = [s["artist"]] if s.get("artist") and s["artist"] != artist else []
    return {
        "title": title,
        "artist": artist,
        "aliases": aliases,
        "artist_aliases": artist_aliases,
        "year": s.get("year") or "",
        "label": s.get("label") or "",
        "recorded": ", ".join(s.get("places") or []),
        "paragraphs": draft.paragraphs,
        "notes": "\n\n".join(draft.paragraphs),
        "source": d.attribution(),
        "writer": draft.writer,
        "generated": today,
    }


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

@dataclass
class Report:
    log: list[str] = field(default_factory=list)
    planned: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)  # (kind, slug, record)
    writer: str = ""
    writer_log: list[str] = field(default_factory=list)
    lookups: int = 0      # source lookups made (one per artist or album tried)
    pending: int = 0      # items left for a later run (limit / keep_going)
    stopped: str = ""     # why the run stopped early, "" when it went through


def run(
    music: str | Path,
    data_dir: str | Path,
    mb: MusicBrainz,
    *,
    gatherer: Gatherer | None = None,
    writer: Writer | None = None,
    dry_run: bool = False,
    overwrite: bool = False,
    retry_now: bool = False,
    retry_days: int = 7,
    only: str = "",
    today: Callable[[], date] | None = None,
    albums: list[Any] | None = None,
    limit: int = 0,
    keep_going: Callable[[], bool] | None = None,
) -> Report:
    """Generate missing notes. ``albums`` (objects with .artist, .title and
    .tracks of .path/.title, like music.AlbumFolder) replaces the folder scan,
    so the player can pass its own index instead of re-reading every tag.
    ``limit`` caps the source lookups in this run (0 = no cap) and
    ``keep_going`` is asked before each lookup; when either stops the run,
    the rest waits for the next one (``report.pending``)."""
    source = expand(music) if music else None
    root = expand(data_dir)
    if source is not None:
        refuse_under_source(root, source, "notes")
    bios_dir, albums_dir = root / "bios", root / "albums"
    if not dry_run:
        bios_dir.mkdir(parents=True, exist_ok=True)
        albums_dir.mkdir(parents=True, exist_ok=True)
    today_fn = today or date.today
    stamp = today_fn().isoformat()
    state = State(root, write=not dry_run, today=today_fn)
    gatherer = gatherer or Gatherer(mb, mb.client)
    writer = writer or Writer()
    report = Report(writer=writer.name)
    bio_index, album_index = load_index(bios_dir), load_index(albums_dir)

    if albums is None:
        if source is None:
            raise ValueError("music folder or album list is required")
        albums = scan_library(source)
    else:
        albums = list(albums)
    if only:
        needle = normalise(only)
        albums = [a for a in albums if needle in normalise(a.artist) or needle in normalise(a.title)]
    by_artist: dict[str, list[str]] = {}
    for album in albums:
        by_artist.setdefault(album.artist, [])
        if album.title not in by_artist[album.artist]:
            by_artist[album.artist].append(album.title)

    def offline(exc: Exception) -> bool:
        return isinstance(exc, (OSError, HTTPError))

    lookups = [0]

    def may_look_up(what: str) -> bool:
        if report.stopped:
            report.pending += 1
            return False
        if limit and lookups[0] >= limit:
            report.stopped = f"limit of {limit} lookups reached"
        elif keep_going is not None and not keep_going():
            report.stopped = "conditions changed"
        if report.stopped:
            report.pending += 1
            report.log.append(f"stopped before {what}: {report.stopped}")
            return False
        lookups[0] += 1
        report.lookups = lookups[0]
        return True

    seen: set[str] = set()
    for artist, titles in by_artist.items():
        skey = normalise(artist)
        if skey in seen:
            continue
        seen.add(skey)
        keys = artist_keys(artist)
        slug = existing_slug(bios_dir, bio_index, keys)
        if slug and not (overwrite and is_generated(bios_dir / f"{slug}.json")):
            report.log.append(f"bio exists: {artist} ({slug})")
            continue
        if not retry_now and not state.due("bios", skey):
            report.log.append(f"bio waiting: {artist} (next try {state.get('bios', skey).get('next_try')})")
            continue
        if not may_look_up(f"bio {artist}"):
            continue
        try:
            dossier, reason = gatherer.artist(artist)
        except Exception as exc:
            if not offline(exc):
                raise
            state.skipped("bios", skey, f"network: {exc}", 0)
            report.log.append(f"bio skipped: {artist} (network: {exc}; retry next sync)")
            continue
        if dossier is None:
            state.skipped("bios", skey, reason, retry_days)
            report.log.append(f"bio skipped: {artist} ({reason})")
            continue
        draft, failures = compose(dossier, writer)
        if draft is None:
            state.skipped("bios", skey, "; ".join(failures), retry_days)
            report.log.append(f"bio skipped: {artist} (failed checks: {'; '.join(failures)})")
            continue
        rec = bio_record(dossier, draft, artist, titles, stamp)
        all_keys = list(dict.fromkeys(artist_keys(rec["name"]) + keys))
        slug = slug or unique_slug(bios_dir, rec["name"], bio_index)
        note = f" [{draft.writer}{'; fell back: ' + '; '.join(failures) if failures else ''}]"
        if dry_run:
            report.planned.append(("bio", slug, rec))
            report.log.append(f"bio would write: {artist} ({slug}){note}")
            continue
        status = write_record(bios_dir, slug, rec, all_keys, overwrite=overwrite)
        if status == "wrote":
            bio_index = merge_index(bio_index, all_keys, slug)
            state.wrote("bios", skey, slug, draft.writer, all_keys)
        report.log.append(f"bio {status}: {artist} ({slug}){note}")

    for album in albums:
        akey = normalise(f"{album.artist}|{album.title}")
        keys = album_keys(album.artist, album.title)
        slug = existing_slug(albums_dir, album_index, keys)
        label = f"{album.artist} - {album.title}"
        if slug and not (overwrite and is_generated(albums_dir / f"{slug}.json")):
            report.log.append(f"album exists: {label} ({slug})")
            continue
        if not retry_now and not state.due("albums", akey):
            report.log.append(f"album waiting: {label} (next try {state.get('albums', akey).get('next_try')})")
            continue
        if not may_look_up(f"album {label}"):
            continue
        try:
            dossier, reason = gatherer.album(
                album.artist, album.title, [t.path for t in album.tracks], [t.title for t in album.tracks]
            )
        except Exception as exc:
            if not offline(exc):
                raise
            state.skipped("albums", akey, f"network: {exc}", 0)
            report.log.append(f"album skipped: {label} (network: {exc}; retry next sync)")
            continue
        if dossier is None:
            state.skipped("albums", akey, reason, retry_days)
            report.log.append(f"album skipped: {label} ({reason})")
            continue
        draft, failures = compose(dossier, writer)
        if draft is None:
            state.skipped("albums", akey, "; ".join(failures), retry_days)
            report.log.append(f"album skipped: {label} (failed checks: {'; '.join(failures)})")
            continue
        rec = album_record(dossier, draft, stamp)
        all_keys = list(dict.fromkeys(keys + album_keys(rec["artist"], dossier.subject["title"])
                                      + album_keys(dossier.subject["artist"], dossier.subject["title"])))
        slug = slug or unique_slug(albums_dir, dossier.subject.get("short_title") or dossier.subject["title"], album_index)
        note = f" [{draft.writer}{'; fell back: ' + '; '.join(failures) if failures else ''}]"
        if dry_run:
            report.planned.append(("album", slug, rec))
            report.log.append(f"album would write: {label} ({slug}){note}")
            continue
        status = write_record(albums_dir, slug, rec, all_keys, overwrite=overwrite)
        if status == "wrote":
            album_index = merge_index(album_index, all_keys, slug)
            state.wrote("albums", akey, slug, draft.writer, all_keys)
        report.log.append(f"album {status}: {label} ({slug}){note}")

    state.save()
    # Rule: bio = artist only, album note = that album only; flag any repeat (release/0.6.0's overlap check).
    if not dry_run and root.is_dir():
        _, flagged = check_dir(root)
        report.log.extend(f"overlap FLAG (bio vs album repeat): {item}" for item in flagged)
    return report


def format_report(report: Report, *, show: bool = False) -> str:
    lines = ["capstan-fetch-notes"]
    lines.extend(f"  {item}" for item in report.writer_log)
    lines.extend(f"  {item}" for item in report.log)
    if show:
        for kind, slug, rec in report.planned:
            head = rec.get("name") or f"{rec.get('title')} / {rec.get('artist')}"
            facts = " · ".join(x for x in (rec.get("origin"), rec.get("years"), ", ".join(rec.get("genres") or []),
                                           rec.get("year"), rec.get("label"), rec.get("recorded")) if x)
            lines += ["", f"--- {kind} {slug}.json: {head}", f"    {facts}" if facts else ""]
            lines += [f"    {p}" for p in rec["paragraphs"]]
            lines.append("    sources: " + ", ".join(s.get("name", "") for s in rec.get("source") or []))
    wrote = sum(1 for x in report.log if " wrote:" in x or "would write:" in x)
    skipped = sum(1 for x in report.log if " skipped:" in x)
    lines.append(f"summary: {wrote} written{' (dry run)' if report.planned else ''}, {skipped} skipped, {len(report.log)} item(s)")
    return "\n".join(l for l in lines if l is not None) + "\n"


# ---------------------------------------------------------------------------
# Wiring from settings
# ---------------------------------------------------------------------------

def _read_secret(path: str) -> str:
    if not path:
        return ""
    p = expand(path)
    return p.read_text(encoding="utf-8").strip() if p.is_file() else ""


def build_from_settings(
    settings: Settings,
    *,
    dry_run: bool,
    interval: float = 1.0,
    fetch: Callable[..., Any] | None = None,
    mb: MusicBrainz | None = None,
    writer: Writer | None = None,
    no_cache: bool = False,
) -> tuple[MusicBrainz, Gatherer, Writer, list[str]]:
    import os

    cache = Cache(
        None if no_cache else (settings.notes_cache_dir or default_cache_dir()),
        float(settings.notes_cache_days or 30),
        write=not dry_run and not no_cache,
    )
    if mb is None:
        base = Client(user_agent=settings.user_agent, min_interval=interval, fetch=fetch, retries=3)
        base._fetch = CachedFetch(cache, base._fetch)
        mb = MusicBrainz(client=base, mb_base=settings.mb_base, min_interval=interval)
    web = Client(user_agent=settings.user_agent, min_interval=min(interval, 1.0), fetch=fetch, retries=2)
    web._fetch = CachedFetch(cache, web._fetch)
    token = os.environ.get("CAPSTAN_DISCOGS_TOKEN", "").strip() or _read_secret(settings.discogs_token_file)
    sources = [s for s in (settings.notes_sources or ",".join(ALL_SOURCES)).split(",") if s.strip()]
    gatherer = Gatherer(
        mb, web, sources=sources, language=settings.notes_language or "en", discogs_token=token,
        review_sites=(settings.notes_review_sites or "").split(","),
    )
    log: list[str] = []
    if writer is None:
        writer, log = detect_writer(settings)
    return mb, gatherer, writer, log


def generate(settings: Settings, *, dry_run: bool, interval: float = 1.0, overwrite: bool = False,
             retry_now: bool = False, only: str = "", writer: Writer | None = None, mb: MusicBrainz | None = None,
             fetch: Callable[..., Any] | None = None, no_cache: bool = False) -> Report:
    if not settings.music:
        raise ValueError("music folder is required (--music or config music=)")
    if not settings.data_dir:
        raise ValueError("data directory is required (--data-dir or config data_dir=)")
    mb, gatherer, writer, wlog = build_from_settings(
        settings, dry_run=dry_run, interval=interval, fetch=fetch, mb=mb, writer=writer, no_cache=no_cache)
    report = run(settings.music, settings.data_dir, mb, gatherer=gatherer, writer=writer, dry_run=dry_run,
                 overwrite=overwrite, retry_now=retry_now, retry_days=int(settings.notes_retry_days or 7), only=only)
    report.writer_log = wlog
    return report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="capstan-fetch-notes",
        description=(
            "generate artist bio and album note JSON for music that has none yet, from MusicBrainz, "
            "Wikipedia/Wikidata, Discogs, file tags and linked label, Bandcamp, official and review pages; "
            "written as sourced sentences on the device and fact-checked against those sources"
        ),
    )
    p.add_argument("--config", help="config file (key=value)")
    p.add_argument("--music", help="local music folder to scan (never written)")
    p.add_argument("--data-dir", dest="data_dir", help="directory that holds bios/ and albums/")
    p.add_argument("--user-agent", dest="user_agent", help="descriptive User-Agent for MusicBrainz")
    p.add_argument("--dry-run", action="store_true", help="fetch and draft, print what would be written, write nothing")
    p.add_argument("--show", action="store_true", help="print the drafted texts (implied by --dry-run)")
    p.add_argument("--only", default="", help="only artists or albums whose name contains this text")
    p.add_argument("--retry-now", action="store_true", help="ignore the retry dates in .notes-state.json")
    p.add_argument("--overwrite", action="store_true", help="regenerate files this tool wrote (never hand-written ones)")
    p.add_argument("--no-cache", action="store_true", help="do not read or write the HTTP cache")
    p.add_argument("--interval", type=float, default=1.0, help="minimum seconds between requests (default 1)")
    p.add_argument("--mb-base", dest="mb_base", help="MusicBrainz API base URL")
    return p


def main(argv: Sequence[str] | None = None, *, mb: MusicBrainz | None = None, writer: Writer | None = None,
         fetch: Callable[..., Any] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    settings = load(args.config, fill_from_args(args))
    try:
        report = generate(settings, dry_run=args.dry_run, interval=args.interval, overwrite=args.overwrite,
                          retry_now=args.retry_now, only=args.only, writer=writer, mb=mb, fetch=fetch,
                          no_cache=args.no_cache)
    except (ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"capstan-fetch-notes: {exc}\n")
        return 2
    sys.stdout.write(format_report(report, show=args.show or args.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
