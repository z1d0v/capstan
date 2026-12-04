"""Pull-to-refresh sequence: circle draws in, list held open with a spinner while
the scan runs, check + result text, then it springs shut."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_player_ui import ptr  # noqa: E402
from capstan_player_ui import render_library as RL  # noqa: E402
from capstan_player_ui.libctl import PULL_REFRESH_PX  # noqa: E402
from capstan_ui.scroll import SPRING_MS, rubber_band  # noqa: E402

from testsupport.scroll import ctl as _ctl, pull as _pull, settle as _settle  # noqa: E402
from testsupport.listcache import full  # noqa: E402


def _run(ctl, clk, secs, dt=1 / 60):
    out = []
    for _ in range(int(secs / dt)):
        clk.t += dt
        ctl.advance(clk.t)
        out.append(ctl.st.lib.overscroll.get(ctl.st.lib.tab, 0.0))
    return out


def _gold_px(st) -> int:
    from capstan_ui import style

    s, _h = full(st, 1.0)
    s.flush()
    data, stride = bytes(s.get_data()), s.get_stride()
    g = [int(c * 255) for c in style.rgb(style.GOLD)]
    n = 0
    for y in range(int(RL.CONTENT_TOP), int(RL.CONTENT_TOP + 52)):
        for x in range(0, 720):
            i = y * stride + x * 4
            if abs(data[i + 2] - g[0]) < 40 and abs(data[i + 1] - g[1]) < 40 and abs(data[i] - g[2]) < 40:
                n += 1
    return n


class PtrSequenceTests(unittest.TestCase):
    def test_full_sequence_hold_result_close(self):
        st, ctl, api, clk = _ctl("albums")
        n0 = len(st.lib.albums)
        self.assertEqual(_pull(ctl, clk, 2.6 * PULL_REFRESH_PX), "refresh")
        self.assertEqual(api.rescans, 1)
        _run(ctl, clk, 0.4)
        self.assertEqual(st.lib.ptr_phase, "hold")
        self.assertAlmostEqual(st.lib.overscroll["albums"], -ptr.HOLD_PX, delta=0.5)
        # scan still running: held for as long as it takes (animated, no end)
        _run(ctl, clk, 3.0)
        self.assertEqual(st.lib.ptr_phase, "hold")
        # 3 albums arrive, the scan ends
        st.lib.albums = st.lib.albums + [dict(st.lib.albums[0], title=f"New {i}") for i in range(3)]
        st.lib.scan = (9, 9, False)
        _run(ctl, clk, 0.1)
        self.assertEqual(st.lib.ptr_phase, "result")
        self.assertEqual(st.lib.ptr_text, "3 new albums")
        self.assertEqual(len(st.lib.albums), n0 + 3)
        # held 0.25 morph + 0.8 s, never closing early
        _run(ctl, clk, ptr.MORPH_S + ptr.RESULT_HOLD_S - 0.15)
        self.assertEqual(st.lib.ptr_phase, "result")
        self.assertAlmostEqual(st.lib.overscroll["albums"], -ptr.HOLD_PX, delta=0.01)
        ov = _run(ctl, clk, SPRING_MS / 1000 + 0.3)
        self.assertEqual(st.lib.ptr_phase, "")
        self.assertEqual(st.lib.overscroll.get("albums", 0.0), 0.0)
        self.assertTrue(all(a <= b + 0.01 for a, b in zip(ov, ov[1:])))   # closes monotonically

    def test_up_to_date_and_single_album_text(self):
        self.assertEqual(ptr.result_text(0), "Up to date")
        self.assertEqual(ptr.result_text(1), "1 new album")
        self.assertEqual(ptr.result_text(12), "12 new albums")
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        _run(ctl, clk, 0.3)
        st.lib.scan = (5, 5, False)
        _run(ctl, clk, 0.5)
        self.assertEqual(st.lib.ptr_text, "Up to date")

    def test_quick_scan_still_shows_spinner(self):
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        st.lib.scan = (0, 0, False)   # finished at once
        _run(ctl, clk, 0.3)
        self.assertEqual(st.lib.ptr_phase, "hold")
        _run(ctl, clk, 0.5)
        self.assertEqual(st.lib.ptr_phase, "result")

    def test_waits_for_library_reload(self):
        st, ctl, api, clk = _ctl("albums")
        busy = {"v": True}
        ctl.reload_busy = lambda: busy["v"]
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        st.lib.scan = (0, 0, False)
        _run(ctl, clk, 1.5)
        self.assertEqual(st.lib.ptr_phase, "hold")   # reload still in flight
        st.lib.albums = st.lib.albums + [dict(st.lib.albums[0], title="N")]
        busy["v"] = False
        _run(ctl, clk, 0.1)
        self.assertEqual(st.lib.ptr_text, "1 new album")

    def test_reload_wait_times_out(self):
        st, ctl, api, clk = _ctl("albums")
        ctl.reload_busy = lambda: True
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        st.lib.scan = (0, 0, False)
        _run(ctl, clk, ptr.RELOAD_WAIT_S + 1.0)
        self.assertIn(st.lib.ptr_phase, ("result", "close"))

    def test_no_second_scan_during_sequence(self):
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        _run(ctl, clk, 0.5)
        st.lib.scan = (0, 0, False)
        for _ in range(3):
            self.assertNotEqual(_pull(ctl, clk, 2.6 * PULL_REFRESH_PX), "refresh")
            _settle(ctl, clk, 200)
        self.assertEqual(api.rescans, 1)

    def test_error_reply_shows_failure_then_closes(self):
        st, ctl, api, clk = _ctl("albums")
        api.reply = "error: no mpd"
        self.assertEqual(_pull(ctl, clk, 2.6 * PULL_REFRESH_PX), "refresh")
        self.assertEqual(st.lib.ptr_phase, "result")
        self.assertFalse(st.lib.ptr_ok)
        self.assertEqual(st.lib.ptr_text, "Scan failed")
        self.assertFalse(st.lib.scan[2])
        _run(ctl, clk, ptr.MORPH_S + ptr.FAIL_HOLD_S + SPRING_MS / 1000 + 0.2)
        self.assertEqual(st.lib.ptr_phase, "")

    def test_below_threshold_springs_back(self):
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 0.6 * PULL_REFRESH_PX)
        self.assertEqual(st.lib.ptr_phase, "")
        _settle(ctl, clk)
        self.assertEqual(st.lib.overscroll.get("albums", 0.0), 0.0)
        self.assertFalse(ctl.ptr_active)

    def test_touch_during_hold_keeps_the_gap(self):
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        _run(ctl, clk, 0.5)
        ctl.press(360.0, 700.0)
        self.assertAlmostEqual(st.lib.overscroll["albums"], -ptr.HOLD_PX, delta=0.5)   # no jump
        ctl.move(360.0, 640.0)
        self.assertAlmostEqual(st.lib.overscroll["albums"], -ptr.HOLD_PX, delta=0.5)
        ctl.release(360.0, 640.0)
        self.assertEqual(api.rescans, 1)

    def test_frame_driven_keeps_tick_alive(self):
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 2.6 * PULL_REFRESH_PX)
        _settle(ctl, clk, 600)
        self.assertFalse(ctl._kin.animating)
        self.assertTrue(ctl.ptr_active)   # the app keeps its frame tick on
        st.nav.visible = True
        clk.t += 0.016
        self.assertTrue(ctl.advance(clk.t))   # redraw every frame (spinner turns)

    def test_ring_draws_in_with_the_pull(self):
        # muted (not accent) until armed; accent and full once past the threshold
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 0.5 * PULL_REFRESH_PX, release=False)
        self.assertFalse(st.lib.refresh_armed)
        self.assertEqual(_gold_px(st), 0)
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 1.3 * PULL_REFRESH_PX, release=False)
        self.assertTrue(st.lib.refresh_armed)
        self.assertGreater(_gold_px(st), 40)

    def test_draws_in_every_phase_with_large_text(self):
        st, ctl, api, clk = _ctl("albums")
        lib = st.lib
        for phase, ok, text in (("hold", True, ""), ("result", True, "Up to date"),
                                ("result", True, "3 new albums"), ("result", False, "Scan failed"),
                                ("close", True, "3 new albums")):
            lib.ptr_phase, lib.ptr_tab, lib.ptr_ok, lib.ptr_text = phase, "albums", ok, text
            lib.ptr_start, lib.ptr_t0, lib.ptr_now = 0.0, 0.0, 0.4
            lib.overscroll["albums"] = -ptr.HOLD_PX
            s, _h = full(st, 1.0)   # strict text: raises on ellipsis / overflow
            s.flush()
        self.assertGreater(_gold_px(st), 10)

    def test_text_fits_the_gap_width_and_height(self):
        from capstan_ui.text import text_ink
        from capstan_ui.typography import T
        from capstan_player_ui import layout as L

        for text in ("12 new albums", "Up to date", "Scan failed"):
            _x, _y, w, h = text_ink(text, T.small)
            self.assertLessEqual(w + 2 * RL.PULL_SPINNER_R + RL.PULL_TEXT_GAP, L.INNER_W - 40, text)
            self.assertLessEqual(h, ptr.HOLD_PX - 8, text)

    def test_hold_is_continuous_from_release(self):
        """Release at the threshold -> ramp to HOLD_PX never dips below the pulled gap."""
        st, ctl, api, clk = _ctl("albums")
        _pull(ctl, clk, 1.3 * PULL_REFRESH_PX)
        gaps = [-st.lib.overscroll["albums"]] + [-o for o in _run(ctl, clk, 0.4)]
        self.assertGreaterEqual(min(gaps), rubber_band(PULL_REFRESH_PX) - 0.5)
        self.assertLessEqual(max(gaps), ptr.HOLD_PX + 14)


if __name__ == "__main__":
    unittest.main()
