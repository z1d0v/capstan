"""Country picker search and A–Z rail (capstan-settings).

capstan-osk is never started: CAPSTAN_OSK is cleared and show/hide are mocked.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ["CAPSTAN_OSK"] = ""

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(TESTS))

from capstan_settings import layout as L
from capstan_settings import model as M
from capstan_settings.country_search import (
    LETTERS,
    country_letter,
    first_index_for_letter,
    fold,
    matches,
)
from testsupport.settings import Jobs, state
from testsupport.template import theme_skin  # noqa: E402


def _radio(country: str = "00"):
    return {"wifi": {"state": "on", "enabled": True, "country": country, "scan": []},
            "bluetooth": {"state": "off"}}


class FoldTests(unittest.TestCase):
    def test_accent_and_case(self):
        self.assertEqual(fold("Réunion"), fold("reunion"))
        self.assertEqual(fold("PORTUGAL"), fold("portugal"))

    def test_name_and_iso_code(self):
        self.assertTrue(matches("PT", "Portugal", "port"))
        self.assertTrue(matches("PT", "Portugal", "PT"))
        self.assertTrue(matches("PT", "Portugal", "pt"))
        self.assertTrue(matches("RE", "Réunion", "reunion"))
        self.assertFalse(matches("PT", "Portugal", "spain"))

    def test_short_words_are_prefixes(self):
        self.assertTrue(matches("DE", "Germany", "de"))
        self.assertTrue(matches("DK", "Denmark", "de"))  # name starts with De
        self.assertFalse(matches("SE", "Sweden", "de"))
        self.assertTrue(matches("SE", "Sweden", "swe"))

    def test_letter_of_accented_name(self):
        self.assertEqual(country_letter("Réunion"), "R")
        self.assertEqual(country_letter("Portugal"), "P")
        self.assertEqual(first_index_for_letter(["Albania", "Portugal", "Spain"], "P"), 1)
        self.assertEqual(first_index_for_letter(["Albania", "Spain"], "P"), 1)  # next after P
        self.assertEqual(first_index_for_letter(["Albania", "France"], "Z"), 1)


class RowFilterTests(unittest.TestCase):
    def ids(self, rows):
        return [r.id for r in rows]

    def test_auto_and_world_are_pinned_without_a_query(self):
        rows = M.country_rows(_radio("00"), suggested_country="PT")
        self.assertEqual(self.ids(rows)[:3], ["country:auto", "country:00", "s-countries"])
        self.assertIn("country:PT", self.ids(rows))
        self.assertTrue(next(r for r in rows if r.id == "country:00").selected)
        self.assertFalse(next(r for r in rows if r.id == "country:auto").selected)

    def test_query_filters_and_does_not_pin(self):
        rows = M.country_rows(_radio("PT"), suggested_country="PT", query="port")
        ids = self.ids(rows)
        self.assertNotIn("s-countries", ids)
        self.assertNotIn("country:auto", ids)  # "port" must not hit auto · Portugal
        self.assertNotIn("country:00", ids)
        self.assertIn("country:PT", ids)
        self.assertTrue(next(r for r in rows if r.id == "country:PT").selected)
        self.assertTrue(all(r.kind in ("choice", "note") for r in rows))

    def test_auto_and_world_match_their_own_labels(self):
        auto = M.country_rows(_radio(), suggested_country="PT", query="aut")
        self.assertIn("country:auto", self.ids(auto))
        world = M.country_rows(_radio(), query="wor")
        self.assertIn("country:00", self.ids(world))

    def test_no_matches_note(self):
        rows = M.country_rows(_radio(), query="zzzzz")
        self.assertEqual(self.ids(rows), ["empty"])
        self.assertEqual(rows[0].kind, "note")
        self.assertEqual(rows[0].label, "no matches")


class LayoutHitTests(unittest.TestCase):
    def st(self, query="", focused=False, country="00"):
        s = state()
        s.radio = _radio(country)
        s.country_info = {"suggested_country": "DE", "timezone": "Europe/Berlin"}
        s.open_view("wireless/wifi/country")
        s.search_query = query
        s.search_focused = focused
        return s

    @theme_skin   # the theme's own settings skin
    def test_rail_is_88_px_wide_and_hidden_while_searching(self):
        st = self.st()
        rail = L.country_rail_rect(st)
        self.assertIsNotNone(rail)
        self.assertGreaterEqual(rail[2], L.RAIL_HIT)
        self.assertEqual(rail[2], 88)
        # Unfocused, full list column: letter slots are at least 44 design px.
        self.assertGreaterEqual(rail[3] / len(LETTERS), 44 - 0.5)
        st.search_query = "port"
        self.assertIsNone(L.country_rail_rect(st))

    def test_letter_slots_have_44_logical_effective_hits(self):
        st = self.st()
        slot = L.country_letter_slot(st, "P")
        self.assertIsNotNone(slot)
        self.assertGreaterEqual(slot[2], 88)
        self.assertGreaterEqual(slot[3], 88)
        mid_y = slot[1] + slot[3] / 2
        self.assertEqual(L.country_letter_at(st, mid_y), "P")

    def test_hits_include_search_and_rail(self):
        st = self.st()
        rows = st.rows()
        hits = dict(L.country_hits(st, rows))
        self.assertIn("search-field", hits)
        self.assertIn("rail", hits)
        self.assertNotIn("search-clear", hits)
        self.assertIn("choice:country:auto", hits)
        self.assertIn("choice:country:00", hits)
        # field + clear when typing
        st.search_query = "port"
        hits = dict(L.country_hits(st, st.rows()))
        self.assertIn("search-field", hits)
        self.assertIn("search-clear", hits)
        self.assertNotIn("rail", hits)

    def test_auto_and_world_stay_put_while_the_list_scrolls(self):
        st = self.st()
        rows = st.rows()
        boxes0, top0 = L.country_row_boxes(st, rows, scroll=0.0)
        boxes1, top1 = L.country_row_boxes(st, rows, scroll=400.0)
        self.assertEqual(top0, top1)
        pinned = ("country:auto", "country:00", "s-countries")
        y0 = {r.id: rect[1] for r, rect in boxes0 if r.id in pinned}
        y1 = {r.id: rect[1] for r, rect in boxes1 if r.id in pinned}
        self.assertEqual(y0, y1)
        pt0 = next(rect[1] for r, rect in boxes0 if r.id == "country:PT")
        pt1 = next(rect[1] for r, rect in boxes1 if r.id == "country:PT")
        self.assertAlmostEqual(pt1, pt0 - 400.0, places=3)


class StateTests(unittest.TestCase):
    def country_state(self):
        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=lambda *a, **k: None)
        st.radio = _radio("00")
        st.country_info = {"suggested_country": "PT"}
        st.open_view("wireless/wifi/country")
        return st

    def test_typing_filters_as_you_type(self):
        st = self.country_state()
        with mock.patch("capstan_ui.osk.show", return_value=True) as show, \
                mock.patch("capstan_ui.osk.hide", return_value=True) as hide:
            self.assertEqual(st.handle_hit("search-field"), "redraw")
            self.assertTrue(st.search_focused)
            show.assert_called()
            self.assertEqual(st.search_key("p"), "redraw")
            self.assertEqual(st.search_key("o"), "redraw")
            self.assertEqual(st.search_key("r"), "redraw")
            self.assertEqual(st.search_key("t"), "redraw")
            self.assertEqual(st.search_query, "port")
            ids = [r.id for r in st.rows()]
            self.assertIn("country:PT", ids)
            self.assertNotIn("country:auto", ids)
            self.assertNotIn("s-countries", ids)
            self.assertEqual(st.handle_hit("search-clear"), "redraw")
            self.assertEqual(st.search_query, "")
            self.assertTrue(st.search_focused)
            st.search_focus(False)
            hide.assert_called()

    def test_jump_to_p_scrolls_to_the_first_p_country(self):
        st = self.country_state()
        st.jump_to_letter("P")
        self.assertEqual(st.rail_letter, "P")
        rows = st.rows()
        first = next(r for r in rows
                     if r.id.startswith("country:") and r.id not in ("country:auto", "country:00")
                     and country_letter(r.label) == "P")
        boxes, _ = L.country_row_boxes(st, rows, scroll=st.page_scroll)
        rect = next(box for r, box in boxes if r.id == first.id)
        top = L.country_pinned_bottom(st, rows)
        # The first P country sits at the top of the scrolling band;
        # pinned auto/world stay put.
        self.assertAlmostEqual(rect[1], top, delta=1.5)
        self.assertGreater(st.page_scroll, 0)
        self.assertEqual(country_letter(first.label), "P")

    def test_leaving_the_page_clears_search_and_hides_the_keyboard(self):
        st = self.country_state()
        with mock.patch("capstan_ui.osk.show", return_value=True), \
                mock.patch("capstan_ui.osk.hide", return_value=True) as hide:
            st.search_focus(True)
            st.set_search_query("port")
            self.assertTrue(st.go_back())
            self.assertEqual(st.search_query, "")
            self.assertFalse(st.search_focused)
            hide.assert_called()


if __name__ == "__main__":
    unittest.main()
