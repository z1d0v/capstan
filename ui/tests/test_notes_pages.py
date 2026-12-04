"""0.8.0: with no bio (or album) info those player pages
are not in the swipe rotation (and get no dot); they just do not show up."""
from __future__ import annotations

import unittest

from capstan_player_ui import pages as P
from capstan_player_ui import spectrum as SP

BIO = {"heading": "Artist", "paragraphs": ["Born somewhere."]}
ALBUM = {"heading": "Album", "paragraphs": ["Recorded somewhere."]}


class _St:
    def __init__(self, bio, album):
        self.bio, self.album, self.nav = bio, album, P.Nav()


class NotesPagesTests(unittest.TestCase):
    def setUp(self) -> None:
        SP.set_available(True)

    def tearDown(self) -> None:
        SP.set_available(None)

    def _rotation(self, st) -> list:
        seen = [st.nav.page]
        for _ in range(len(P.PAGES)):
            seen.append(st.nav.next_page())
        return seen

    def test_both_present(self):
        st = _St(BIO, ALBUM)
        P.sync_notes(st)
        self.assertEqual(P.active_pages(st.nav), ("cover", "bio", "album", "spectrum"))
        self.assertEqual(self._rotation(st), ["cover", "bio", "album", "spectrum", "cover"])

    def test_bio_missing(self):
        st = _St(None, ALBUM)
        P.sync_notes(st)
        self.assertEqual(P.active_pages(st.nav), ("cover", "album", "spectrum"))
        self.assertEqual(st.nav.prev_page(), "spectrum")

    def test_album_missing(self):
        st = _St(BIO, {"heading": "Album", "paragraphs": ["  ", ""]})   # blank text is no info
        P.sync_notes(st)
        self.assertEqual(P.active_pages(st.nav), ("cover", "bio", "spectrum"))

    def test_both_missing(self):
        st = _St({}, None)
        P.sync_notes(st)
        self.assertEqual(P.active_pages(st.nav), ("cover", "spectrum"))
        self.assertEqual(self._rotation(st), ["cover", "spectrum", "cover", "spectrum", "cover"])
        self.assertEqual(st.nav.go_page("bio"), "cover")    # a hidden page cannot be opened

    def test_both_missing_without_spectrum(self):
        SP.set_available(False)
        st = _St(None, None)
        P.sync_notes(st)
        self.assertEqual(P.active_pages(st.nav), ("cover",))
        self.assertEqual(st.nav.next_page(), "cover")

    def test_hidden_current_page_lands_on_cover(self):
        st = _St(BIO, ALBUM)
        P.sync_notes(st)
        st.nav.go_page("bio")
        st.bio = None                                        # next track: no bio
        P.sync_notes(st)
        self.assertEqual(st.nav.page, "cover")
        st.nav.go_page("album")
        st.bio = BIO
        P.sync_notes(st)                                     # still on album: stays
        self.assertEqual(st.nav.page, "album")

    def test_dots_follow_the_rotation(self):
        from capstan_player_ui import layout as L
        st = _St(None, ALBUM)
        P.sync_notes(st)
        self.assertEqual(len(L.dot_centers(st.nav)), 3)
        self.assertEqual(len(L.dot_centers(P.Nav())), 4)

    def test_states_do_not_share_hidden_pages(self):
        a, b = _St(None, None), _St(BIO, ALBUM)
        P.sync_notes(a)
        P.sync_notes(b)
        self.assertEqual(P.active_pages(b.nav), P.PAGES)


class SharedCaseTests(unittest.TestCase):
    """capstan_ui.case: one sentence-case rule for every theme (0.8.0)."""

    def test_sentence_and_brand(self):
        from capstan_ui.case import brand, sentence
        self.assertEqual(sentence("sound adjustments"), "Sound adjustments")
        self.assertEqual(sentence("remaster DSD"), "Remaster DSD")
        self.assertEqual(sentence("equalizer"), "Equalizer")
        self.assertEqual(sentence("volume leveling"), "Volume leveling")
        self.assertEqual(sentence("audio status"), "Audio status")
        self.assertEqual(brand("dsee ultimate"), "DSEE Ultimate")

    def test_player_case_reexports(self):
        from capstan_player_ui import case as PC
        from capstan_ui import case as UC
        self.assertIs(PC.sentence, UC.sentence)
        self.assertTrue(PC.on())

    def test_midnight_gold_sentence_case(self):
        from pathlib import Path
        from testsupport.themes import theme_dir
        from capstan_player_ui.case import ui
        root = Path(__file__).resolve().parent / "fixtures" / "themes" / "midnight-gold"
        with theme_dir(root):
            from capstan_ui import theme
            self.assertEqual(theme.current().id, "midnight-gold")
            self.assertEqual(ui("sound adjustment"), "Sound adjustment")
            self.assertEqual(ui("library"), "Library")
            self.assertEqual(ui("remaster DSD"), "Remaster DSD")

if __name__ == "__main__":
    unittest.main()
