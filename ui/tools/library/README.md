# Host-side library tools

Optional tools that run on a computer, not on the player. They prepare a
music library for Capstan: copy it over, fetch missing covers, draft
artist bios and album notes, and report tag problems.

The on-device side already lives in `capstan-player` (`capstan_library`
plus `capstan-player-index`): a read-only tag probe, cover extraction,
thumbnail cache, incremental SQLite index, and loaders for bios, album
notes, and lyrics. These host tools speak the same file names and JSON
the loader already understands.

The music source is treated as read-only. The tools never write into it
unless you pass `--write` (and, for tag edits, `--confirm`) to
`capstan-fix-tags`. Covers and notes go to separate output directories.
Nothing is hard-coded: host, user, key, and paths come from flags, the
environment, or a config file.

License: MIT.

## Commands

The scripts in `bin/` add this directory to `PYTHONPATH` so they work
without an install. From this directory:

```
bin/capstan-sync --help
bin/capstan-fetch-covers --help
bin/capstan-fetch-notes --help
bin/capstan-fix-tags --help
bin/capstan-analyze-replaygain --help
bin/capstan-time-server --help
```

Or, after `pip install -e .` (optional):

```
capstan-sync --help
capstan-analyze-replaygain --help
python3 -m capstan_library_tools sync --help
```

## Config

Default file: `~/.config/capstan-player/host.conf` (override with
`--config` or `CAPSTAN_HOST_CONF`). Same `key=value` style as the
player's `library.conf`. See `host.conf.example`.

Environment variables, when set, override the file; flags override both.

| key         | environment             | purpose                                      |
|-------------|-------------------------|----------------------------------------------|
| music       | `CAPSTAN_MUSIC`         | local music folder (read-only)               |
| host        | `CAPSTAN_SYNC_HOST`     | ssh host of the player                       |
| user        | `CAPSTAN_SYNC_USER`     | ssh user                                     |
| identity    | `CAPSTAN_SYNC_IDENTITY` | ssh private key                              |
| known_hosts | `CAPSTAN_SYNC_KNOWN_HOSTS` | ssh known_hosts file                     |
| port        | `CAPSTAN_SYNC_PORT`     | ssh port                                     |
| target      | `CAPSTAN_SYNC_TARGET`   | destination directory on the player          |
| covers_dir  | `CAPSTAN_COVERS_DIR`    | where fetched `cover.jpg` files are written  |
| data_dir    | `CAPSTAN_DATA_DIR`      | parent of `bios/` and `albums/`              |
| user_agent  | `CAPSTAN_USER_AGENT`    | MusicBrainz User-Agent (required by their API) |
| notes, notes_* | `CAPSTAN_NOTES_*`    | artist bios and album notes; see capstan-fetch-notes below |

There is no default host, user, or path.

## capstan-sync

Mirror a local music folder to the player with rsync. Dry-run by
default. `--delete` is off unless you pass it. The destination is a
single validated directory; paths that climb (`..`) or that would
target `/` or a home root are refused, so rsync is never pointed at
anything outside that directory.

```
# show what would be copied
bin/capstan-sync --music /path/to/Music --host player.example --user capstan \
    --identity ~/.ssh/id_ed25519 --target ~/Music/Library

# actually copy
bin/capstan-sync --config ~/.config/capstan-player/host.conf --apply

# local copy (for example onto a mounted volume)
bin/capstan-sync --music /path/to/Music --target /mnt/player/Music/Library --apply
```

The summary lists created, updated, and deleted entries. Source audio is
never modified. Mac metadata is skipped by default (`.DS_Store`, `._*`,
`.Spotlight-V100`, `.Trashes`, `.fseventsd`, and the Finder `Icon\r`
file). Pass `--no-default-excludes` to copy those too.

`--replaygain` (off by default) writes ReplayGain data onto the
destination only, never into the music source and never into the audio
files themselves. It reads a `replaygain.json` catalog (`--replaygain-json`,
or `$CAPSTAN_REPLAYGAIN`, or `data_dir/replaygain.json`, or
`~/.local/share/capstan-player/replaygain.json`) and, when applying,
writes one `.capstan-replaygain` sidecar per album directory on the
destination, plus a copy of the catalog at the library root for the
device index and display. Dry-run lists the sidecars it would write.
`--delete` will not remove those files: rsync is always passed a protect
filter for `.capstan-replaygain` and `replaygain.json`.

The sidecar is UTF-8 TSV. The first line is `#capstan-rg 1`. Each
following line is `filename`, `track_gain_db`, `track_peak`,
`album_gain_db`, `album_peak`, separated by tabs. `filename` is the
basename in that album directory. A field is left empty when the value
is missing. Peaks are linear, not dB. The decimal separator is always
`.`; gains have two decimal places and peaks six. Writes are atomic
(temp file plus rename). Capstan's patched MPD reads the sidecar as
a fallback when a file has no ReplayGain tags.

