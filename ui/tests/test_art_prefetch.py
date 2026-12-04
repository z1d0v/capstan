#!/usr/bin/env python3
"""Thread-safe cover art cache and background album cover prefetch."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cairo

from capstan_player_ui import render as R


def _write_png(path: Path, size: int = 32, r: float = 0.8) -> str:
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
    cr = cairo.Context(surf)
    cr.set_source_rgb(r, 0.4, 0.2)
    cr.paint()
    surf.write_to_png(str(path))
    return str(path)


class ArtPrefetchTests(unittest.TestCase):
    def setUp(self):
        with R._ART_LOCK:
            R._PREFETCH_GEN += 1
            R._ART_CACHE.clear()
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)

    def test_prefetch_warms_cache_and_deduplicates(self):
        p1 = _write_png(self.tmp / "a1.png", r=0.2)
        p2 = _write_png(self.tmp / "a2.png", r=0.9)
        t = R.prefetch_art([p1, p1, "", p2, str(self.tmp / "missing.png")], 64)
        self.assertIsNotNone(t)
        t.join(timeout=5.0)
        self.assertFalse(t.is_alive())
        with R._ART_LOCK:
            self.assertIn((p1, 64), R._ART_CACHE)
            self.assertIn((p2, 64), R._ART_CACHE)
            self.assertIsNotNone(R._ART_CACHE[(p1, 64)])
            self.assertEqual(R._ART_CACHE[(p1, 64)].get_width(), 64)
        # Second call sees everything already cached and spawns no thread.
        self.assertIsNone(R.prefetch_art([p1, p2], 64))

    def test_prefetch_honours_limit_and_off_knob(self):
        paths = [_write_png(self.tmp / f"c{i}.png") for i in range(5)]
        with mock.patch.dict(os.environ, {"CAPSTAN_ART_CACHE": "off"}):
            self.assertIsNone(R.prefetch_art(paths, 48))
        t = R.prefetch_art(paths, 48, limit=2)
        self.assertIsNotNone(t)
        t.join(timeout=5.0)
        with R._ART_LOCK:
            cached = [p for p in paths if (p, 48) in R._ART_CACHE]
        self.assertEqual(len(cached), 2)

    def test_retheme_invalidates_and_cancels(self):
        p = _write_png(self.tmp / "a.png")
        t = R.prefetch_art([p], 32)
        self.assertIsNotNone(t)
        t.join(timeout=5.0)
        gen_before = R._PREFETCH_GEN
        R._retheme()
        self.assertGreater(R._PREFETCH_GEN, gen_before)
        with R._ART_LOCK:
            self.assertEqual(len(R._ART_CACHE), 0)

    def test_default_limit_is_about_two_screens(self):
        self.assertEqual(R.PREFETCH_LIMIT, 20)
        paths = [_write_png(self.tmp / f"d{i}.png") for i in range(30)]
        with mock.patch.object(R, "_PREFETCH_YIELD_S", 0.0):
            t = R.prefetch_art(paths, 32)
            t.join(timeout=10.0)
        with R._ART_LOCK:
            self.assertEqual(sum((p, 32) in R._ART_CACHE for p in paths), 20)

    def test_active_callback_stops_the_thread(self):
        paths = [_write_png(self.tmp / f"e{i}.png") for i in range(6)]
        seen = []

        def active():
            seen.append(1)
            return len(seen) <= 2     # screen "turns off" after two decodes

        with mock.patch.object(R, "_PREFETCH_YIELD_S", 0.0):
            t = R.prefetch_art(paths, 32, active=active)
            t.join(timeout=10.0)
        with R._ART_LOCK:
            self.assertEqual(sum((p, 32) in R._ART_CACHE for p in paths), 2)

    def test_decode_finishing_after_retheme_is_not_cached(self):
        paths = [_write_png(self.tmp / f"f{i}.png") for i in range(3)]
        orig = R._decode_art
        calls = []

        def decode_then_retheme(path, size, disk=False):
            surf = orig(path, size, disk)
            if not calls:
                R._retheme()          # the theme changes while the first decode is in flight
            calls.append(path)
            return surf

        with mock.patch.object(R, "_decode_art", side_effect=decode_then_retheme), \
             mock.patch.object(R, "_PREFETCH_YIELD_S", 0.0):
            t = R.prefetch_art(paths, 32)
            t.join(timeout=10.0)
        self.assertEqual(len(calls), 1)    # the old generation stopped after the stale decode
        with R._ART_LOCK:
            self.assertEqual(len(R._ART_CACHE), 0)

    def test_libctl_calls_a_hook_instead_of_importing_the_painters(self):
        import inspect

        from capstan_player_ui import libctl

        src = inspect.getsource(libctl.LibraryControls.library_apply)
        self.assertIn("on_library_applied", src)
        self.assertNotIn("prefetch_art", src)


class WindowPrefetchTests(unittest.TestCase):
    """PlayerWindow._prefetch_covers: gating and the size the grid draws at (no GTK needed)."""

    def _call(self, *, visible=True, screen="library", tab="albums", p=1.0):
        from types import SimpleNamespace

        from capstan_player_ui import render_library as RL
        from capstan_player_ui.app import PlayerWindow

        st = SimpleNamespace(nav=SimpleNamespace(visible=visible, screen=screen), lib=SimpleNamespace(tab=tab))
        fake = SimpleNamespace(st=st, _pixel_scale=lambda: p)
        with mock.patch.object(R, "prefetch_art") as pf:
            PlayerWindow._prefetch_covers(fake, [{"art": "/x/a.png"}, {"art": ""}])
        return pf, RL, st

    def test_prefetches_at_the_drawn_size(self):
        pf, RL, st = self._call(p=1.5)
        pf.assert_called_once()
        paths, size = pf.call_args.args
        self.assertEqual(list(paths), ["/x/a.png", ""])
        self.assertEqual(size, max(1, int(round(RL.COVER * 1.5))))   # render_library._cover: round(size * pixel_scale)
        self.assertTrue(pf.call_args.kwargs["active"]())
        st.nav.visible = False
        self.assertFalse(pf.call_args.kwargs["active"]())

    def test_nothing_when_hidden_or_elsewhere(self):
        for kw in ({"visible": False}, {"screen": "player"}, {"screen": "search"}, {"tab": "artists"}, {"p": 0.0}):
            pf, _RL, _st = self._call(**kw)
            pf.assert_not_called()


if __name__ == "__main__":
    unittest.main()
