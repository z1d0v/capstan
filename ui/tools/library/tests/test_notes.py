"""capstan-fetch-notes: multi-source notes, writers, checks, state, and the sync step."""
from __future__ import annotations

import sys
from pathlib import Path as _Path

_TESTS_DIR = _Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import io
import json
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from capstan_library_tools.config import Settings, load
from capstan_library_tools.http import Client
from capstan_library_tools.mb import MusicBrainz
from capstan_library_tools.notes import compose, format_report, main, run
from capstan_library_tools.notes_check import check, fact_check, fold, rule_check, sourced_sentences, verbatim_runs
from capstan_library_tools.notes_sources import (
    WD_API, CachedFetch, Dossier, Gatherer, Source, html_to_text, release_credits, title_variants,
)
from capstan_library_tools.notes_state import Cache
from capstan_library_tools.notes_sync import push_commands, pull_command, run_notes_step
from capstan_library_tools.notes_writers import Writer, detect_writer, extractive
from capstan_library_tools.util import contains_ellipsis

from support import FakeFetch, make_library

MB = "https://musicbrainz.org/ws/2"
UA = "CapstanLibraryTools/0.1.0 (https://github.com/z1d0v)"
ARTIST_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
RELEASE_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
RG_ID = "cccccccc-cccc-cccc-cccc-cccccccccccc"

ARTIST_ENTITY = {
    "id": ARTIST_ID,
    "name": "Fixture Trio",
    "sort-name": "Fixture Trio",
    "type": "Group",
    "area": {"name": "Austria"},
    "begin-area": {"name": "Vienna"},
    "life-span": {"begin": "2019"},
    "tags": [{"name": "chamber jazz", "count": 4}, {"name": "jazz", "count": 2}],
    "aliases": [{"name": "The Fixture Trio"}],
    "relations": [
        {"type": "member of band", "direction": "backward", "artist": {"name": "Ana Example"}},
        {"type": "member of band", "direction": "backward", "artist": {"name": "Rui Sample"}},
        {"type": "official homepage", "url": {"resource": "https://example.org/fixture-trio"}},
    ],
}

RELEASE_GROUPS = {
    "release-groups": [
        {"id": RG_ID, "title": "First Session", "first-release-date": "2021-02-01", "secondary-types": []},
        {"id": "dddd", "title": "Second Wind", "first-release-date": "2023-05-05", "secondary-types": []},
        {"id": "eeee", "title": "Live Somewhere", "first-release-date": "2024-01-01", "secondary-types": ["Live"]},
    ]
}

RELEASE_ENTITY = {
    "id": RELEASE_ID,
    "title": "First Session",
    "date": "2021-02-01",
    "artist-credit": [{"name": "Fixture Trio", "joinphrase": "", "artist": {"id": ARTIST_ID, "name": "Fixture Trio"}}],
    "label-info": [{"label": {"name": "Capstan Editions"}}],
    "release-group": {"id": RG_ID, "title": "First Session", "primary-type": "Album", "secondary-types": [],
                      "first-release-date": "2021-02-01"},
    "media": [{"track-count": 8}],
    "relations": [
        {"type": "producer", "artist": {"name": "Joana Producer"}},
        {"type": "recorded at", "place": {"name": "Estúdio Fixture"}},
    ],
}

RG_ENTITY = {"id": RG_ID, "first-release-date": "2021-02-01", "tags": [{"name": "chamber jazz", "count": 3}], "relations": []}

OFFICIAL_HTML = (
    "<html><head><meta name='description' content='Fixture Trio is a Vienna trio of piano, double bass and drums.'>"
    "</head><body><nav>Home Shop</nav><p>Fixture Trio formed in Vienna in 2019 around the pianist Ana Example and "
    "the bassist Rui Sample, playing quiet chamber jazz with brushed drums.</p><script>var x=1</script></body></html>"
)


