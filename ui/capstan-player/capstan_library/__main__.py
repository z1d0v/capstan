"""CLI: python -m capstan_library --root ~/Music/Library"""
from __future__ import annotations

import argparse
import json
import sys

from .index import LibraryIndex, validate_stats
from .paths import default_roots


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Scan the music library into the AM2 index.")
    p.add_argument("--root", action="append", dest="roots", help="Library root (repeatable)")
    p.add_argument("--db", help="SQLite path (default: ~/.local/share/capstan-player/library.db)")
    p.add_argument("--stats", help="stats.json path")
    p.add_argument("--art-cache", help="Thumbnail cache directory")
    p.add_argument("--pretty", action="store_true")
    p.add_argument("--unknown", action="store_true",
                   help="Do not scan: list the index's 'unknown' quality tracks and why (reads headers only)")
    args = p.parse_args(argv)
    roots = args.roots or default_roots()
    if args.unknown:
        with LibraryIndex(db_path=args.db, stats_path=args.stats, art_cache=args.art_cache, roots=roots) as idx:
            report = idx.unknown_report()
        if not args.pretty:
            report = {k: v for k, v in report.items() if k != "tracks"} | {
                "examples": [t["path"] for t in report["tracks"][:10]]}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    with LibraryIndex(db_path=args.db, stats_path=args.stats, art_cache=args.art_cache, roots=roots) as idx:
        result = idx.scan(roots)
    fails = validate_stats(result)
    if fails:
        print("stats schema errors:", ", ".join(fails), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
