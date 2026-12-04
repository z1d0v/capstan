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

## Rule: no overlap between bio and album note

The bio covers the artist only: career, style, significance, collaborators.
The album note covers only that album: recording, personnel, context,
reception, standout tracks. No fact or sentence appears in both, and neither
is a paraphrase of the other. Whoever fills these files (capstan-fetch-notes, a model prompt, or by hand)
must run `capstan-check-notes` (tools/library) and fix any OVERLAP it
prints; the test suite fails if bundled data overlaps.

## Rule: independent of the user's library

Bio and album text are the same for every user. They state general facts
about the artist or album and never refer to the reader's own library or
collection: no "in this library", "you have", "your albums", counts of
what is owned, or which edition or tracks a user holds. Do not add a
"where to start in this library" line. A test (tests/test_notes_neutral.py)
fails if bundled text uses such phrasing. The `library` list is internal
(it only lets `capstan-check-notes` pair a bio with its albums) and is
never rendered.