def routes() -> FakeFetch:
    f = FakeFetch()
    f.add(f"{MB}/artist?", {"artists": [{"id": ARTIST_ID, "name": "Fixture Trio", "sort-name": "Fixture Trio"}]})
    f.add(f"{MB}/artist/{ARTIST_ID}", ARTIST_ENTITY)
    f.add(f"{MB}/release-group?", RELEASE_GROUPS)
    f.add(f"{MB}/release-group/{RG_ID}", RG_ENTITY)
    f.add(f"{MB}/release?", {"releases": [{"id": RELEASE_ID, "title": "First Session"}]})
    f.add(f"{MB}/release/{RELEASE_ID}", RELEASE_ENTITY)
    f.add("https://example.org/fixture-trio", OFFICIAL_HTML, headers={"content-type": "text/html"})
    return f


def gatherer(fetch: FakeFetch, **kw) -> tuple[MusicBrainz, Gatherer]:
    client = Client(user_agent=UA, min_interval=0, fetch=fetch)
    mb = MusicBrainz(client=client, mb_base=MB, min_interval=0)
    return mb, Gatherer(mb, client, **kw)


class CheckTests(unittest.TestCase):
    CORPUS = "Fixture Trio formed in Vienna in 2019. Pianist Ana Example. First Session (2021)."

    def test_fact_check_flags_unknown_names_and_numbers(self):
        missing = fact_check(["Fixture Trio formed in Graz in 2018 with Ana Example."], self.CORPUS)
        self.assertEqual(missing, ["Graz", "2018"])
        self.assertEqual(fact_check(["The trio formed in Vienna in 2019."], self.CORPUS), [])

    def test_accents_and_possessives(self):
        self.assertEqual(fact_check(["Estudio Fixture's room."], "Estúdio Fixture"), [])

    def test_rule_check(self):
        self.assertIn("ellipsis", rule_check(["A short text that trails off... " * 3], "album"))
        errs = rule_check(["Fixture Trio is a group. " * 5 + "Start with this album, the one in this library."], "bio")
        self.assertTrue(any("library reference" in e for e in errs))
        self.assertTrue(any("not allowed in a bio" in e for e in errs))
        self.assertTrue(any("second person" in e for e in rule_check(["If you like piano " * 6], "album")))
        # A capitalised song title with You is not second person.
        self.assertEqual(rule_check(["The single All I Want for Christmas Is You topped charts in many countries and stayed there for weeks, returning every winter after that."], "album"), [])

    def test_unfinished_sentence_and_demonyms(self):
        errs = rule_check(["Dummy is the debut album by Portishead, and it was widely praised. Key tracks include"], "album")
        self.assertIn("unfinished sentence", errs)
        self.assertEqual(fact_check(["An American trio."], "Country: United States"), [])
        self.assertEqual(fact_check(["A French trio."], "Country: United States"), ["French"])

    def test_verbatim_runs(self):
        src = "the trio recorded the whole album live in one afternoon at a small studio near the river"
        self.assertTrue(verbatim_runs(["They say the trio recorded the whole album live in one afternoon at a small studio."], [src]))
        self.assertFalse(verbatim_runs(["The trio cut the record live in an afternoon."], [src]))


