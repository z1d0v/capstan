"""Player UI stays full screen through a DPMS screen-off/on (no scale change).

Device diagnostics (16 Nov, 22:51): after DPMS off/on at scale 2 the
capstan-player-ui container was 360x610 at y=30 (tiled under the bar's
exclusive zone) with a 360x640 client buffer, so the nav bar was cut off.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_player_ui.fullscreen_keep import CHECK_DELAYS_MS, FullscreenKeeper  # noqa: E402


class FakeSway:
    """Output 720x1280 at scale 2 (360x640 logical), bar exclusive zone 30."""
    W, H, BAR = 360, 640, 30

    def __init__(self):
        self.fullscreen = True
        self.visible = True
        self.t = 0.0
        self.timers: list[tuple[float, object]] = []
        self.requests: list[str] = []
        self.logs: list[str] = []
        self.keeper = FullscreenKeeper(
            is_visible=lambda: self.visible, is_fullscreen=lambda: self.fullscreen,
            request=self._request, schedule=self._schedule, geometry=lambda: self.geometry(),
            log=self.logs.append, now=lambda: self.t)

    def _request(self, why):
        self.requests.append(why)
        self.set_fullscreen(True)   # sway honours the request

    def _schedule(self, ms, cb):
        self.timers.append((self.t + ms / 1000.0, cb))

    def advance(self, seconds):
        end = self.t + seconds
        while True:
            due = sorted((t, i) for i, (t, _cb) in enumerate(self.timers) if t <= end)
            if not due:
                break
            t, i = due[0]
            _t, cb = self.timers.pop(i)
            self.t = t
            cb()
        self.t = end

    def set_fullscreen(self, on):
        changed = on != self.fullscreen
        self.fullscreen = on
        if changed:
            self.keeper.on_window_state(on)

    def rect(self):
        return (0, 0, self.W, self.H) if self.fullscreen else (0, self.BAR, self.W, self.H - self.BAR)

    def geometry(self):
        x, y, w, h = self.rect()
        return f"rect={x},{y} {w}x{h} fullscreen={self.fullscreen}"

    def dpms_off_on(self, sway_drops_fullscreen=True, state_event=True):
        self.keeper.on_output_change("monitor-removed")
        self.advance(13.0)                       # 22:51:37 off -> 22:51:50 on
        self.keeper.on_output_change("monitor-added")
        if sway_drops_fullscreen:
            if state_event:
                self.set_fullscreen(False)
            else:
                self.fullscreen = False          # compositor dropped it silently
        self.advance(0.1)
        x, y, w, h = self.rect()
        self.keeper.on_alloc(w, h, self.W, self.H)


class FullscreenKeepTests(unittest.TestCase):
    def test_dpms_off_on_ends_full_screen_with_nav_bar_visible(self):
        s = FakeSway()
        s.dpms_off_on()
        s.advance(3.0)
        self.assertTrue(s.fullscreen)
        self.assertEqual(s.rect(), (0, 0, 360, 640))   # nav bar inside the visible 640 px
        self.assertGreaterEqual(len(s.requests), 1)
        self.assertTrue(any("geometry:" in m for m in s.logs))

    def test_silent_drop_caught_by_output_change_and_allocation(self):
        s = FakeSway()
        s.dpms_off_on(state_event=False)
        s.advance(3.0)
        self.assertTrue(s.fullscreen)
        self.assertEqual(s.rect(), (0, 0, 360, 640))

    def test_dpms_without_drop_requests_nothing(self):
        s = FakeSway()
        s.dpms_off_on(sway_drops_fullscreen=False)
        s.advance(3.0)
        self.assertEqual(s.requests, [])
        self.assertTrue(s.fullscreen)

    def test_no_loop_when_compositor_refuses(self):
        s = FakeSway()
        s._request = lambda why: s.requests.append(why)      # never honoured
        s.keeper.request = s._request
        s.dpms_off_on()
        s.advance(10.0)
        self.assertFalse(s.fullscreen)
        self.assertLessEqual(len(s.requests), 2 * len(CHECK_DELAYS_MS))   # bounded, no loop
        self.assertFalse(s.timers)

    def test_hidden_or_windowed_never_requests(self):
        s = FakeSway()
        s.visible = False
        s.dpms_off_on()
        s.advance(3.0)
        self.assertEqual(s.requests, [])
        w = FakeSway()
        w.keeper.windowed = True
        w.dpms_off_on()
        w.advance(3.0)
        self.assertEqual(w.requests, [])

    def test_app_wires_keeper(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "app.py").read_text()
        for needle in ("window-state-event", "monitor-added", "monitor-removed", "keeper.on_alloc", "SIGUSR2"):
            self.assertIn(needle, src)


if __name__ == "__main__":
    unittest.main()
