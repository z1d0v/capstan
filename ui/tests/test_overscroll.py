"""Overscroll (rubber band, spring-back, edge bounce) on every library list and
the settings lists, and pull-to-refresh on the library tabs."""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_ui import scroll as S  # noqa: E402
from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui import listcache  # noqa: E402
from capstan_player_ui import render_library as RL  # noqa: E402
from capstan_player_ui.libctl import PULL_REFRESH_PX  # noqa: E402

from testsupport.listcache import P_DEVICE, full, state, surface_ctx  # noqa: E402
from testsupport.scroll import settle as _settle, pull as _pull, ctl as _ctl, Clock  # noqa: E402


# ------------------------------------------------------------------ pure scroll

class RubberBandTests(unittest.TestCase):
    def test_resistance_and_cap(self):
        self.assertAlmostEqual(S.rubber_band(2.0) / 2.0, S.OVERSCROLL_RESIST, delta=0.01)
        prev = 0.0
        for d in range(10, 2000, 50):
            r = S.rubber_band(float(d))
            self.assertGreater(r, prev)
            self.assertLess(r, S.OVERSCROLL_CAP)
            prev = r
        self.assertGreater(S.rubber_band(2000.0), 0.95 * S.OVERSCROLL_CAP)

    def test_inverse(self):
        for d in (1.0, 30.0, 90.0, 250.0):
            self.assertAlmostEqual(S.rubber_band_inverse(S.rubber_band(d)), d, delta=1e-6 * d + 1e-6)

    def test_spring_is_ease_out_and_ends_on_time(self):
        a = S.EdgeAnim("spring", 0.0, -100.0)
        half, _ = a.offset(S.SPRING_MS / 2000.0)
        self.assertGreater(half, -25.0)   # ease-out: most of the way back at half time
        self.assertLess(half, 0.0)
        self.assertEqual(a.offset(S.SPRING_MS / 1000.0), (0.0, True))
        self.assertTrue(250.0 <= S.SPRING_MS <= 300.0)


def _scroller(hi=1000.0, over=True):
    clk = Clock()
    k = S.PointerScroll(get_range=lambda: (0.0, hi), clock=clk)
    k.overscroll = over
    return k, clk


class PointerOverscrollTests(unittest.TestCase):
    def test_drag_past_top_follows_with_resistance(self):
        k, clk = _scroller()
        k.press(500, 0.0)
        for i in range(1, 11):
            clk.t += 0.016
            k.move(500 + 20 * i)
        self.assertAlmostEqual(k.over, -S.rubber_band(200.0), places=6)
        self.assertAlmostEqual(k.raw_travel(), 200.0, places=6)

    def test_drag_past_bottom(self):
        k, clk = _scroller(hi=300.0)
        k.press(500, 300.0)
        clk.t += 0.016
        k.move(400)
        self.assertGreater(k.over, 0)
        self.assertAlmostEqual(k.over, S.rubber_band(100.0), places=6)

    def test_release_springs_back(self):
        k, clk = _scroller()
        k.press(500, 0.0)
        clk.t += 0.2
        k.move(700)
        clk.t += 0.2   # finger paused: no fling
        k.release(700)
        self.assertTrue(k.springing)
        self.assertFalse(k.flinging)
        self.assertTrue(k.animating)
        start = k.over
        clk.t += 0.1
        k.advance()
        self.assertTrue(start < k.over < 0)
        clk.t += S.SPRING_MS / 1000.0
        k.advance()
        self.assertEqual(k.pos, 0.0)
        self.assertFalse(k.animating)

    def test_fling_into_the_edge_bounces(self):
        k, clk = _scroller(hi=400.0)
        k.press(500, 380.0)
        for i in range(1, 6):
            clk.t += 0.010
            k.move(500 - 30 * i)   # fast upward flick near the bottom
        self.assertLessEqual(k.pos, 400.0 + S.OVERSCROLL_CAP)
        k.stop()
        k.press(500, 300.0)
        for i in range(1, 6):
            clk.t += 0.010
            k.move(500 - 15 * i)
        k.release(500 - 75)
        self.assertTrue(k.flinging)
        peak = 0.0
        for _ in range(200):
            clk.t += 0.016
            k.advance()
            peak = max(peak, k.over)
            if not k.animating:
                break
        self.assertGreater(peak, 1.0)
        self.assertLessEqual(peak, S.BOUNCE_MAX + 0.01)
        self.assertEqual(k.pos, 400.0)
        self.assertFalse(k.animating)

    def test_off_keeps_the_hard_clamp(self):
        k, clk = _scroller(over=False)
        k.press(500, 0.0)
        clk.t += 0.016
        self.assertEqual(k.move(700), 0.0)
        self.assertEqual(k.over, 0.0)

    def test_touch_catches_the_spring(self):
        k, clk = _scroller()
        k.press(500, 0.0)
        clk.t += 0.2
        k.move(800)
        clk.t += 0.2
        k.release(800)
        clk.t += 0.05
        k.advance()
        caught = k.over
        k.press(600, 0.0)     # caller passes the clamped scroll
        self.assertFalse(k.springing)
        self.assertAlmostEqual(k.pos, caught, places=6)
        clk.t += 0.016
        k.move(600)           # no finger travel yet: still where it was caught
        self.assertAlmostEqual(k.over, caught, places=6)


