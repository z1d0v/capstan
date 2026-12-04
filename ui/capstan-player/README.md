# capstan-player

Library index, MPD client, and MPRIS service for Capstan on the
NW-WM1AM2 and WM1ZM2. MIT. Python packages `capstan_library` and
`capstan_player`. Binaries `capstan-player-service`,
`capstan-player-index`, and `capstan-player-open`. User unit
`capstan-player.service`.

The index is the only writer of `~/.local/share/capstan-player/library.db`
and `stats.json`. It never writes under a Music folder and never rewrites
tags. Covers are read from embedded pictures or a folder image and cached
as thumbnails. Artist bios and album notes are optional JSON loaded from
`$CAPSTAN_BIOS` / `$CAPSTAN_ALBUMS`, `~/.local/share/capstan-player/`,
`/usr/share/capstan-player/`, or the packaged `data/` examples.

Default library root: `~/Music/Library` (or `~/.config/capstan-player/library.conf`).
An incremental rescan runs on startup and when MPD signals a `database` change.

See `../README.md` and `../INSTALL.md` for build, test, and install.
