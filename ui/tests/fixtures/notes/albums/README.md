# Album notes

One JSON file per album, plus `index.json` mapping normalised artist
and album titles (and aliases) to slugs.

Each file holds a short original note in two to four paragraphs, joined
in `notes` by a blank line and also stored as a `paragraphs` array. The
loader and the album-page renderer use that same break, and the page
leaves a full-line gap between the blocks.

Write for a listener who already knows music but may not know this
album. Lead with why the record was made, from real facts: artist,
label or Bandcamp pages, reputable interviews or reviews. Do not use
Wikipedia. If that why cannot be verified, describe the moment the
record came from, and never invent motives. Only one or two players or
producers who define the sound are named, woven into the prose. Standout
tracks may close the note. Packaged notes should fit the visible album
square; a test fails if a bundled note paints outside that box.

`year`, `label`, and `recorded` are filled only when they are highly
confident, and are shown on the facts row. Sample rate, bit depth, and
codec never belong in the notes or the facts row. `aliases` lists title
variants; `artist_aliases` lists other album-artist tags for the same
record. Unknown titles return `no notes yet`. The text must never
contain an ellipsis.

This tree ships only invented fixture records for tests and examples;
add your own notes under `~/.local/share/capstan-player/albums/` or
`/usr/share/capstan-player/albums/`.
