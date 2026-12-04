"""0.8.0: the spectrum page's 33 ms timer parks once the bars settle
(paused, or no frames arriving) and restarts on a frame or on resume; the
levels connection stays open on pause (closing it toggles MPD's "levels"
output for every MPD client). No MPD, no audio: a socketpair stands in."""
from __future__ import annotations

import socket
import unittest
from unittest import mock

from capstan_player_ui import spectrum as SP


class _Src(SP.SocketSource):
    """A real JSON-line reader over a socketpair; records close()."""

    def __init__(self) -> None:
        self.tx, rx = socket.socketpair()
        super().__init__(rx)
        self.close_calls = 0

    def send(self, bands) -> None:
        import json
        self.tx.send((json.dumps({"t": 0, "bands": bands, "peak": [0, 0]}) + "\n").encode())

    def close(self) -> None:
        self.close_calls += 1
        super().close()


class FeedSettledTests(unittest.TestCase):
    def setUp(self) -> None:
        self.t = [100.0]
        self.src = _Src()
        self.feed = SP.SpectrumFeed(lambda: self.src, clock=lambda: self.t[0])

    def tearDown(self) -> None:
        self.src.tx.close()
        self.src.sock.close()

    def _run(self, seconds: float) -> None:
        for _ in range(int(seconds * 30)):
            self.t[0] += 1 / 30
            self.feed.tick(True)

    def test_settles_after_pause_zero_frame(self):
        self.src.send([0.8] * SP.N_BANDS)
        self._run(0.2)
        self.assertFalse(self.feed.settled)          # bars up: still moving
        self.src.send([0.0] * SP.N_BANDS)            # the daemon's one zero frame on pause
        self._run(3.0)
        self.assertTrue(self.feed.settled)
        self.assertTrue(self.feed.connected)         # connection kept
        self.assertEqual(self.src.close_calls, 0)
        self.assertIsNotNone(self.feed.fileno())

    def test_settles_with_no_data_at_all(self):
        self._run(0.2)
        self.assertTrue(self.feed.settled)
        self.assertEqual(self.src.close_calls, 0)

    def test_a_frame_unsettles(self):
        self._run(0.2)
        self.assertTrue(self.feed.settled)
        self.src.send([0.5] * SP.N_BANDS)
        self.t[0] += 1 / 30
        self.assertTrue(self.feed.tick(True))
        self.assertFalse(self.feed.settled)


class AppTimerParkTests(unittest.TestCase):
    """PlayerWindow's timer logic with GLib mocked (no main loop, no display)."""

    def _win(self):
        from capstan_player_ui import app as A
        win = A.PlayerWindow.__new__(A.PlayerWindow)
        win._spec_id = 0
        win._spec_watch = 0
        win._area = mock.Mock()
        return A, win

    def test_timer_stops_after_settle_and_connection_stays_open(self):
        A, win = self._win()
        feed = mock.Mock(settled=True)
        feed.tick.return_value = False
        feed.fileno.return_value = 42
        with mock.patch.object(A.PlayerWindow, "_spectrum_visible", return_value=True), \
                mock.patch("capstan_player_ui.spectrum.FEED", feed), \
                mock.patch("gi.repository.GLib.timeout_add", return_value=5) as ta, \
                mock.patch("gi.repository.GLib.io_add_watch", return_value=77) as iw, \
                mock.patch("gi.repository.GLib.source_remove"):
            win._spectrum_sync()
            self.assertEqual(win._spec_id, 5)
            self.assertIs(win._spectrum_tick(), False)      # parked: the source removes itself
            self.assertEqual(win._spec_id, 0)
            self.assertEqual(win._spec_watch, 77)
            self.assertEqual(iw.call_args.args[0], 42)      # waits on the open socket
            self.assertEqual(ta.call_count, 1)
        for c in feed.set_visible.call_args_list:
            self.assertNotEqual(c.args, (False,))            # never disconnected while the page shows

    def test_frame_restarts_timer(self):
        A, win = self._win()
        win._spec_watch = 77
        removed = []
        with mock.patch("gi.repository.GLib.timeout_add", return_value=6) as ta, \
                mock.patch("gi.repository.GLib.source_remove", side_effect=removed.append):
            self.assertIs(win._spectrum_wake(42, 1), False)  # io-watch callback: one shot
        self.assertEqual(win._spec_id, 6)
        self.assertEqual(ta.call_args.args[0], 33)
        self.assertEqual(win._spec_watch, 0)
        self.assertEqual(removed, [77])

    def test_resume_sync_restarts_timer(self):
        A, win = self._win()
        win._spec_watch = 77
        with mock.patch.object(A.PlayerWindow, "_spectrum_visible", return_value=True), \
                mock.patch("gi.repository.GLib.timeout_add", return_value=8), \
                mock.patch("gi.repository.GLib.source_remove"):
            win._spectrum_sync()                              # what _update_tick does on a play-state change
        self.assertEqual(win._spec_id, 8)

    def test_still_moving_keeps_ticking(self):
        A, win = self._win()
        feed = mock.Mock(settled=False)
        feed.tick.return_value = False                       # throttled tick, not settled
        with mock.patch.object(A.PlayerWindow, "_spectrum_visible", return_value=True), \
                mock.patch("capstan_player_ui.spectrum.FEED", feed):
            win._spec_id = 5
            self.assertIs(win._spectrum_tick(), True)
        self.assertEqual(win._spec_id, 5)

    def test_not_connected_parks_until_retry(self):
        A, win = self._win()
        feed = mock.Mock(settled=True)
        feed.tick.return_value = False
        feed.fileno.return_value = None
        feed.retry_in.return_value = 2.0
        with mock.patch.object(A.PlayerWindow, "_spectrum_visible", return_value=True), \
                mock.patch("capstan_player_ui.spectrum.FEED", feed), \
                mock.patch("gi.repository.GLib.timeout_add", return_value=9) as ta, \
                mock.patch("gi.repository.GLib.source_remove"):
            win._spec_id = 5
            self.assertIs(win._spectrum_tick(), False)
        self.assertEqual(ta.call_args.args[0], 2000)
        self.assertEqual(win._spec_watch, 9)

    def test_pause_never_disconnects_in_source(self):
        from pathlib import Path
        from capstan_player_ui import app as A
        src = Path(A.__file__).read_text()
        body = src[src.index("    def _spectrum_tick"):src.index("    def _stop_tick")]
        park = body[body.index("if SP.FEED.settled"):]
        self.assertNotIn("set_visible(False)", park)


if __name__ == "__main__":
    unittest.main()
