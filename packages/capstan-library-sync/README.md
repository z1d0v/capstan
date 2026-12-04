# capstan-library-sync

The player keeps its own library current. Add music by any means (a copy over USB or the network, a card reader)
and it shows up in the library; when the player is charging on Wi-Fi, artists and albums without notes get a short,
sourced bio and album note. Nothing is downloaded and nothing has to run on a computer.

## What it does

**Index** (`index = yes`)

- Watches the player's library roots (`~/.config/capstan-player/library.conf`, default `~/Music/Library`, or
  `roots =` here) with inotify: directories only, names created, removed or renamed and files finished writing.
  Dot-files (rsync and Finder temporaries) are ignored; the rename that follows counts.
- After `quiet_s` (20 s) without further changes it calls `org.capstan.Player.Rescan` on the user bus: MPD
  `update` plus the player's incremental index scan (only new or changed files are probed). The player stays
  the only writer of its index.
- At start (after `start_delay_s`) it compares a fingerprint of every music directory's mtime with the last one,
  so music copied while the player was off is indexed, and an unchanged library is not rescanned.
- A mount table change (a card inserted or removed) re-reads the roots and re-checks.
- While music plays on the low-power output the rescan is put off (`defer_while_lowpower`).

**Notes** (`notes = yes`)

- Runs only while the player is charging and Wi-Fi has a default route, as its own user unit
  (`capstan-library-notes.service`: nice 19, idle CPU and I/O class). Never on battery: notes never wake the
  player or keep it awake on battery.
- For artists and albums with no entry in `~/.local/share/capstan-player/{bios,albums}/index.json`. Sources:
  reviews, interviews and liner notes the artist's MusicBrainz page links to (label, Bandcamp, official site,
  review sites), Discogs credits (free token), file tags; MusicBrainz, Wikidata and Wikipedia for the basic facts
  (dates, line-up, discography). Every name and number is checked against the sources and the rules in
  `docs/ARTIST-ALBUM-NOTES.md` (bios are about the artist, not the album playing; album notes are about when and
  why it was made and why it matters). Each entry lists its sources. Entries that exist (hand-written ones too)
  are never changed. Too little documentation: tried again after `notes_retry_days`.
- Albums the player added since the last finished pass go first, then the backlog.
- Album list from the player's index (`library.db`, read-only: the SD card library and whatever else
  `library.conf` lists), plus the music card (`notes_music_card`) and `notes_extra_roots` (for example internal
  storage mounted somewhere) read by their tags when the player does not index them. Music folders are never
  written.

### Who writes the text

The extractive writer builds two short paragraphs of sourced sentences from those facts. Every draft is
fact-checked against the sources; an item with nothing that passes is skipped and tried again later. There is
no cloud key and no local-model option: every player is self-contained. Hand-written entries are never changed.

## When notes run (rate limits, power and Wi-Fi)

- Only while charging (a charger or computer is connected) and on Wi-Fi. Plugging in and unplugging come from
  the kernel's power_supply uevents and Wi-Fi from rtnetlink, so nothing polls on battery: the daemon starts
  `capstan-library-notes.service` when both hold, and stops it on unplug or Wi-Fi loss (the pass also stops
  itself at its next lookup). Never while music plays on the low-power output.
- `capstan-library-notes.timer` starts the same unit 15 min after boot and an hour after each pass, as a
  backstop. It counts awake time only, so it never wakes a suspended player; on battery the pass exits at once
  (exit 75) before loading anything.
- At most one pass per `notes_min_interval_min` (60), kept across reboots. A library that changed since the last
  pass may get one `notes_new_after_min` (5) after it, so a new album gets notes soon after it is copied while
  charging. A pass that left nothing to do, on an unchanged library, waits a day. A clock behind the last pass
  never waits.
- Caps per pass: `notes_max_items` lookups (60) and `notes_max_minutes` (20); the unit has a hard 30 min limit.
  The rest waits for the next pass. An offline pass does not use up the hour.
