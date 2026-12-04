"""Spectrum page: wrap-around pages, capability gating, throttle, non-blocking reads."""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for d in ("capstan-player", "capstan-ui", "capstan-shell", "capstan-widgets"):
    sys.path.insert(0, str(ROOT / d))

from capstan_player_ui import layout as L  # noqa: E402
from capstan_player_ui import pages, spectrum as SP  # noqa: E402
from capstan_player_ui.pages import Nav  # noqa: E402


class PagesTests(unittest.TestCase):
    def tearDown(self):
        SP.set_available(None)

    def test_wrap_around(self):
        SP.set_available(True)
        n = Nav()
        self.assertEqual(pages.active_pages(), ("cover", "bio", "album", "spectrum"))
        self.assertEqual(n.prev_page(), "spectrum")  # left from first goes to last
        self.assertEqual(n.next_page(), "cover")     # right from last goes to first
        self.assertEqual([n.next_page() for _ in range(4)], ["bio", "album", "spectrum", "cover"])

    def test_hidden_without_capability(self):
        SP.set_available(False)
        self.assertEqual(pages.active_pages(), ("cover", "bio", "album"))
        n = Nav()
        self.assertEqual(n.prev_page(), "album")
        self.assertEqual(n.next_page(), "cover")
        self.assertEqual(len(L.dot_centers()), 3)
        n.go_page("spectrum")
        self.assertEqual(n.page, "cover")  # not a page right now
        from capstan_player_ui.model import UIState
        self.assertNotIn("page:spectrum", [r[0] for r in L.hit_regions(UIState())])

    def test_dots_follow(self):
        SP.set_available(True)
        self.assertEqual(len(L.dot_centers()), 4)

    def test_unavailable_state_option(self):
        SP.set_available(False)
        old = SP.HIDE_WHEN_UNAVAILABLE
        try:
            SP.HIDE_WHEN_UNAVAILABLE = False
            self.assertEqual(len(pages.active_pages()), 4)
        finally:
            SP.HIDE_WHEN_UNAVAILABLE = old

    def test_capability_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            self.assertFalse(SP.available(0.0, str(p)))  # missing
            SP.set_available(None)
            p.write_text(json.dumps({"spectrum": False}))
            self.assertFalse(SP.available(100.0, str(p)))
            p.write_text(json.dumps({"spectrum": True}))
            self.assertTrue(SP.available(200.0, str(p)))


class FeedTests(unittest.TestCase):
    def test_parse(self):
        ok = json.dumps({"t": 1.0, "bands": [0.5] * 12, "peak": [0.1, 0.2]})
        self.assertEqual(SP.parse_frame(ok), [0.5] * 12)
        self.assertIsNone(SP.parse_frame('{"bands": [1,2]}'))
        self.assertIsNone(SP.parse_frame("garbage"))
        self.assertEqual(SP.parse_frame(json.dumps({"bands": [2.0] * 11 + [-1]})), [1.0] * 11 + [0.0])

    def test_read_is_nonblocking(self):
        a, b = socket.socketpair()
        src = SP.SocketSource(a)
        t0 = time.monotonic()
        self.assertIsNone(src.poll())  # nothing sent: returns immediately
        self.assertLess(time.monotonic() - t0, 0.05)
        # hz request goes to the daemon side
        b.setblocking(False)
        self.assertEqual(b.recv(64), b"hz 30\n")   # no wave opt-in: the default theme draws bars
        # partial line buffered, completed later; newest frame wins
        line = json.dumps({"t": 1, "bands": [0.3] * 12}).encode()
        b.send(line[:10])
        self.assertIsNone(src.poll())
        b.send(line[10:] + b"\n" + json.dumps({"t": 2, "bands": [0.9] * 12}).encode() + b"\n")
        self.assertEqual(src.poll(), [0.9] * 12)
        b.close()
        src.poll()
        self.assertTrue(src.closed)  # EOF noticed, no exception, no block
        src.close()

    def test_mock_uses_wire_format(self):
        m = SP.MockSource()
        m.pump(1.0)
        frame = m.poll()
        self.assertEqual(len(frame), 12)
        m.playing = False
        m.pump(2.0)
        self.assertEqual(m.poll(), [0.0] * 12)  # one zero frame
        m.pump(3.0)
        self.assertIsNone(m.poll())             # then silence
        m.close()

    def test_throttle(self):
        clk = [0.0]
        feed = SP.SpectrumFeed(SP.MockSource, clock=lambda: clk[0])
        redraws = 0
        for k in range(300):  # 1 s at 300 Hz of ticks
            clk[0] = 10.0 + k / 300
            redraws += bool(feed.tick(True))
        self.assertLessEqual(redraws, 31)
        self.assertGreaterEqual(redraws, 25)
        feed.set_visible(False)

    def test_connect_only_while_visible(self):
        made = []
        feed = SP.SpectrumFeed(lambda: made.append(SP.MockSource()) or made[-1], clock=time.monotonic)
        feed.tick(False)
        self.assertFalse(feed.connected)
        feed.tick(True)
        self.assertTrue(feed.connected)
        feed.tick(False)
        self.assertFalse(feed.connected)
        self.assertTrue(made[0].closed)

    def test_unreachable_socket_returns_none(self):
        self.assertIsNone(SP.SocketSource.connect("/nonexistent/levels.sock"))

    def test_peak_hold_and_pause(self):
        m = SP.SpectrumModel()
        m.feed([1.0] * 12, 0.0)
        m.feed([0.2] * 12, 0.05)
        m.step(0.05, 0.1)
        self.assertEqual(m.peaks[0], 1.0)  # held
        prev = 1.0
        t = 0.1
        for _ in range(120):               # ~4 s: falls smoothly to the bar
            t += 1 / 30
            m.step(1 / 30, t)
            self.assertLessEqual(m.peaks[0], prev + 1e-9)
            prev = m.peaks[0]
        self.assertLess(m.peaks[0], 0.3)
        m.feed([0.0] * 12, t)
        for _ in range(60):
            t += 1 / 30
            m.step(1 / 30, t)
        self.assertEqual(max(m.bars), 0.0)
        self.assertFalse(m.step(1 / 30, t + 0.1))

    def test_stale_feed_falls_to_zero(self):
        m = SP.SpectrumModel()
        m.feed([0.8] * 12, 0.0)
        t = 0.0
        for _ in range(60):
            t += 1 / 30
            m.step(1 / 30, t)
        self.assertEqual(max(m.bars), 0.0)


if __name__ == "__main__":
    unittest.main()
