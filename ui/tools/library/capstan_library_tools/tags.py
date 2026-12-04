"""Report (and optionally fix) common tag problems.

Report-only is the default and never writes to audio files. Writing
requires both --write and --confirm, and mutagen.

Sort tags are suggested for:
- a leading English article (The / A / An), e.g. "The Beatles" -> "Beatles, The"
- a trailing "at/in/on the <word>" phrase, e.g. "Jazz at the Pawnshop" ->
  "Pawnshop, Jazz at the"

Inconsistent artist spellings are reported as clusters. They are not
rewritten unless --fix-spellings is also given, because choosing the
wrong canonical form is destructive.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .config import fill_from_args, load
from .music import AlbumFolder, scan_library
from .util import expand, fingerprint_name

ARTICLES = ("The", "A", "An")
_PREP = r"at|in|on"


@dataclass
class Issue:
    kind: str
    path: str
    field: str
    current: str
    suggested: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "path": self.path,
            "field": self.field,
            "current": self.current,
            "suggested": self.suggested,
            "detail": self.detail,
        }


def move_leading_article(name: str) -> str | None:
    text = (name or "").strip()
    for article in ARTICLES:
        prefix = article + " "
        if len(text) > len(prefix) and text[: len(prefix)].casefold() == prefix.casefold():
            rest = text[len(article):].lstrip()
            if rest:
                # Preserve the article's original capitalisation.
                seen = text[: len(article)]
                return f"{rest}, {seen}"
    return None


def move_prepositional_noun(name: str) -> str | None:
    """'Jazz at the Pawnshop' -> 'Pawnshop, Jazz at the'."""
    import re

    text = (name or "").strip()
    match = re.match(
        rf"^(?P<head>.+?)\s+(?P<prep>{_PREP})\s+the\s+(?P<word>[\w''-]+)$",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    word = match.group("word")
    if len(word) < 3:
        return None
    head = match.group("head")
    prep = match.group("prep")
    return f"{word}, {head} {prep} the"


def suggested_sort(name: str) -> str | None:
    """Return a sort form when it differs from the display name."""
    text = (name or "").strip()
    if not text:
        return None
    # Prefer the distinctive-noun form when both could apply.
    moved = move_prepositional_noun(text)
    if moved is None:
        moved = move_leading_article(text)
    if moved and moved != text:
        return moved
    return None


def _preferred_spelling(forms: list[str]) -> str:
    """Most frequent form, then longest (so 'The X' wins over 'X')."""
    from collections import Counter

    counts = Counter(forms)
    return sorted(counts, key=lambda form: (-counts[form], -len(form), form.casefold()))[0]


def _dominant_artist(album: AlbumFolder) -> str:
    values = [t.artist for t in album.tracks if t.artist]
    if not values:
        return album.artist
    groups: dict[str, list[str]] = {}
    for value in values:
        groups.setdefault(fingerprint_name(value) or value.casefold(), []).append(value)
    if len(groups) > 1:
        # Distinct artists on the same album, not just spelling variants.
        return "Various Artists"
    return _preferred_spelling(next(iter(groups.values())))


def inspect_album(album: AlbumFolder) -> list[Issue]:
    issues: list[Issue] = []
    dominant = _dominant_artist(album)
    album_sort = suggested_sort(album.title)
    for track in album.tracks:
        rel = str(track.path)
        if not track.albumartist:
            issues.append(
                Issue(
                    kind="missing_albumartist",
                    path=rel,
                    field="albumartist",
                    current="",
                    suggested=dominant,
                    detail="track has no albumartist tag",
                )
            )
        artist_sort = suggested_sort(track.artist)
        if artist_sort and not track.tags.get("artistsort"):
            issues.append(
                Issue(
                    kind="missing_sort",
                    path=rel,
                    field="artistsort",
                    current=track.tags.get("artistsort") or "",
                    suggested=artist_sort,
                    detail=f"artist {track.artist!r}",
                )
            )
        wanted_albumartist = track.albumartist or dominant
        aa_sort = suggested_sort(wanted_albumartist)
        if aa_sort and not track.tags.get("albumartistsort"):
            issues.append(
                Issue(
                    kind="missing_sort",
                    path=rel,
                    field="albumartistsort",
                    current=track.tags.get("albumartistsort") or "",
                    suggested=aa_sort,
                    detail=f"album artist {wanted_albumartist!r}",
                )
            )
        if album_sort and not track.tags.get("albumsort"):
            issues.append(
                Issue(
                    kind="missing_sort",
                    path=rel,
                    field="albumsort",
                    current=track.tags.get("albumsort") or "",
                    suggested=album_sort,
                    detail=f"album {album.title!r}",
                )
            )
        title_sort = suggested_sort(track.title)
        if title_sort and not track.tags.get("titlesort"):
            issues.append(
                Issue(
                    kind="missing_sort",
                    path=rel,
                    field="titlesort",
                    current=track.tags.get("titlesort") or "",
                    suggested=title_sort,
                    detail=f"title {track.title!r}",
                )
            )
    return issues


def spelling_clusters(albums: Iterable[AlbumFolder]) -> list[Issue]:
    """Group artist / albumartist spellings that fold to the same key."""
    groups: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for album in albums:
        for track in album.tracks:
            for field_name, value in (
                ("artist", track.artist),
                ("albumartist", track.albumartist),
            ):
                if not value:
                    continue
                key = fingerprint_name(value)
                if not key:
                    continue
                groups[key][value].append(str(track.path))
    issues: list[Issue] = []
    for key, forms in sorted(groups.items()):
        if len(forms) < 2:
            continue
        # Suggest the most frequent spelling, breaking ties by longest
        # (so "The Beatles" wins over "Beatles") then alphabetically.
        ranked = sorted(
            forms.items(),
            key=lambda item: (-len(item[1]), -len(item[0]), item[0].casefold()),
        )
        suggested = ranked[0][0]
        variants = ", ".join(form for form, _ in ranked)
        # One issue per file that does not already use the suggested form.
        for form, paths in forms.items():
            if form == suggested:
                continue
            for path in paths:
                issues.append(
                    Issue(
                        kind="spelling",
                        path=path,
                        field="artist",
                        current=form,
                        suggested=suggested,
                        detail=f"spellings in this cluster: {variants}",
                    )
                )
    return issues


def inspect_library(root: str | Path) -> tuple[list[AlbumFolder], list[Issue]]:
    albums = scan_library(root)
    issues: list[Issue] = []
    for album in albums:
        issues.extend(inspect_album(album))
    issues.extend(spelling_clusters(albums))
    return albums, issues


def format_report(issues: list[Issue], *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps([i.as_dict() for i in issues], indent=2, ensure_ascii=False) + "\n"
    if not issues:
        return "capstan-fix-tags: no problems found\n"
    lines = [f"capstan-fix-tags: {len(issues)} issue(s)"]
    for issue in issues:
        lines.append(
            f"  {issue.kind}: {issue.field} {issue.path} "
            f"current={issue.current!r} suggested={issue.suggested!r}"
            + (f" ({issue.detail})" if issue.detail else "")
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Writes (mutagen only)
# ---------------------------------------------------------------------------

class WriteError(RuntimeError):
    pass


def _mutagen_save(path: Path, updates: dict[str, str]) -> None:
    try:
        import mutagen  # type: ignore
    except ImportError as exc:
        raise WriteError("mutagen is required for --write") from exc
    try:
        audio = mutagen.File(str(path), easy=True)
    except Exception as exc:
        raise WriteError(f"could not open {path}: {exc}") from exc
    if audio is None:
        raise WriteError(f"mutagen does not recognise {path}")
    for key, value in updates.items():
        audio[key] = [value]
    try:
        audio.save()
    except Exception as exc:
        raise WriteError(f"could not save {path}: {exc}") from exc


def planned_updates(
    issues: Iterable[Issue],
    *,
    fix_spellings: bool = False,
) -> dict[str, dict[str, str]]:
    """path -> field -> suggested value, skipping spelling unless asked."""
    planned: dict[str, dict[str, str]] = defaultdict(dict)
    for issue in issues:
        if issue.kind == "spelling" and not fix_spellings:
            continue
        if not issue.suggested:
            continue
        planned[issue.path][issue.field] = issue.suggested
    return dict(planned)


def apply_updates(
    updates: dict[str, dict[str, str]],
    *,
    writer=None,
) -> list[str]:
    writer = writer or _mutagen_save
    log: list[str] = []
    for path, fields in sorted(updates.items()):
        writer(Path(path), fields)
        changed = ", ".join(f"{k}={v!r}" for k, v in fields.items())
        log.append(f"wrote {path}: {changed}")
    return log


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="capstan-fix-tags",
        description=(
            "report missing albumartist tags, missing sort tags, and inconsistent "
            "artist spellings. writing is off unless both --write and --confirm are given"
        ),
    )
    p.add_argument("music", nargs="?", help="music folder or a single audio file")
    p.add_argument("--config", help="config file (key=value)")
    p.add_argument("--music", dest="music_flag", help="music folder (alternative to the positional path)")
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    p.add_argument("--write", action="store_true", help="write suggested tags (requires --confirm and mutagen)")
    p.add_argument("--confirm", action="store_true", help="required together with --write before any file is changed")
    p.add_argument(
        "--fix-spellings",
        action="store_true",
        help="with --write, also rewrite artist spellings to the suggested form",
    )
    return p


def main(argv: Sequence[str] | None = None, *, writer=None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    settings = load(args.config, fill_from_args(args))
    root = args.music_flag or args.music or settings.music
    if not root:
        sys.stderr.write("capstan-fix-tags: music folder is required\n")
        return 2
    root_p = expand(root)
    if not root_p.exists():
        sys.stderr.write(f"capstan-fix-tags: music folder not found: {root_p}\n")
        return 2
    try:
        _albums, issues = inspect_library(root_p)
    except (ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"capstan-fix-tags: {exc}\n")
        return 2
    sys.stdout.write(format_report(issues, as_json=args.json))
    if not args.write:
        return 0
    if not args.confirm:
        sys.stderr.write(
            "capstan-fix-tags: --write requires --confirm; no files were changed\n"
        )
        return 2
    updates = planned_updates(issues, fix_spellings=args.fix_spellings)
    if not updates:
        sys.stdout.write("capstan-fix-tags: nothing to write\n")
        return 0
    try:
        log = apply_updates(updates, writer=writer)
    except WriteError as exc:
        sys.stderr.write(f"capstan-fix-tags: {exc}\n")
        return 1
    for line in log:
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