class RubberDragTests(unittest.TestCase):
    def test_drag_release_step(self):
        r = S.RubberDrag()
        r.press(0.0)
        sc, over = r.drag(-100.0, 0.0, 500.0)
        self.assertEqual(sc, 0.0)
        self.assertAlmostEqual(over, -S.rubber_band(100.0))
        self.assertTrue(r.release(over, now=10.0))
        o, done = r.step(10.0 + S.SPRING_MS / 2000.0)
        self.assertFalse(done)
        self.assertTrue(over < o < 0)
        self.assertEqual(r.step(10.0 + S.SPRING_MS / 1000.0 + 1e-6), (0.0, True))

    def test_inside_range_is_one_to_one(self):
        r = S.RubberDrag()
        r.press(100.0)
        self.assertEqual(r.drag(50.0, 0.0, 500.0), (150.0, 0.0))


# ------------------------------------------------------------------ widgets


class LibraryOverscrollTests(unittest.TestCase):
    def test_every_library_list_rubber_bands_and_springs_back(self):
        for kind in ("albums", "artists", "playlists", "album", "playlist", "search"):
            with self.subTest(kind=kind):
                st, ctl, api, clk = _ctl(kind)
                key = {"album": "album", "playlist": "playlist", "search": "search"}.get(kind, kind)
                y0 = 700.0
                dy = 70 if kind in ("albums", "artists", "playlists") else 160   # tabs: under the refresh threshold
                _pull(ctl, clk, dy, y0=y0, release=False)
                ov = st.lib.overscroll.get(key, 0.0)
                self.assertLess(ov, -10.0, kind)
                self.assertEqual(st.lib.scroll.get(key, 0.0), 0.0)
                clk.t += 0.2
                ctl.release(360.0, y0 + dy)
                self.assertTrue(ctl._kin.animating)
                _settle(ctl, clk)
                self.assertEqual(st.lib.overscroll.get(key, 0.0), 0.0)
                self.assertFalse(ctl._kin.animating)

    def test_content_translates_with_the_overscroll(self):
        st, ctl, api, clk = _ctl("albums")
        _s, before = full(st, 1.0)
        st.lib.overscroll["albums"] = -48.0
        _s, after = full(st, 1.0)
        b = dict(before)["album:0"]
        a = dict(after)["album:0"]
        self.assertAlmostEqual(a[1] - b[1], 48.0, delta=0.01)

    def test_bottom_overscroll(self):
        st, ctl, api, clk = _ctl("albums")
        hi = st.lib.content_h["albums"] - st.lib.view_h["albums"]
        st.lib.scroll["albums"] = hi
        _pull(ctl, clk, -150, y0=900.0, release=False)
        self.assertGreater(st.lib.overscroll.get("albums", 0.0), 10.0)
        self.assertAlmostEqual(st.lib.scroll["albums"], hi)

    def test_tiles_compose_matches_full_draw_with_overscroll(self):
        for kind in ("albums", "album"):
            with self.subTest(kind=kind):
                st = state(kind)
                p = P_DEVICE
                full(st, p)
                lc = listcache.ListCache()
                lc.build_all(st, p)
                key = listcache.spec_for(st).key
                st.lib.overscroll[key] = -57.0
                _s, want = full(st, p)
                _s2, cr = surface_ctx(p)
                self.assertTrue(lc.draw(cr, st))
                self.assertEqual(st.lib.hits, want)
                _s3, cr = surface_ctx(p)
                x, y, w, h = listcache.spec_for(st).rect()
                cr.rectangle(x, y, w, h)
                cr.clip()
                n = lc.composed
                t0 = time.perf_counter()
                self.assertTrue(lc.draw(cr, st))   # a scroll frame: translate only
                ms = (time.perf_counter() - t0) * 1000
                self.assertEqual(lc.composed, n + 1)
                self.assertEqual(st.lib.hits, want)
                self.assertLess(ms, 40.0)

    def test_overscroll_frames_stay_under_40ms(self):
        st = state("albums")
        p = P_DEVICE
        full(st, p)
        lc = listcache.ListCache()
        lc.build_all(st, p)
        _s, _w = full(st, p)
        _s2, cr = surface_ctx(p)
        lc.draw(cr, st)
        worst = 0.0
        x, y, w, h = listcache.spec_for(st).rect()
        for ov in [-i * 6.0 for i in range(20)] + [i * 6.0 for i in range(20)]:
            st.lib.overscroll["albums"] = ov
            _s3, cr = surface_ctx(p)
            cr.rectangle(x, y, w, h)
            cr.clip()
            t0 = time.perf_counter()
            self.assertTrue(lc.draw(cr, st))
            worst = max(worst, (time.perf_counter() - t0) * 1000)
        self.assertLess(worst, 40.0)


