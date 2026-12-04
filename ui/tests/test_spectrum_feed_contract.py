"""capstan-levels contract: silence while paused is normal; capabilities gate the page."""
import json
import os
import socket
import tempfile
import unittest

from capstan_player_ui import pages, spectrum as SP


class Server:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "capstan-levels.sock")
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(self.path)
        self.srv.listen(8)
        self.srv.setblocking(False)
        self.conns = []

    def accept(self):
        try:
            c, _ = self.srv.accept()
            c.setblocking(False)
            self.conns.append(c)
        except BlockingIOError:
            pass

    def close(self):
        for c in self.conns:
            c.close()
        self.srv.close()


class Contract(unittest.TestCase):
    def setUp(self):
        self.srv = Server()
        self.t = [100.0]
        self.feed = SP.SpectrumFeed(lambda: SP.SocketSource.connect(self.srv.path), clock=lambda: self.t[0])

    def tearDown(self):
        self.feed.set_visible(False)
        self.srv.close()
        SP.set_available(None)

    def step(self, n=1):
        for _ in range(n):
            self.t[0] += 1 / 30
            self.feed.tick(True)
            self.srv.accept()

    def test_paused_daemon_sends_nothing_and_is_not_an_error(self):
        self.step(600)                                     # 20 s of total silence
        self.assertEqual(len(self.srv.conns), 1)           # no reconnect loop
        self.assertTrue(self.feed.connected)
        self.assertEqual(self.srv.conns[0].recv(64), b"hz 30\n")
        self.assertFalse(any(self.feed.model.bars))        # bars simply stay at zero

    def test_frames_after_silence_are_drawn(self):
        self.step(90)
        line = json.dumps({"t": 1.0, "bands": [0.5] * 12, "peak": [0.6, 0.6]}) + "\n"
        self.srv.conns[0].sendall(line.encode())
        self.step(3)
        self.assertEqual(self.feed.model.bars[0], 0.5)

    def test_pause_after_play_sends_zero_frame_then_bars_fall(self):
        self.step(3)
        c = self.srv.conns[0]
        c.sendall((json.dumps({"t": 1, "bands": [0.8] * 12, "peak": [0.8, 0.8]}) + "\n").encode())
        self.step(3)
        c.sendall((json.dumps({"t": 2, "bands": [0.0] * 12, "peak": [0, 0]}) + "\n").encode())
        self.step(3)
        self.assertFalse(any(self.feed.model.bars))
        self.step(300)
        self.assertEqual(len(self.srv.conns), 1)

    def test_split_and_garbage_lines_are_tolerated(self):
        self.step(3)
        c = self.srv.conns[0]
        c.sendall(b'{"t":1,"bands":[0.2,0.2,0.2')
        self.step(2)
        c.sendall(b',0.2,0.2,0.2,0.2,0.2,0.2,0.2,0.2,0.2],"peak":[0,0]}\nnot json\n')
        self.step(3)
        self.assertEqual(self.feed.model.bars[11], 0.2)
        self.assertTrue(self.feed.connected)

    def test_daemon_closing_reconnects_with_backoff(self):
        self.step(3)
        self.srv.conns[0].close()
        self.step(30 * 3)                                  # past the first 2 s retry
        self.assertGreaterEqual(len(self.srv.conns), 2)
        # daemon keeps dropping us at once: delays grow 2 -> 4 -> 8 -> 10, never a tight loop
        n0 = len(self.srv.conns)
        for _ in range(30 * 20):
            for c in self.srv.conns:
                c.close()
            self.step()
        self.assertLessEqual(len(self.srv.conns) - n0, 5)

    def test_unreachable_daemon_backs_off(self):
        self.srv.close()
        made = []
        feed = SP.SpectrumFeed(lambda: made.append(1) or SP.SocketSource.connect(self.srv.path),
                               clock=lambda: self.t[0])
        for _ in range(30 * 30):
            self.t[0] += 1 / 30
            feed.tick(True)
        self.assertLessEqual(len(made), 6)
        self.srv = Server()                                # tearDown closes it


class Capability(unittest.TestCase):
    def tearDown(self):
        SP.set_available(None)

    def test_fourth_page_appears_when_capabilities_true(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "capabilities.json")
        def put(text):
            with open(p, "w") as f:
                f.write(text)

        SP.set_available(None)
        self.assertFalse(SP.available(now=1000.0, path=p))              # file missing
        put('{"spectrum": true}')
        self.assertFalse(SP.available(now=1001.0, path=p))              # cached for 5 s
        self.assertTrue(SP.available(now=1006.0, path=p))
        SP.set_available(True)                                          # the page list follows it
        self.assertEqual(pages.active_pages()[-1], "spectrum")
        SP.set_available(False)
        self.assertNotIn("spectrum", pages.active_pages())
        SP.set_available(None)
        put('{"spectrum": false}')
        self.assertFalse(SP.available(now=1012.0, path=p))
        put("{not json")
        self.assertFalse(SP.available(now=1020.0, path=p))


if __name__ == "__main__":
    unittest.main()