- Wi-Fi auto turn-off (capstan-radio-autooff, 10 minutes unused): fetching counts as use. From its first lookup
  to its end a pass holds Wi-Fi "in use" (`/run/capstan/radio-hold/wifi.capstan-library-notes`, naming the pass's
  pid, so a crash releases it too); a pass with nothing to fetch takes no hold. Between passes Wi-Fi is free to
  turn itself off, and then no notes are fetched until you turn Wi-Fi on again: nothing here turns Wi-Fi on, and
  the hold never outlives a pass (at most 20 to 30 minutes).
- The index part (rescans after a file change) still runs on battery; it is local and cheap.

## ReplayGain sidecars

`capstan-rg-scan` (started by `capstan-library-rg.timer`, or by hand) measures album folders with
`capstan-rg-measure` (ITU-R BS.1770-4 / ReplayGain 2.0, −18 LUFS reference) and writes a
`.capstan-replaygain` sidecar next to the album. A catalog may also be written at
`~/.local/share/capstan-player/replaygain.json`. **Audio files are never modified.** capstan-mpd
reads the sidecar only when ReplayGain is enabled and only when the file has no ReplayGain tags;
embedded tags still win. capstan-sys already sets `replaygain_limit "yes"` so applied gain cannot
push a stored peak above full scale. This does not touch the DAC volume tables or CEW.

- Only while charging or plugged in (`--check`; exit 75 on battery). A full battery still on USB
  counts as plugged in. Unplugging stops the pass, including in the middle of a track.
- It does **not** run on battery even if the player is idle (the notes pass is the same).
- `Nice=19`, idle CPU and I/O scheduling; `rg_max_minutes` (20) caps a pass, the unit has a 30 min hard stop.
- While music plays on the low-power (Cortex-M7) output, a pass defers (`defer_while_lowpower`).
- Peaks in the sidecar are **sample peaks**, not ITU-R BS.1770 true peaks (4× oversampled). Inter-sample
  peaks can still clip after ReplayGain; `replaygain_limit` uses the stored (sample) peak.
- After the indexer sees new albums (NAS / Auto-Import, a USB copy, a card reader), those albums are
  queued and scanned right away if the player is charging; otherwise they wait for the next charge.
  The queue is `~/.local/state/capstan-library-sync/rg-queue.json`. `rg = no` disables this too.
- Off with `rg = no` or `enabled = no` in `/etc/capstan/library-sync.conf` (or the per-user override).
- A stop (`systemctl --user stop`, the 30 min hard stop, shutdown) ends the pass like an unplug: the meter is
  killed, no half-written sidecar, finished albums stay in the catalog, exit 75 (not a failed unit).
- Writing a sidecar keeps the album folder's mtime, and "new album" checks read the audio files' mtime/ctime,
  never the folder's: a scanned album causes no library rescan and is not queued again after a restart.
- Memory: the unit stays under `MemoryHigh=96M` with room to spare. The decoded files' page cache, which
  the cgroup is charged for (a single hi-res album is several hundred MB), is dropped while and after each
  track is measured (`POSIX_FADV_DONTNEED`); album gating keeps 8 bytes per 400 ms block.

    systemctl --user start capstan-library-rg.service    # a pass now, if charging and not deferred
    journalctl --user -u capstan-library-rg

## Resource use


The daemon blocks in `select()` on inotify, rtnetlink and the mount table; with nothing pending it has no timer
and does not wake. One inotify watch per music directory (about 1 KB of kernel memory each). The start check
reads every directory once. HTTP responses are cached in `~/.cache/capstan-notes` (30 days); MusicBrainz is
asked at most once a second.

## Commands

    capstan-library-sync status [--json]
    capstan-library-sync rescan [--force]
    capstan-library-sync notes [--dry-run] [--max-items N] [--check] [--due]
    systemctl --user start capstan-library-notes.service    # a pass now, if charging on Wi-Fi and due
    journalctl --user -u capstan-library-sync -u capstan-library-notes -u capstan-library-rg

Config: `/etc/capstan/library-sync.conf`, then `~/.config/capstan-player/library-sync.conf`.
State: `~/.local/state/capstan-library-sync/state.json`.

New notes appear in the UI when the player reloads `index.json` on its mtime (capstan-player 0.6.0-2 or later).
