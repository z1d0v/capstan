# Proposal: generated bios and album notes for every Capstan user

Status: built (November 2026) in `capstan-fetch-notes`, run on the player by `capstan-library-sync`, and the
`capstan-sync` notes step, `ui/tools/library`; setup is in that README.
One change from the first proposal, and from the brief period when a cloud
or Ollama writer was optional: the only writer is extractive (sourced
sentences on the device). The writing rules stay those of
[ARTIST-ALBUM-NOTES.md](ARTIST-ALBUM-NOTES.md); this document is about how a
tool produces such files for any library, not only a hand-curated one.

## Goal

When new music reaches a player, the artist page and album page should get a
short, sourced bio and note without the owner writing them. A file that
cannot be sourced is not written; the page keeps "no bio yet" / "no notes
yet" and the tool tries again later.

## Where it runs: on the player (since 27 November 2026)

Redefined by the owner: "sync" is the player looking after its own music. No downloads, nothing on a
computer. `capstan-library-sync` (packages/capstan-library-sync), a user service on the player:

- watches the music folders and asks capstan-player to rescan after a change (the player stays the only
  writer of its index);
- when Wi-Fi is up and the player is charging (never on battery: no wakeups or wakelocks for notes), at most
  hourly (5 minutes after a library change), never during low-power playback, runs this generator for artists
  and albums with no entry, newest albums first, with a lookup and time cap per pass, and writes straight into
  `~/.local/share/capstan-player/{bios,albums}`. Since 28 November 2026 (0.6.0-2) a pass is its own user unit,
  `capstan-library-notes.service`, started by the daemon when charging and Wi-Fi come together and by
  `capstan-library-notes.timer` as a backstop; albums come from the player's index plus the music card and any
  `notes_extra_roots` (internal storage);
- the extractive writer only (sourced sentences from the fetched facts); the same fact check always runs;
  there is no cloud key and no Ollama/`notes_endpoint` option, so every player is self-contained;
- Wi-Fi auto turn-off (capstan-radio-autooff): a pass holds Wi-Fi "in use" from its first lookup to its end
  (a hold file naming its pid), and only then; it never turns Wi-Fi on.

The host step below (`capstan-sync` with `notes=on`) still works for owners who sync from a computer;
both use the same extractive writer and the same index.json, so neither regenerates what the other wrote.

Original host-side flow: scan the library, list (artist, album) pairs with no entry in `index.json`, then for
each one: resolve, fetch sources, draft, check, write, merge `index.json`, push with rsync to
`~/.local/share/capstan-player/{bios,albums}`.

## Sources: many, ranked by what they are good for

Wikipedia alone gives flat, encyclopaedic prose and misses most small or
recent records. The fetcher gathers several kinds of source and keeps every
URL it used.

| Tier | Sources | Used for |
|---|---|---|
| Identity and basic facts | MusicBrainz (MBIDs, dates, labels, release groups, URL relations), Wikidata, Wikipedia | Resolving the right artist/album, dates, lineup, discography, label, studio |
| Credits | Discogs (API, needs a free token), liner notes on the release page, file tags (`PRODUCER`, `ENGINEER`, `LABEL`) | Producer, engineer, players, edition and remaster details |
| Descriptive, first party | Label release pages and press releases, Bandcamp album pages, the artist's official site | Why and how the record was made, edition contents |
| Descriptive, critical | AllMusic, Pitchfork, The Guardian, NPR, Rolling Stone, other reputable reviews and interviews | How it sounds, standout tracks, where it sits in the career |

Rules:

- Basic facts (dates, lineup, discography) may come from MusicBrainz or
  Wikipedia. Descriptions of sound and context should come from the richer
  descriptive tiers when they exist.
- MusicBrainz URL relations (official homepage, Bandcamp, Discogs, label,
  Wikidata, review links) are the starting point, so the tool does not guess
  URLs. A small allow-list of review sites is searched by artist and title
  only when MusicBrainz has no review links.
- Respect each site's terms and robots rules, send the configured
  User-Agent, rate-limit (MusicBrainz 1 request/s), and skip any site that
  blocks automated reads instead of working around it.
- Every fact in the prose must appear in at least one fetched source. The
  source list is stored in the file (see below).

## Who writes the text

