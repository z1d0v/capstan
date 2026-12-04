"""Dispatch `python3 -m capstan_library_tools <command>`."""
from __future__ import annotations

import sys

from .covers import main as covers_main
from .notes import main as notes_main
from .sync import main as sync_main
from .tags import main as tags_main
from .analyze import main as analyze_main
from .timeserve import main as timeserve_main

COMMANDS = {
    "sync": sync_main,
    "fetch-covers": covers_main,
    "fetch-notes": notes_main,
    "fix-tags": tags_main,
    "analyze-replaygain": analyze_main,
    "time-server": timeserve_main,
}

USAGE = """usage: python3 -m capstan_library_tools <command> [options]

commands:
  sync            mirror a music folder to the player (dry-run by default)
  fetch-covers    look up missing folder covers on MusicBrainz and Cover Art Archive
  fetch-notes     write missing artist bios and album notes (multi-source, fact-checked)
  fix-tags        report (or, with --write --confirm, fix) tag problems
  analyze-replaygain  measure the library with ffmpeg ebur128 into replaygain.json
  time-server     answer the player's SNTP time queries over the USB cable
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(USAGE)
        return 0
    cmd = args[0]
    if cmd not in COMMANDS:
        sys.stderr.write(f"unknown command: {cmd}\n{USAGE}")
        return 2
    return COMMANDS[cmd](args[1:])


if __name__ == "__main__":
    sys.exit(main())