class PullToRefreshTests(unittest.TestCase):
    def test_pull_past_threshold_rescans_once(self):
        st, ctl, api, clk = _ctl("albums")
        r = _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        self.assertEqual(r, "refresh")
        self.assertEqual(api.rescans, 1)
        self.assertTrue(st.lib.scan[2])          # the bar shows at once
        self.assertTrue(ctl._kin.animating)       # the finger's spring-back runs
        _settle(ctl, clk, 400)
        # ...and the list stays held open while the scan runs (ptr.HOLD_PX)
        self.assertAlmostEqual(st.lib.overscroll.get("albums", 0.0), -48.0, delta=0.5)
        self.assertEqual(st.lib.ptr_phase, "hold")

    def test_rate_limit_while_a_scan_runs(self):
        st, ctl, api, clk = _ctl("artists")
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        _settle(ctl, clk)
        st.lib.ptr_phase = ""   # the first sequence is over
        st.lib.scan = (3, 10, True)
        r = _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        self.assertNotEqual(r, "refresh")
        self.assertEqual(api.rescans, 1)
        _settle(ctl, clk)
        st.lib.scan = (10, 10, False)
        st.lib.overscroll.clear()
        self.assertEqual(_pull(ctl, clk, 2.6 * PULL_REFRESH_PX), "refresh")
        self.assertEqual(api.rescans, 2)

    def test_short_pull_does_not_refresh(self):
        st, ctl, api, clk = _ctl("playlists")
        _pull(ctl, clk, 0.6 * PULL_REFRESH_PX)
        self.assertEqual(api.rescans, 0)

    def test_threshold_is_finger_travel(self):
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, PULL_REFRESH_PX * 1.3, release=False)
        self.assertTrue(st.lib.refresh_armed)
        ctl.release(360.0, RL.CONTENT_TOP + 120 + PULL_REFRESH_PX * 1.3)
        self.assertFalse(st.lib.refresh_armed)

    def test_only_library_tabs_refresh(self):
        for kind in ("album", "playlist", "search"):
            with self.subTest(kind=kind):
                st, ctl, api, clk = _ctl(kind)
                _pull(ctl, clk, 3 * PULL_REFRESH_PX, y0=600.0)
                self.assertEqual(api.rescans, 0)

    def test_spinner_in_the_gap_and_progress_bar(self):
        from capstan_ui import style

        st, ctl, api, clk = _ctl("albums")
        st.lib.overscroll["albums"] = -44.0
        st.lib.refresh_armed = True
        s, _h = full(st, 1.0)
        s.flush()
        data, stride = bytes(s.get_data()), s.get_stride()

        def gold_in(y0, y1):
            g = [int(c * 255) for c in style.rgb(style.GOLD)]
            n = 0
            for y in range(int(y0), int(y1)):
                for x in range(L.LEFT, L.RIGHT):
                    i = y * stride + x * 4
                    b, gg, r = data[i], data[i + 1], data[i + 2]
                    if abs(r - g[0]) < 40 and abs(gg - g[1]) < 40 and abs(b - g[2]) < 40:
                        n += 1
            return n

        self.assertGreater(gold_in(RL.CONTENT_TOP, RL.CONTENT_TOP + 44), 10)
        st.lib.overscroll.clear()
        st.lib.refresh_armed = False
        st.lib.scan = (5, 10, True)
        s, _h = full(st, 1.0)
        s.flush()
        data = bytes(s.get_data())
        bar_y = RL.CONTENT_TOP - 6 - RL.SCAN_BAR_H
        self.assertGreater(gold_in(bar_y, bar_y + RL.SCAN_BAR_H), 100)
        st.lib.scan = (10, 10, False)
        s, _h = full(st, 1.0)
        s.flush()
        data = bytes(s.get_data())
        self.assertEqual(gold_in(bar_y, bar_y + RL.SCAN_BAR_H), 0)