```
#capstan-rg 1
01-intro.mp3	-7.32	0.988123	-8.10	0.995000
02-outro.mp3	-6.50	0.901000	-8.10	0.995000
03 - Café Theme.flac		0.850000	-8.10	
```

```
# preview the sidecars a run would write
bin/capstan-sync --music /path/to/Music --target /mnt/player/Music/Library \
    --replaygain --replaygain-json ~/Capstan/data/replaygain.json

# write them on the destination after the copy
bin/capstan-sync --music /path/to/Music --target /mnt/player/Music/Library \
    --replaygain --replaygain-json ~/Capstan/data/replaygain.json --apply
```

## capstan-analyze-replaygain

Measure a local music folder with `ffmpeg` `ebur128=peak=true` and write a
`replaygain.json` catalog. Opt-in and incremental: tracks whose size and
mtime have not changed are skipped. The music source is never written.
Track gain is the ReplayGain 2.0 reference (−18 LUFS) minus the track's
integrated loudness; album gain uses the album's combined loudness.
Peaks are true-peak, stored as linear values. DSD (`.dsf` / `.dff`) is
measured when ffmpeg can decode it; otherwise the file is skipped and a
note is recorded.

```
bin/capstan-analyze-replaygain --music /path/to/Music \
    --output ~/Capstan/data/replaygain.json
```

Then copy the catalog onto the player with `capstan-sync --replaygain`,
which writes the per-album `.capstan-replaygain` sidecars. `--force`
re-measures every track.

## capstan-fetch-covers

For album folders that have no folder image (`cover.jpg`, `folder.jpg`,
`front.jpg`, or `cover.png`), look up the release on MusicBrainz and
save a `cover.jpg` from the Cover Art Archive into a separate output
directory. The music source is not touched. Images are resized to 640 pixels on the long side by default, which
matches the player's full-screen cover size. Pass `--size 1200` for
the larger Cover Art Archive front.

Requests use a descriptive User-Agent and wait at least one second
between MusicBrainz calls (override with `--interval` only for tests).

```
bin/capstan-fetch-covers --music /path/to/Music --output /path/to/covers
```

Copy the resulting `cover.jpg` files into the matching album folders
yourself when you are happy with them.

## capstan-fetch-notes (artist bios and album notes)

Writes a short artist bio and album note for every artist and album in
your music folder that has none yet, in the JSON the player already reads
(`~/.local/share/capstan-player/{bios,albums}/`). The texts follow
[docs/ARTIST-ALBUM-NOTES.md](../../../docs/ARTIST-ALBUM-NOTES.md); the
design is in [docs/NOTES-GENERATOR-DESIGN.md](../../../docs/NOTES-GENERATOR-DESIGN.md).

How it works, per artist or album:

1. **Sources.** MusicBrainz identifies the artist or album and gives the
   basic facts (dates, members, labels, discography, credits). From the
   links MusicBrainz holds it then reads Wikipedia and Wikidata (basic
   facts only), Discogs (credits, profile), and the Bandcamp, official,
   label and review pages; credit tags in your files (`PRODUCER`,
   `ENGINEER`, `LABEL`) count too. Web pages are read only when their
   `robots.txt` allows it. Nothing is guessed: no MusicBrainz match means
   no text.
2. **Writer.** The built-in **extractive** writer builds two short
   paragraphs of plain sentences from those facts. There is no cloud API
   and no local-model option: the same path runs on every player.
3. **Fact check.** Every draft must pass the same check: each name and
   number must appear in the sources, the rules (no ellipsis, no "in this
   library", no listening advice in a bio, no second person, no hype,
   sensible length) must hold, and no run of ten words may be copied from
   a source. If the draft fails, nothing is written and the page keeps
   "no bio yet".
4. **Write.** New files go to `data_dir/bios` and `data_dir/albums` and
   their names are merged into `index.json`. Every file lists the pages
   it was built from in `source`, and which writer produced it in
   `writer`.

Safety:

- Anything already in `index.json` is left alone, so hand-written files
  are never replaced. `--overwrite` only regenerates files this tool wrote.
- Skipped items (no match, too little to say, failed checks) are kept in
  `data_dir/.notes-state.json` and tried again after `notes_retry_days`
  (7 by default). Network errors are retried on the next run.
- Fetched pages are cached in `~/.cache/capstan-notes` (or
  `$XDG_CACHE_HOME/capstan-notes`, or `notes_cache_dir`) for
  `notes_cache_days` (30) days.
- `--dry-run` fetches and drafts but writes nothing: no files, no state, no
  cache. It prints every text it would write and which writer it used.