class SourceTests(unittest.TestCase):
    def test_html_to_text_keeps_sentences_and_meta(self):
        text = html_to_text(OFFICIAL_HTML)
        self.assertIn("double bass", text)
        self.assertNotIn("var x", text)
        self.assertNotIn("Home Shop", text)

    def test_title_variants(self):
        self.assertEqual(title_variants("Merry Christmas (Deluxe Anniversary Edition)")[:2],
                         ["Merry Christmas (Deluxe Anniversary Edition)", "Merry Christmas"])
        self.assertIn("Money for Nothing", title_variants("Money for Nothing - 2022 Remaster"))

    def test_artist_dossier_is_multi_source(self):
        _, g = gatherer(routes())
        d, reason = g.artist("Fixture Trio")
        self.assertEqual(reason, "")
        self.assertIn("Members: Ana Example, Rui Sample", d.facts)
        self.assertIn("Studio album: Second Wind (2023)", d.facts)
        self.assertFalse(any("Live Somewhere" in f for f in d.facts))
        fams = [s.family for s in d.sources]
        self.assertEqual(fams[0], "musicbrainz")
        self.assertIn("official", fams)

    def test_wrong_artist_is_refused(self):
        f = routes()
        f.add(f"{MB}/artist?", {"artists": [{"id": ARTIST_ID, "name": "Somebody Else"}]})
        _, g = gatherer(f)
        d, reason = g.artist("Fixture Trio")
        self.assertIsNone(d)
        self.assertIn("no confident", reason)

    def test_robots_disallow_skips_page(self):
        f = routes()
        f.add("https://example.org/robots.txt", "User-agent: *\nDisallow: /\n")
        _, g = gatherer(f)
        d, _ = g.artist("Fixture Trio")
        self.assertNotIn("official", [s.family for s in d.sources])

    def test_album_dossier(self):
        _, g = gatherer(routes())
        d, reason = g.album("Fixture Trio", "First Session (2024 Remaster)", [], ["Intro"])
        self.assertEqual(reason, "")
        self.assertEqual(d.subject["year"], "2021")
        self.assertEqual(d.subject["position"], 1)
        self.assertIn("Producer: Joana Producer", d.facts)

    def test_edition_year_comes_from_the_tags(self):
        _, g = gatherer(routes())
        d, _ = g.album("Fixture Trio", "First Session (2024 Remaster)", [], [])
        self.assertEqual(d.subject["edition_year"], "")  # no tags, and MB's title differs: say nothing
        with TemporaryDirectory() as tmp:
            flac = Path(tmp) / "01.flac"
            vc = b"".join(len(c).to_bytes(4, "little") + c for c in (b"DATE=2024-03-01", b"PRODUCER=Joana Producer"))
            block = (0).to_bytes(4, "little") + (2).to_bytes(4, "little") + vc
            flac.write_bytes(b"fLaC" + bytes([0x84]) + len(block).to_bytes(3, "big") + block)
            d, _ = g.album("Fixture Trio", "First Session (2024 Remaster)", [flac], [])
        self.assertEqual(d.subject["edition_year"], "2024")
        self.assertIn("The 2024 release is a remaster of the 2021 original.", " ".join(extractive(d)))

    def test_cache(self):
        calls = []

        def inner(url, headers, timeout):
            calls.append(url)
            return 200, {}, b"{}"

        with TemporaryDirectory() as tmp:
            cf = CachedFetch(Cache(tmp, 30), inner)
            cf("https://x.test/a", {}, 1)
            cf("https://x.test/a", {}, 1)
            self.assertEqual(len(calls), 1)
            cf2 = CachedFetch(Cache(tmp, 30), inner)  # survives a new process
            cf2("https://x.test/a", {}, 1)
            self.assertEqual(len(calls), 1)
        mem = CachedFetch(Cache(None, 30, write=False), inner)
        mem("https://x.test/b", {}, 1)
        mem("https://x.test/b", {}, 1)
        self.assertEqual(len(calls), 2)


FIRST_ID = "ffffffff-ffff-ffff-ffff-ffffffffffff"
JP_ID = "99999999-9999-9999-9999-999999999999"