class ReloadInPlaceTests(unittest.TestCase):
    def test_new_albums_above_keep_the_view(self):
        st, ctl, api, clk = _ctl("albums")
        ch = RL.album_cell_h()
        st.lib.scroll["albums"] = 4 * ch + 10.0   # row 4 starts 10 px above the view top
        old = list(st.lib.albums)
        anchor = ctl._anchor("albums")
        new = [{"title": f"Aaa New {i}", "artist": "Zed", "art": "", "letter": "A", "year": "2026"} for i in range(6)]
        ctl.library_apply({"albums": {"albums": new + old}, "artists": {"artists": []}, "playlists": []})
        idx = next(i for i, a in enumerate(st.lib.albums) if (a.get("artist"), a.get("title")) == anchor[0])
        y_new = ctl._item_y("albums", idx) - st.lib.scroll["albums"]
        self.assertAlmostEqual(y_new, anchor[1], delta=0.01)

    def test_list_at_top_stays_at_top(self):
        st, ctl, api, clk = _ctl("albums")
        st.lib.scroll["albums"] = 0.0
        ctl.library_apply({"albums": {"albums": list(st.lib.albums)}, "artists": {"artists": []}, "playlists": []})
        self.assertEqual(st.lib.scroll["albums"], 0.0)

    def test_unavailable_service_keeps_the_lists(self):
        st, ctl, api, clk = _ctl("albums")
        n = len(st.lib.albums)
        ctl.library_apply({"albums": {"unavailable": True, "albums": []}})
        self.assertEqual(len(st.lib.albums), n)


# ------------------------------------------------------------------ settings

class SettingsOverscrollTests(unittest.TestCase):
    def test_rows_translate_by_the_overscroll(self):
        from capstan_settings.render import draw_settings
        from capstan_settings.state import SettingsState

        def frame(ov):
            st = SettingsState()
            st.page_overscroll = ov
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
            draw_settings(cairo.Context(s), st, battery="100%")
            s.flush()
            return bytes(s.get_data()), s.get_stride()

        a, stride = frame(0.0)
        b, _ = frame(-40.0)
        # header rows identical, list area shifted down by 40 px
        self.assertEqual(a[: 100 * stride], b[: 100 * stride])
        self.assertNotEqual(a, b)
        y = 420
        self.assertEqual(a[y * stride:(y + 1) * stride], b[(y + 40) * stride:(y + 41) * stride])


# ------------------------------------------------------------------ service

class _Iface:
    def __init__(self):
        self.progress, self.changed = [], 0

    def ScanProgress(self, d, t, r):
        self.progress.append((d, t, r))

    def LibraryChanged(self):
        self.changed += 1