### Run it by hand

```
bin/capstan-fetch-notes --config ~/.config/capstan-player/host.conf --dry-run
bin/capstan-fetch-notes --config ~/.config/capstan-player/host.conf
bin/capstan-fetch-notes --only "Portishead" --dry-run          # one artist
```

### Run it after every sync

Add `notes=on` and a `data_dir` to `host.conf`. Then every
`capstan-sync --apply` ends with a notes step:

1. it reads the player's existing `bios/` and `albums/` into `data_dir`, so
   texts already on the player, hand-written or not, are never redone;
2. it generates notes for what is still missing;
3. it copies only the new files to the player (`--ignore-existing`, nothing
   on the player is replaced), then the merged `index.json` files, keeping a
   dated `index.json.bak-YYYYMMDD-HHMMSS` on the player.

A plain `capstan-sync` (dry run) also shows what the notes step would
write, without writing anything. `--notes` / `--no-notes` override the
config for one run. The player picks the new texts up by itself (the
loader re-reads `index.json` when it changes); older player builds need
the player UI restarted.

### Notes settings

| key | default | purpose |
|---|---|---|
| `notes` | off | `on` runs the notes step after `capstan-sync` |
| `data_dir` | none | where generated `bios/`, `albums/` and the state file live |
| `notes_target` | `~/.local/share/capstan-player` | the player directory that holds `bios/` and `albums/` |
| `notes_sources` | all | comma list from `musicbrainz,wikidata,wikipedia,discogs,bandcamp,label,official,reviews,tags` |
| `notes_review_sites` | any MusicBrainz-linked review | comma list of review hosts to allow, e.g. `pitchfork.com,theguardian.com` |
| `discogs_token_file` | none | optional Discogs token (the linked pages work without one) |
| `notes_language` | `en` | Wikipedia language |
| `notes_retry_days` | `7` | wait before retrying a skipped item |
| `notes_cache_dir`, `notes_cache_days` | `~/.cache/capstan-notes`, `30` | page cache |
| `user_agent` | built-in | sent to MusicBrainz and every site; put your contact in it |

Each key also has an environment variable (`CAPSTAN_NOTES`,
`CAPSTAN_NOTES_SOURCES`, and so on: `CAPSTAN_` plus the key in capitals).

## capstan-fix-tags

Scan a music folder and report:

- missing `albumartist`
- missing sort tags when the display name would sort differently
- inconsistent artist spellings (for example "The Beatles" and "Beatles")

Sort tag suggestions handle a leading English article (`The Beatles` →
`Beatles, The`) and a trailing "at/in/on the …" phrase (`Jazz at the
Pawnshop` → `Pawnshop, Jazz at the`).

Report only, by default. To write tags you need mutagen, `--write`, and
`--confirm`. Spelling changes still stay report-only unless you also
pass `--fix-spellings`.

```
bin/capstan-fix-tags /path/to/Music
bin/capstan-fix-tags /path/to/Music --json
bin/capstan-fix-tags /path/to/Music --write --confirm
```

## Tests

From this directory:

```
python3 -m unittest discover -s tests -v
```

The tests use a temporary music tree, a fake rsync, and mocked HTTP.
They do not touch a real player or a personal library. The main Capstan
test runner also discovers them (`tests/run_tests.sh` in the tree root).

## Dependencies

Python 3.11 or newer. stdlib plus rsync for `capstan-sync`. `ffmpeg` (with the ebur128 filter) is required only for `capstan-analyze-replaygain`. Optional:

- mutagen — required only for `capstan-fix-tags --write`
- Pillow — used to resize fetched covers when it is installed; otherwise
  the original Cover Art Archive image is saved as-is

## capstan-time-server

The player's clock restarts from 1970 when its RTC loses power, and it usually
has no internet. With `usb = yes` in the player's `/etc/capstan/clock.conf`
(off by default, since nothing can be assumed to run on the computer), when
its USB network to this computer comes up the player's `capstan-clock` asks
this computer for the time (SNTP, UDP port 11123), sets
its clock and writes its RTC, at most once an hour. `capstan-time-server` is
the small SNTP server that answers; it serves this computer's clock and nothing
else, needs no root, and runs on the Python 3.9 that ships with macOS.

```
bin/capstan-time-server                  # foreground, logs each answer
bin/capstan-time-server --print-launchd > ~/Library/LaunchAgents/org.capstan.time-server.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.capstan.time-server.plist
bin/capstan-time-server --print-systemd > ~/.config/systemd/user/capstan-time-server.service
systemctl --user enable --now capstan-time-server
```

An NTP server the computer already runs works as well (the player tries port
123 after 11123); for chrony, `allow 10.55.0.0/24`.
