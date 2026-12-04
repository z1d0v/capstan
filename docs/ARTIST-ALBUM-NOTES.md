# Artist bios and album notes

The player shows two kinds of text: an artist **bio** on the artist page and an
album **note** on the album page. These rules apply to every file, whether it is
written by hand, rewritten, or drafted automatically when music is imported.

Files live in `~/.local/share/capstan-player/bios/` and `.../albums/` on the
player (then `/usr/share/capstan-player/`, then the source tree), one JSON file
per artist or album plus an `index.json` that maps normalised names to file
slugs. The loader is `capstan_library/notes.py` in `ui/capstan-player`.

## The test

- A **bio** is about the artist. It must read the same whichever of their albums
  is playing, and stay true when more of their albums are added later.
- A **note** is about one album: why and when it was made, how, by whom, how it
  sounds, and where it sits in the artist's career.

Neither text knows what is in the library.

## Bio

Covers, in roughly this order:

1. Who the artist is: style and sound, the voice or instrument that defines it,
   and how it differs from its neighbours.
2. Where they come from, when they were active, key members and collaborators.
3. The career arc: debut, breakthrough, changes of direction, splits and
   reunions, awards, and the notable works along the way.

Albums may be named as part of the career, including albums that happen to be in
the library. Name them as career facts ("Homework, their 1997 debut, ..."), and
when possible name more than one, so the bio does not lean on a single record.

A bio must not:

- refer to the library or to what is playing: no "in this library", "the album
  in this library", "this album", "this record", "the record here";
- give listening advice: no "start with", "start there", "go first to",
  "the doorway", "the place to begin", "a way in";
- be a note on one album in disguise (most of the text about a single record).

## Album note

Covers:

- release: year, label, and the edition if the file is for a remaster or
  anniversary set ("The 2022 edition is a remaster.");
- why it was made and how: studio or venue, dates, producer, engineer, key
  players;
- the sound and the standout tracks;
- where it sits in the career and why it matters. A compilation or a live set
  says so plainly.

Naming standout tracks is fine, including a short pointer such as "Start with
Sour Times". A note must not describe the library: no "this library holds",
"in this copy", "a single side from that EP", or which tracks happen to be on
the player. If only one track of a record is on the player, the note still
describes the whole record.

## Both

- **Facts only.** Every fact must come from a source you can point to: the
  label or artist's own pages, Bandcamp credits, MusicBrainz, AllMusic, major
  press, liner notes. Check names, dates, instruments and credits. When unsure,
  leave it out; never fill a gap with a guess.
- **Length.** One or two short paragraphs, about 40 to 70 words each.
- **Tone and style.** Plain, factual English in the third person. Describe the
  sound with concrete words (instruments, tempo, voice, room). No hype, no
  "legendary", no "must-hear", no second person, no promises.
- **No ellipsis** (`...` or `…`). The loader refuses a text that contains one
  and shows "no bio yet" or "no notes yet" instead.
- **Names.** Use the artist's own spelling in the prose. If the tags misspell
  it, keep the tag spelling in `name`/`aliases` and give the right one once in
  the text.

## JSON format

Bio (`bios/<slug>.json`):

| Field | Meaning |
|---|---|
| `name` | Display name |
| `aliases` | Other spellings and credits that should find this file |
| `paragraphs` | The text, one string per paragraph. This is what is shown |
| `bio` | The same paragraphs joined with a blank line (mirror for older readers) |
| `origin`, `years`, `genres` | The facts line under the name |
| `source` | Who wrote it: a short tag for hand-written files, or a list of `{name, url, mbid}` from the drafting tool |
| `library` | Metadata only: titles found by the import scan. Never used in, or copied into, the prose |

Album note (`albums/<slug>.json`): `title`, `artist`, `aliases`,
`artist_aliases`, `year`, `label`, `recorded`, `paragraphs`, `notes` (the
mirror of `paragraphs`), `source`.

When you change a text, change `paragraphs` and its mirror (`bio` or `notes`)
together and leave the other fields alone. Add new names to `index.json`.

## Compilations and cast recordings

"Various Artists" and "Original Cast" are credits, not artists. Their bio is a
short generic paragraph that says what the credit means, with empty `origin`,
`years` and `genres`, and never describes one album. All of the album-specific
text goes in the album note. `index.json` maps "various artists" to that generic
file, not to one performer on one record; a record led by a named player is
better tagged with that player's name.

## Automatic drafts on import

The same rules bind any tool that drafts these files when new music is imported
(today `capstan-fetch-notes` in `ui/tools/library`, which drafts from MusicBrainz). A draft
must pass the checks above before it is written; a draft that cannot be sourced
is not written, and the page shows "no bio yet" or "no notes yet" instead.