def first_edition_routes(first_relations=None, recording_relations=None) -> FakeFetch:
    """The tagged release is a 1987 reissue (with its own producer); the release group's first year has a
    one-off pressing on another label, then the main-label first edition and a later main-label pressing."""
    f = routes()
    reissue = dict(RELEASE_ENTITY, date="1987-06-01", relations=[{"type": "producer", "artist": {"name": "Reissue Person"}}],
                   **{"label-info": [{"label": {"name": "Reissue Records"}}]})
    f.add(f"{MB}/release/{RELEASE_ID}", reissue)
    f.add(f"{MB}/release?query=rgid%3A", {"releases": [
        {"id": JP_ID, "date": "2021-01-15", "status": "Official", "track-count": 9,
         "label-info": [{"label": {"name": "Other Label"}}]},
        {"id": "late", "date": "2021-03-01", "status": "Official", "track-count": 8,
         "label-info": [{"label": {"name": "Capstan Editions"}}]},
        {"id": FIRST_ID, "date": "2021-02-01", "status": "Official", "track-count": 8,
         "label-info": [{"label": {"name": "Capstan Editions"}}, {"label": {"name": "[no label]"}}]},
        {"id": "bootleg", "date": "2021", "status": "Bootleg", "track-count": 8, "label-info": []},
    ]})
    tracks = [{"recording": {"relations": recording_relations or []}}] + [{}] * 7
    f.add(f"{MB}/release/{FIRST_ID}", dict(RELEASE_ENTITY, media=[{"track-count": 8, "tracks": tracks}],
                                           relations=first_relations if first_relations is not None else
                                           RELEASE_ENTITY["relations"]))
    f.add(f"{MB}/release/{JP_ID}", dict(RELEASE_ENTITY, relations=[{"type": "producer", "artist": {"name": "Wrong Edition"}}]))
    return f


class FirstEditionTests(unittest.TestCase):
    def test_credits_come_from_the_main_label_first_edition_not_the_reissue(self):
        f = first_edition_routes()
        _, g = gatherer(f)
        d, reason = g.album("Fixture Trio", "First Session", [], [])
        self.assertEqual(reason, "")
        self.assertIn("Producer: Joana Producer", d.facts)
        text = " ".join(d.facts)
        self.assertNotIn("Reissue Person", text)
        self.assertNotIn("Wrong Edition", text)
        self.assertEqual(d.subject["label"], "Capstan Editions")
        self.assertTrue(any(u.endswith(f"release/{FIRST_ID}") or f"release/{FIRST_ID}?" in u for u, _ in f.calls))
        self.assertIn("date%3A%5B2021+TO+2021-12-31%5D", " ".join(u for u, _ in f.calls))

    def test_reissue_producer_on_shared_recordings_is_dropped_when_the_article_names_another(self):
        rec = [{"type": "producer", "artist": {"name": "Joana Producer"}},
               {"type": "producer", "artist": {"name": "Nick Reissue"}}]
        _, g = gatherer(first_edition_routes(first_relations=[], recording_relations=rec))
        g.wikipedia_source = lambda rels: Source("Wikipedia: First Session", "w", "wikipedia",
                                                 "First Session was produced by Joana Producer in Vienna.")
        d, _ = g.album("Fixture Trio", "First Session", [], [])
        self.assertEqual([w for t, w in d.subject["credits"] if t == "producer"], ["Joana Producer"])

    def test_release_credits_reads_recording_level_relations(self):
        ent = {"relations": [{"type": "producer", "artist": {"name": "A"}},
                             {"type": "liner notes", "artist": {"name": "Nat Hentoff"}}],
               "media": [{"tracks": [{"recording": {"relations": [
                   {"type": "engineer", "artist": {"name": "B"}},
                   {"type": "instrument", "artist": {"name": "C"}, "attributes": ["drums (drum set)", "guitar family"]},
                   {"type": "recorded at", "place": {"name": "Studio X"}}]}}]}]}
        credits, places, personnel, liner = release_credits(ent)
        self.assertEqual(credits, [("producer", "A"), ("rec:engineer", "B")])
        self.assertEqual(places, ["Studio X"])
        self.assertEqual(personnel, {"C": ["drums", "guitar"]})
        self.assertEqual(liner, ["Nat Hentoff"])