One writer, the same on every player: **extractive**. No model. It builds
the text from templates and short sentences taken from the sources ("X is
the Nth studio album by Y, released on LABEL in YEAR. Produced by P at
STUDIO."), plus the MusicBrainz annotation when there is one. Every word
is traceable. There is no cloud API and no local-model (Ollama) option:
Capstan is for other users too, and almost none of them share a desktop
model or a paid key.

After drafting:

- **Fact check:** names, years, labels, titles and numbers in the draft are
  matched against the source text; any unmatched proper noun or number
  drops that sentence, and an item with nothing that passes is skipped.
- **Rule check:** the existing linter (no ellipsis, no library references,
  no listening advice in bios, 40 to 70 words per paragraph, third person,
  banned hype words).

## Config

Keys in `host.conf` (each also an environment variable and a flag):

```
notes=on
notes_sources=musicbrainz,wikidata,wikipedia,discogs,bandcamp,label,official,reviews
discogs_token_file=~/.config/capstan-player/discogs.token
notes_review_sites=allmusic.com,pitchfork.com,theguardian.com,npr.org
notes_language=en
notes_retry_days=7
```

All sources are on by default. Review pages are read only when MusicBrainz
links them (no site search). Older configs that still name `notes_writer`,
`notes_endpoint`, `notes_model` or a cloud key are ignored: those writers
are no longer shipped. As built, the remaining key names are those in the
tools README (`notes_target`, `notes_cache_days`, `notes_sources`, and so
on).

## Offline, skip and retry

- No network, or a source times out: the album is skipped for this sync, the
  page keeps "no notes yet".
- Not enough sources (for example no MusicBrainz match, or only a track
  list): the pair is recorded in `data_dir/.notes-state.json` with the reason
  and a next-try date (`notes_retry_days`), so a new or obscure release gets
  picked up once it is documented.
- A file written by hand (`source` is a short tag such as `"grok"` or
  `"manual"`) is never overwritten; `index.json` merges never replace an
  existing mapping to a different slug (as `merge_index` already does).
- `--force` regenerates one artist or album on request.

## Caching

- Raw HTTP responses are cached under `~/.cache/capstan-notes/` keyed by URL,
  with a TTL (30 days for reviews and wiki pages, longer for MusicBrainz
  entities by MBID). Re-running a sync does not refetch.
- The draft input (sources plus rules version) is hashed; an unchanged
  hash means the item can be skipped on a later pass.
- The state file stores MBIDs per pair so later syncs skip the search.

## Output format

Unchanged for the player. `source` becomes the list form already allowed by
the rules: `[{"name", "url", "mbid"?}]`, one entry per page actually used.
Two optional fields are added for the tool only: `"writer": "extractive"`
and `"generated": "<ISO date>"`. The loader ignores both.

## Licensing and attribution

- The text is written fresh from facts; it must not paste sentences from any
  source. Short factual phrases are fine, long verbatim runs are a check
  failure (n-gram overlap test against each source).
- Facts are not copyrightable, but if a Wikipedia sentence is ever used near
  verbatim (for example by the extractive fallback), the text falls under
  CC BY-SA 4.0: the file must keep the Wikipedia URL in `source` and the
  player shows "Text from Wikipedia, CC BY-SA" for that entry. The extractive
  fallback should prefer MusicBrainz annotations (CC BY-NC-SA, metadata CC0)
  and its own templates over copied sentences.
- Reviews, AllMusic and label copy are used for facts only, never quoted
  beyond a short phrase, and always listed in `source`.
- The generated files stay in the user's own data directory; Capstan does not
  ship generated text for other people's libraries.

## Recommendation

Build it on the host as an extension of `capstan-fetch-notes`, run by
`capstan-sync` after the copy:

1. Multi-source fetcher seeded by MusicBrainz URL relations, plus Discogs
   credits and a review allow-list, with the HTTP cache.
2. The extractive writer only, so it works for everyone with no account,
   no model and no cloud key.
3. The fact check and rule linter, so no text reaches the player unless
   every fact traces to a stored source.
4. Skip and retry with the state file, so offline syncs and obscure releases
   resolve on their own over time.

The two entries written by hand on 27 November 2026 (Mariah Carey, Merry
Christmas; Vince Guaraldi Trio, A Charlie Brown Christmas) are the target
quality: facts from MusicBrainz and Wikipedia, sound and context from label
press releases, Bandcamp, Pitchfork and The Guardian, every source listed in
`source`.
