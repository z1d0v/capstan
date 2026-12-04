#!/usr/bin/env python3
"""Queue rendering performance: memoized track_titles and O(visible) row slicing."""
from __future__ import annotations

import unittest
from unittest import mock

import cairo

from capstan_player_ui import layout as L
from capstan_player_ui import render as R
from capstan_player_ui.model import UIState


def _make_tracks(n: int) -> list[dict]:
    return [
        {
            "title": f"{i + 1:02d} - Track {i + 1} (Remastered)",
            "artist": f"Artist {i % 10}",
            "album": f"Album {i // 10}",
            "duration_s": 180 + (i % 60),
            "file": f"a{i // 10}/t{i}.flac",
            "playable": True,
        }
        for i in range(n)
    ]


class QueuePerfTests(unittest.TestCase):
    def setUp(self):
        R._QUEUE_TITLES_CACHE.clear()

    def test_track_titles_memoized_across_scroll_frames(self):
        st = UIState()
        st.queue = {"tracks": _make_tracks(200), "current": 10}
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
        cr = cairo.Context(surf)
        calls = 0
        orig = R.track_titles

        def counting(tracks):
            nonlocal calls
            calls += 1
            return orig(tracks)

        with mock.patch.object(R, "track_titles", side_effect=counting):
            for off in (0.0, -40.0, -120.0, -300.0, 200.0):
                st.queue_scroll = off
                R.draw_queue(cr, st)
        self.assertEqual(calls, 1)

        # Replacing the queue list recomputes once.
        st.queue = {"tracks": _make_tracks(200), "current": 10}
        with mock.patch.object(R, "track_titles", side_effect=counting):
            R.draw_queue(cr, st)
        self.assertEqual(calls, 2)

    def test_large_queue_only_iterates_visible_rows(self):
        st = UIState()
        st.queue = {"tracks": _make_tracks(2000), "current": 500}
        st.queue_scroll = -1500.0
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
        cr = cairo.Context(surf)
        row_tops = []
        orig_top = L.queue_row_top

        def spy_top(i, cur, scroll):
            row_tops.append(i)
            return orig_top(i, cur, scroll)

        with mock.patch.object(L, "queue_row_top", side_effect=spy_top):
            R.draw_queue(cr, st)
        # Viewport fits ~10-15 rows; slicing must stay strictly O(visible), not O(2000).
        self.assertLess(len(row_tops), 30)
        self.assertGreater(len(row_tops), 5)

    def test_sliced_output_matches_boundaries(self):
        """Drawing at top, middle, and bottom of scroll range produces non-empty output without error."""
        st = UIState()
        st.queue = {"tracks": _make_tracks(40), "current": 5}
        lo, hi = L.queue_scroll_range(5, 40)
        for off in (hi, 0.0, (lo + hi) / 2, lo):
            st.queue_scroll = off
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, L.W, L.H)
            cr = cairo.Context(surf)
            R.draw_queue(cr, st)
            self.assertTrue(any(surf.get_data()))


if __name__ == "__main__":
    unittest.main()