class WikidataTests(unittest.TestCase):
    def test_facts_resolve_labels_and_skip_deprecated(self):
        f = routes()
        artist = dict(ARTIST_ENTITY, relations=ARTIST_ENTITY["relations"] + [
            {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q42"}}])
        f.add(f"{MB}/artist/{ARTIST_ID}", artist)

        def item(q, rank="normal"):
            return {"rank": rank, "mainsnak": {"datavalue": {"type": "wikibase-entityid", "value": {"id": q}}}}

        f.add(WD_API + "action=wbgetentities&ids=Q42&props=claims", {"entities": {"Q42": {
            "descriptions": {"en": {"value": "Austrian jazz trio"}},
            "claims": {"P1303": [item("Q5"), item("Q6", "deprecated"), item("Q7", "preferred")],
                       "P571": [{"rank": "normal", "mainsnak": {"datavalue": {"type": "time", "value": {
                           "time": "+2019-05-01T00:00:00Z", "precision": 9}}}}]}}}})
        f.add(WD_API + "action=wbgetentities&ids=", {"entities": {
            "Q5": {"labels": {"en": {"value": "piano"}}}, "Q6": {"labels": {"en": {"value": "kazoo"}}},
            "Q7": {"labels": {"en": {"value": "double bass"}}}}})
        _, g = gatherer(f)
        d, _ = g.artist("Fixture Trio")
        wd = d.subject["wd"]
        self.assertEqual(wd["description"], "Austrian jazz trio")
        self.assertEqual(wd["Instrument"], ["double bass", "piano"])
        self.assertEqual(wd["Inception"], ["2019"])
        self.assertIn("wikidata", [x.family for x in d.sources])


class SourcedTextTests(unittest.TestCase):
    def test_fold_and_normalised_matching(self):
        self.assertEqual(fold("Amália Rodrigues – Straße"), "amalia rodrigues - strasse")
        corpus = "Amalia Rodrigues recorded for Valentim de Carvalho in 1945. Studio albums: Busto (1962)."
        keep, drop = sourced_sentences([
            "Amália Rodrigues recorded for Valentim de Carvalho.",   # diacritics folded
            "In 1945 she made her first records.",                   # date in the corpus
            "Her albums include Busto, from 1962.",                  # plural, common words
            "She toured Japan with Paulo Invented in 1971.",         # invented name and year
        ], corpus)
        self.assertEqual(len(keep), 3)
        self.assertEqual(drop, ["She toured Japan with Paulo Invented in 1971."])

    def test_extractive_drops_only_the_unsourced_sentence(self):
        d = Dossier("bio", {"name": "Fixture Trio", "type": "Group", "origin": "Vienna", "tags": ["jazz"],
                            "albums": [("2021", "First Session"), ("2023", "Second Wind"), ("2023", "Second Wind")],
                            "wd": {"description": "Austrian jazz trio", "Record label": ["Phantom Label"]}},
                    ["Name: Fixture Trio", "Studio album: First Session (2021)", "Studio album: Second Wind (2023)"],
                    [Source("MusicBrainz", "u", "musicbrainz", "Fixture Trio, Vienna, jazz"),
                     Source("Wikipedia: Fixture Trio", "w", "wikipedia",
                            "Fixture Trio is an Austrian jazz trio. First Session and Second Wind.")])
        text = " ".join(extractive(d))
        self.assertIn("Fixture Trio is an Austrian jazz trio.", text)
        self.assertEqual(text.count("Second Wind"), 1)
        self.assertNotIn("Phantom Label", text)  # only Wikidata's claim, never mentioned: the sentence is dropped
        self.assertEqual(fact_check(extractive(d), d.corpus()), [])

    def test_posthumous_albums_are_not_picked(self):
        from capstan_library_tools.notes_writers import pick_albums
        d = Dossier("bio", {"name": "V", "albums": [("1963", "Early"), ("1969", "Late"), ("2005", "Vault")],
                            "wd": {"Date of death": ["1976-02-06"]}})
        self.assertEqual([t for _, t in pick_albums(d)[0]], ["Early", "Late"])

    def test_album_template_names_producer_studio_players_and_liner_notes(self):
        d = Dossier("album", {"title": "Kind of Blue", "artist": "Miles Davis", "first": "1959-08-17", "position": 0,
                              "label": "Columbia", "places": ["CBS 30th Street Studio"], "liner": ["Bill Evans"], "tracks": 5,
                              "credits": [("producer", "Irving Townsend"), ("engineer", "Fred Plaut")],
                              "personnel": {"Miles Davis": ["trumpet"], "Paul Chambers": ["double bass", "bass"]}},
                    [], [Source("MusicBrainz", "u", "musicbrainz",
                                "Kind of Blue Miles Davis 1959 Columbia Irving Townsend CBS 30th Street Studio Fred Plaut "
                                "Bill Evans Paul Chambers trumpet double bass 5 tracks")])
        paras = extractive(d)
        text = " ".join(paras)
        self.assertTrue(text.startswith("Kind of Blue is a 1959 album by Miles Davis, released on Columbia."))
        self.assertIn("Irving Townsend produced it at CBS 30th Street Studio, with Fred Plaut as engineer.", text)
        self.assertIn("Paul Chambers (double bass)", text)
        self.assertNotIn("double bass and bass", text)
        self.assertIn("Bill Evans wrote the liner notes. The original release has 5 tracks.", text)
        self.assertEqual(fact_check(paras, d.corpus()), [])


class WriterTests(unittest.TestCase):
    def test_only_extractive(self):
        w, log = detect_writer(Settings())
        self.assertIsInstance(w, Writer)
        self.assertFalse(w.is_model)
        self.assertEqual(w.name, "extractive")
        self.assertTrue(any("extractive" in line for line in log))
        # leftover model settings, if a old config still has them, are ignored
        w2, _ = detect_writer(object())
        self.assertEqual(w2.name, "extractive")


class ComposeTests(unittest.TestCase):
    def setUp(self):
        _, g = gatherer(routes())
        self.bio, _ = g.artist("Fixture Trio")
        self.album, _ = g.album("Fixture Trio", "First Session", [], ["Intro"])

    def test_extractive_passes_checks(self):
        for d in (self.bio, self.album):
            paras = extractive(d)
            res = check(paras, d.kind, d.corpus() + "\n" + "\n".join(s.name for s in d.sources))
            self.assertTrue(res.ok, res.reasons())
            draft, failures = compose(d, Writer())
            self.assertEqual(draft.writer, "extractive")
            self.assertEqual(failures, [])
            self.assertEqual(draft.paragraphs, paras)
        self.assertIn("first studio album", extractive(self.album)[0])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.music = make_library(self.root / "Music")
        self.data = self.root / "data"
        self.fetch = routes()

    def _run(self, **kw):
        mb, g = gatherer(self.fetch)
        return run(self.music, self.data, mb, gatherer=g, **kw)

    def test_writes_files_index_and_loader_reads_them(self):
        report = self._run()
        self.assertTrue(any(x.startswith("bio wrote: Fixture Trio") for x in report.log), report.log)
        bio = json.loads((self.data / "bios" / "fixture-trio.json").read_text())
        self.assertEqual(bio["writer"], "extractive")
        self.assertEqual(bio["bio"], "\n\n".join(bio["paragraphs"]))
        self.assertIn("First Session", bio["library"])
        self.assertTrue(any("musicbrainz.org/artist/" in s.get("url", "") for s in bio["source"]))
        self.assertFalse(contains_ellipsis(json.dumps(bio)))
        album = json.loads((self.data / "albums" / "first-session.json").read_text())
        self.assertEqual((album["year"], album["label"]), ("2021", "Capstan Editions"))
        self.assertEqual(album["writer"], "extractive")
        index = json.loads((self.data / "albums" / "index.json").read_text())
        self.assertEqual(index["fixture trio - first session"], "first-session")
        self.assertFalse((self.music / "bios").exists())
        player = Path(__file__).resolve().parents[3] / "capstan-player"
        if player.is_dir():
            sys.path.insert(0, str(player))
            from capstan_library.notes import load_album, load_bio

            self.assertTrue(load_bio("The Fixture Trio", self.data / "bios")["found"])
            self.assertTrue(load_album("Fixture Trio", "First Session", self.data / "albums")["found"])

    def test_hand_written_entries_are_never_touched(self):
        bios = self.data / "bios"
        bios.mkdir(parents=True)
        hand = {"name": "Fixture Trio", "paragraphs": ["Hand written."], "source": "grok"}
        (bios / "fixture-trio-by-hand.json").write_text(json.dumps(hand))
        (bios / "index.json").write_text(json.dumps({"fixture trio": "fixture-trio-by-hand"}))
        for overwrite in (False, True):
            report = self._run(overwrite=overwrite)
            self.assertIn("bio exists: Fixture Trio (fixture-trio-by-hand)", report.log)
            self.assertEqual(json.loads((bios / "fixture-trio-by-hand.json").read_text()), hand)
            self.assertFalse((bios / "fixture-trio.json").exists())

    def test_dry_run_writes_nothing(self):
        report = self._run(dry_run=True)
        self.assertFalse(self.data.exists())
        self.assertTrue(any(x.startswith("bio would write") for x in report.log))
        out = format_report(report, show=True)
        self.assertIn("--- bio fixture-trio.json", out)
        self.assertIn("(dry run)", out)

    def test_skip_and_retry(self):
        self.fetch.add(f"{MB}/release?", {"releases": []})
        day = [date(2026, 11, 27)]
        report = self._run(retry_days=7, today=lambda: day[0])
        self.assertTrue(any("album skipped: Fixture Trio - First Session (no MusicBrainz release)" in x for x in report.log))
        state = json.loads((self.data / ".notes-state.json").read_text())
        rec = state["albums"]["fixture trio|first session"]
        self.assertEqual(rec["next_try"], "2026-12-04")
        report = self._run(retry_days=7, today=lambda: day[0])
        self.assertTrue(any(x.startswith("album waiting: Fixture Trio - First Session") for x in report.log))
        self.fetch.add(f"{MB}/release?", {"releases": [{"id": RELEASE_ID, "title": "First Session"}]})
        day[0] += timedelta(days=7)
        report = self._run(retry_days=7, today=lambda: day[0])
        self.assertTrue(any(x.startswith("album wrote: Fixture Trio - First Session") for x in report.log))

    def test_offline_skips_and_retries_next_sync(self):
        def offline(url, headers, timeout):
            raise urllib.error.URLError("network is unreachable")

        client = Client(user_agent=UA, min_interval=0, fetch=offline)
        mb = MusicBrainz(client=client, mb_base=MB, min_interval=0)
        report = run(self.music, self.data, mb, gatherer=Gatherer(mb, client))
        self.assertTrue(all("skipped" in x and "network" in x for x in report.log), report.log)
        state = json.loads((self.data / ".notes-state.json").read_text())
        self.assertTrue(all(r["next_try"] == date.today().isoformat() for r in state["bios"].values()))

    def test_cli_dry_run(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--music", str(self.music), "--data-dir", str(self.data), "--dry-run", "--no-cache",
                         "--interval", "0"], fetch=self.fetch)
        self.assertEqual(code, 0)
        self.assertIn("writer: extractive", buf.getvalue())
        self.assertFalse(self.data.exists())

    def test_album_list_replaces_the_scan(self):
        from capstan_library_tools.music import AlbumFolder, Track

        folder = self.music / "Fixture Trio" / "First Session"
        tags = {"artist": "Fixture Trio", "albumartist": "Fixture Trio", "album": "First Session"}
        albums = [AlbumFolder(path=folder, relative=Path("x"),
                              tracks=[Track(path=folder / "01-intro.mp3", tags=dict(tags, title="Intro"))])]
        mb, g = gatherer(self.fetch)
        report = run(None, self.data, mb, gatherer=g, albums=albums)
        self.assertTrue(any(x.startswith("album wrote: Fixture Trio - First Session") for x in report.log), report.log)
        self.assertFalse(any("Pawnshop" in x for x in report.log), report.log)  # not in the list, not looked at
        self.assertEqual(report.lookups, 2)
        with self.assertRaises(ValueError):
            run(None, self.data, mb, gatherer=g)

    def test_limit_and_keep_going_leave_the_rest_for_later(self):
        report = self._run(limit=1)
        self.assertEqual(report.lookups, 1)
        self.assertTrue(report.stopped.startswith("limit of 1"))
        self.assertGreater(report.pending, 0)
        self.assertTrue(any(x.startswith("bio wrote: Fixture Trio") for x in report.log), report.log)
        state = json.loads((self.data / ".notes-state.json").read_text())
        self.assertNotIn("albums", {k for k, v in state.items() if v})  # nothing marked skipped
        calls = [0]

        def keep_going():
            calls[0] += 1
            return calls[0] < 2

        report = self._run(keep_going=keep_going)
        self.assertEqual(report.stopped, "conditions changed")
        self.assertEqual(report.lookups, 1)
        report = self._run()
        self.assertEqual(report.stopped, "")
        self.assertTrue(any(x.startswith("album wrote: Fixture Trio - First Session") for x in report.log), report.log)

    def test_refuses_data_dir_under_source(self):
        mb, g = gatherer(self.fetch)
        with self.assertRaises(ValueError):
            run(self.music, self.music / "data", mb, gatherer=g)


class SyncStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.settings = Settings(host="player.example", user="capstan", target="~/Music/Library",
                                 music=str(self.root / "Music"), data_dir=str(self.data))
        self.cmds: list[list[str]] = []

    def runner(self, cmd):
        self.cmds.append(cmd)
        return 0, "", ""

    def test_commands(self):
        pull = pull_command(self.settings, "rsync", ["ssh", "-o", "BatchMode=yes"], self.data)
        self.assertIn("capstan@player.example:.local/share/capstan-player/", pull)
        self.assertIn("--include=bios/*.json", pull)
        records, index = push_commands(self.settings, "rsync", None, self.data, "20261127-1900")
        self.assertIn("--ignore-existing", records)
        self.assertIn("--exclude=index.json", records)
        self.assertIn("--backup", index)
        self.assertIn("--suffix=.bak-20261127-1900", index)
        self.assertNotIn("--delete", records + index)

    def test_dry_run_writes_nothing(self):
        class R:
            log = ["bio would write: X (x)"]
            planned = []
            writer_log = ["writer: extractive"]

        seen = {}

        def gen(settings, dry_run):
            seen["data_dir"], seen["dry"] = settings.data_dir, dry_run
            return R()

        out = run_notes_step(self.settings, dry_run=True, runner=self.runner, rsync_bin="rsync", ssh=None, gen=gen)
        self.assertTrue(seen["dry"])
        self.assertNotEqual(seen["data_dir"], str(self.data))
        self.assertFalse(self.data.exists())
        self.assertEqual(len(self.cmds), 1)  # pull only
        self.assertIn("dry run: nothing written", "\n".join(out))

    def test_apply_pushes_new_files(self):
        class R:
            log = ["bio wrote: X (x)"]
            planned = []
            writer_log = []

        out = run_notes_step(self.settings, dry_run=False, runner=self.runner, rsync_bin="rsync", ssh=None,
                             gen=lambda settings, dry_run: R())
        self.assertEqual(len(self.cmds), 3)  # pull, records, index
        self.assertIn("copied 1 new file(s)", "\n".join(out))

    def test_notes_off_by_default(self):
        from capstan_library_tools.notes_sync import notes_enabled

        self.assertFalse(notes_enabled(Settings(), None))
        self.assertTrue(notes_enabled(Settings(notes="on"), None))
        self.assertFalse(notes_enabled(Settings(notes="on"), False))

    def test_config_keys(self):
        with TemporaryDirectory() as tmp:
            conf = Path(tmp) / "host.conf"
            # leftover model keys from an older config are ignored
            conf.write_text("notes=on\nnotes_writer=ollama\nnotes_model=qwen2.5:7b\nnotes_language=en\n")
            s = load(conf)
            self.assertEqual(s.notes, "on")
            self.assertEqual(s.notes_language, "en")
            self.assertFalse(hasattr(s, "notes_writer") or hasattr(s, "notes_model") or hasattr(s, "notes_endpoint"))


if __name__ == "__main__":
    unittest.main()
