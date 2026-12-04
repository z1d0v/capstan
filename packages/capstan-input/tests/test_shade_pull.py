#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""shade-pull.sock streaming (begin/move/end/cancel) and OpenShade fallback. Box only."""
from __future__ import annotations
import os
import socket
import tempfile
import unittest
from test_gestures import m, ev_swipe

class FakeSink:
    def __init__(self, ok=True):
        self.ok, self.msgs = ok, []
    def send(self, phase, x, y):
        self.msgs.append((phase, int(x), int(y)))
        return self.ok

def rec(sink):
    return m.GestureRecognizer(m.GestureConfig(), pull=sink)

F = dict(hold=False, screen_on=True, locked=False)

class PullTests(unittest.TestCase):
    def test_slow_top_drag_streams_and_never_fires(self):
        s = FakeSink()
        got = rec(s).feed(ev_swipe(360, 10, 360, 500, dt=2.0, steps=40), **F)   # slower than max_ms
        self.assertEqual(got, [])
        ph = [p for p, _, _ in s.msgs]
        self.assertEqual(ph[0], "begin"); self.assertEqual(ph[-1], "end")
        self.assertEqual(ph.count("move"), 40)
        self.assertEqual(s.msgs[-1][1:], (360, 500))

    def test_short_or_wrong_way_still_ends(self):
        s = FakeSink()
        rec(s).feed(ev_swipe(360, 20, 360, 5, dt=0.2), **F)
        self.assertEqual(s.msgs[0][0], "begin"); self.assertEqual(s.msgs[-1][0], "end")

    def test_fallback_when_socket_missing(self):
        s = FakeSink(ok=False)
        got = rec(s).feed(ev_swipe(360, 10, 360, 160, dt=0.3), **F)
        self.assertEqual(got, [m.GESTURE_OPEN_SHADE])
        self.assertEqual([p for p, _, _ in s.msgs], ["begin"])

    def test_bottom_edge_unchanged(self):
        s = FakeSink()
        got = rec(s).feed(ev_swipe(360, 1270, 360, 1100, dt=0.3), **F)
        self.assertEqual(got, [m.GESTURE_GO_HOME]); self.assertEqual(s.msgs, [])

    def test_second_finger_cancels(self):
        s = FakeSink()
        r = rec(s)
        r.feed(ev_swipe(360, 10, 360, 200, dt=0.3, lift=False), **F)
        t = 0.4
        r.feed([(m.EV_ABS, m.ABS_MT_SLOT, 1, t), (m.EV_ABS, m.ABS_MT_TRACKING_ID, 2, t),
                (m.EV_ABS, m.ABS_MT_POSITION_X, 100, t), (m.EV_ABS, m.ABS_MT_POSITION_Y, 600, t),
                (m.EV_SYN, m.SYN_REPORT, 0, t)], **F)
        self.assertEqual(s.msgs[-1][0], "cancel")
        n = len(s.msgs)
        r.feed([(m.EV_ABS, m.ABS_MT_SLOT, 0, t), (m.EV_ABS, m.ABS_MT_TRACKING_ID, -1, t),
                (m.EV_ABS, m.ABS_MT_SLOT, 1, t), (m.EV_ABS, m.ABS_MT_TRACKING_ID, -1, t),
                (m.EV_SYN, m.SYN_REPORT, 0, t)], **F)
        self.assertEqual(len(s.msgs), n)          # no end after cancel

    def test_hold_mid_pull_cancels(self):
        s = FakeSink()
        r = rec(s)
        r.feed(ev_swipe(360, 10, 360, 200, dt=0.3, lift=False), **F)
        r.feed([(m.EV_ABS, m.ABS_MT_POSITION_Y, 250, 0.5), (m.EV_SYN, m.SYN_REPORT, 0, 0.5)],
               hold=True, screen_on=True, locked=False)
        self.assertEqual(s.msgs[-1][0], "cancel")

    def test_reset_cancels(self):
        s = FakeSink(); r = rec(s)
        r.feed(ev_swipe(360, 10, 360, 200, dt=0.3, lift=False), **F)
        r.reset()
        self.assertEqual(s.msgs[-1][0], "cancel"); self.assertFalse(r.pulling)

    def test_locked_at_start_no_begin(self):
        s = FakeSink()
        rec(s).feed(ev_swipe(360, 10, 360, 200, dt=0.3), hold=False, screen_on=True, locked=True)
        self.assertEqual(s.msgs, [])

    def test_timeout_does_not_expire_pull(self):
        s = FakeSink(); r = rec(s)
        r.feed(ev_swipe(360, 10, 360, 50, dt=0.1, lift=False), **F, now_mono=0.0)
        self.assertIsNone(r.deadline_mono())
        r.check_timeout(5.0)
        self.assertEqual(r.state, "tracking")

class SinkSocketTests(unittest.TestCase):
    def test_real_datagram_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "shade-pull.sock")
            sink = m.PullSink(p)
            self.addCleanup(lambda: sink.sock.close() if getattr(sink, "sock", None) else None)
            self.assertFalse(sink.send("begin", 1, 2))
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as srv:
                srv.bind(p)
                self.assertTrue(sink.send("begin", 360, 12))
                self.assertEqual(srv.recv(64), b"v1 begin 360 12\n")

if __name__ == "__main__":
    unittest.main()
