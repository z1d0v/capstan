#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route 0.1.0-14: the fallback poll is 2 s with the screen on and 30 s with it off
(/run/capstan/screen from capstan-input; missing file = on), and inotify records for bluetooth.json or screen
force a refresh while other names (its own audio.json) do not. Fake files and a pipe; box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route_poll", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


def rec(name: bytes) -> bytes:
    ln = (len(name) + 1 + 15) // 16 * 16
    return struct.pack("iIII", 1, 0x80, 0, ln) + name + b"\0" * (ln - len(name))


class PollInterval(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.state = Path(self._t.name) / "screen"
        p = mock.patch.object(m, "SCREEN_STATE_FILE", str(self.state))
        p.start()
        self.addCleanup(p.stop)

    def test_missing_file_means_screen_on(self):
        self.assertEqual(m.poll_interval(), m.POLL_S)

    def test_screen_off_slows_the_poll(self):
        self.state.write_text("off\n")
        self.assertEqual(m.poll_interval(), m.POLL_SCREEN_OFF_S)
        self.state.write_text("on\n")
        self.assertEqual(m.poll_interval(), m.POLL_S)


class InotifyHit(unittest.TestCase):
    def pipe_with(self, *names):
        r, w = os.pipe()
        os.set_blocking(r, False)
        os.write(w, b"".join(rec(n) for n in names))
        os.close(w)
        self.addCleanup(os.close, r)
        return r

    def test_bluetooth_json_hits(self):
        self.assertTrue(m.bt_inotify_hit(self.pipe_with(b"audio.json", b"bluetooth.json")))

    def test_screen_hits(self):
        self.assertTrue(m.bt_inotify_hit(self.pipe_with(b"screen")))

    def test_own_status_file_does_not(self):
        self.assertFalse(m.bt_inotify_hit(self.pipe_with(b"audio.json", b"audio.json.tmp", b"radio.json")))


if __name__ == "__main__":
    unittest.main()