class ServiceRescanTests(unittest.TestCase):
    def _rt(self):
        from capstan_player.service import PlayerRuntime

        rt = PlayerRuntime(roots=[tempfile.gettempdir()], scan_on_start=False)
        rt.mpris.capstan = _Iface()
        sent = []

        class C:
            def command(self, *parts):
                sent.append(parts)
                return []

        rt._with_client = lambda fn: fn(C())
        return rt, sent

    def test_start_rescan_is_background_and_rate_limited(self):
        rt, sent = self._rt()
        gate = threading.Event()
        runs = []

        def scan_once():
            runs.append(1)
            rt._progress(5, 10, 1)
            gate.wait(5)
            rt._progress(10, 10, 2)
            return {"cache_misses": 2, "removed": 0}

        rt._scan_once = scan_once
        self.assertEqual(rt.start_rescan(), "started")
        self.assertEqual(sent, [("update",)])     # MPD's own update command only
        time.sleep(0.05)
        self.assertEqual(rt.start_rescan(), "busy")
        self.assertIsNone(rt.rescan())            # MPD idle path: coalesced, never waits
        gate.set()
        rt._scan_thread.join(5)
        self.assertEqual(len(runs), 2)            # the coalesced pass ran once more
        self.assertFalse(rt.scan_state()["running"])
        self.assertEqual(rt.mpris.capstan.progress[-1][2], False)
        self.assertGreaterEqual(rt.mpris.capstan.changed, 1)
        self.assertEqual(rt.start_rescan(), "started")
        rt._scan_thread.join(5)

    def test_progress_is_throttled(self):
        rt, _sent = self._rt()
        rt._scan_init()
        for i in range(100):
            rt._progress(i, 1000, 0)
        self.assertLessEqual(len(rt.mpris.capstan.progress), 2)
        rt._progress(1000, 1000, 0)
        self.assertEqual(rt.mpris.capstan.progress[-1][:2], (1000, 1000))

    def test_dbus_methods(self):
        from capstan_player.mpris import CapstanInterface, PlayerState

        class Api:
            def start_rescan(self):
                return "busy"

            def scan_state(self):
                return {"running": True, "done": 1, "total": 2}

        iface = CapstanInterface(PlayerState(), api=Api())
        names = {m.name for m in iface._ServiceInterface__methods} if hasattr(
            iface, "_ServiceInterface__methods") else set()
        for n in ("Rescan", "GetScanState"):
            self.assertTrue(hasattr(iface, n))
            if names:
                self.assertIn(n, names)
        sigs = {s_.name for s_ in getattr(iface, "_ServiceInterface__signals", [])}
        for n in ("ScanProgress", "LibraryChanged"):
            if sigs:
                self.assertIn(n, sigs)


class IndexScanCallbacksTests(unittest.TestCase):
    def test_progress_and_publish(self):
        from testsupport.fixtures import MUSIC, ensure_fixtures as _ensure_fixtures
        from capstan_library.index import LibraryIndex
        import capstan_library.index as IX

        _ensure_fixtures()
        with tempfile.TemporaryDirectory() as td:
            prog, pubs = [], []
            old = IX.PROGRESS_EVERY
            IX.PROGRESS_EVERY = 1
            try:
                with LibraryIndex(db_path=f"{td}/l.db", stats_path=f"{td}/s.json", art_cache=f"{td}/art",
                                  roots=[str(MUSIC)]) as idx:
                    res = idx.scan(progress=lambda d, t, c: prog.append((d, t, c)),
                                   publish=pubs.append, publish_every_s=0.0)
            finally:
                IX.PROGRESS_EVERY = old
            self.assertEqual(prog[0][0], 0)
            self.assertEqual(prog[-1][0], prog[-1][1])
            self.assertGreaterEqual(prog[-1][1], res["tracks"])
            self.assertGreaterEqual(len(pubs), 1)      # partial stats while scanning
            self.assertTrue(Path(f"{td}/s.json").is_file())
            # music roots are only read
            self.assertFalse(any(Path(MUSIC).rglob("*.db")))


if __name__ == "__main__":
    unittest.main()
