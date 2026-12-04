# Artist bios

One JSON file per artist, plus `index.json` mapping normalised tag and
folder names to slugs.

The `bio` field is original text in two paragraphs (a compilation credit
may use one). Each paragraph is about two or three short sentences,
joined in `bio` by a blank line and also stored as a `paragraphs` array.
The loader and the bio-page renderer use that same break, and the page
leaves a full-line gap between the blocks.

Write for a listener who already knows music: the sub-style within the
genre, where the artist sits in it, and instrumentation or collaborators
when those facts are confident. Use real, checkable sources (artist or
label pages, reputable interviews or reviews). Do not use Wikipedia.
Unknown names return `no bio yet`. The text must never contain an
ellipsis.

`origin`, `years`, and `genres` are filled only when they are highly
confident, and are shown on the facts row. `library` is an internal list of album titles used only by the overlap checker; it is never shown. This tree ships only invented fixture records
for tests and examples; add your own bios under
`~/.local/share/capstan-player/bios/` or `/usr/share/capstan-player/bios/`.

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
