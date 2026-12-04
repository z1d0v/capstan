"""PlayerRuntime play counting takes the live PlayerState (device regression)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "capstan-player"))

from capstan_player.mpris import PlayerState  # noqa: E402
from capstan_player.service import PlayerRuntime  # noqa: E402


class NotePlayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_LIBRARY_DB", "CAPSTAN_STATS", "CAPSTAN_ART_CACHE")}
        os.environ["CAPSTAN_LIBRARY_DB"] = os.path.join(self.td.name, "library.db")
        os.environ["CAPSTAN_STATS"] = os.path.join(self.td.name, "stats.json")
        os.environ["CAPSTAN_ART_CACHE"] = os.path.join(self.td.name, "art")

    def tearDown(self) -> None:
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def test_note_play_accepts_player_state(self) -> None:
        rt = PlayerRuntime(roots=[self.td.name], scan_on_start=False)
        self.assertIsInstance(rt.state, PlayerState)
        rt._note_play(rt.state)  # empty queue: must not raise
        rt.state.file = "Artist/Album/01.flac"
        rt.state.duration_us = 200_000_000
        rt.state.position_us = 10_000_000
        rt._note_play(rt.state)
        self.assertEqual(rt._last_play["path"], "Artist/Album/01.flac")
        self.assertAlmostEqual(rt._last_play["duration_s"], 200.0)


class _AckClient:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def command(self, *args: str):
        from capstan_player import mpdclient
        self.sent.append(args[0])
        raise mpdclient.MPDError("ACK [55@0] {%s} Not playing" % args[0])

    def command_map(self, *args: str):
        return {"state": "stop", "error": ""}


class TransportTests(unittest.TestCase):
    def test_next_previous_on_empty_queue_are_noops(self) -> None:
        rt = PlayerRuntime(scan_on_start=False)
        fake = _AckClient()
        rt._connect_cmd = lambda: fake  # type: ignore[method-assign]
        rt.transport("next")
        rt.transport("previous")
        self.assertEqual(fake.sent, ["next", "previous"])


if __name__ == "__main__":
    unittest.main()
