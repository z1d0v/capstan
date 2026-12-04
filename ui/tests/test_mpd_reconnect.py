"""MPD client reconnects once on a dropped connection; MPRIS logs errors."""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "capstan-player"))
sys.path.insert(0, str(HERE))

from testsupport.mpd import FakeMPD  # noqa: E402
from capstan_player import mpdclient  # noqa: E402
from capstan_player.mpris import PlayerInterface, PlayerState  # noqa: E402
from capstan_player.service import PlayerRuntime  # noqa: E402


class _MPDCase(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.sock = str(Path(self.td.name) / "mpd.socket")
        self.mpd = FakeMPD(self.sock).start()

    def tearDown(self) -> None:
        self.mpd.stop()
        self.td.cleanup()

    def _client(self, timeout: float = 2.0) -> mpdclient.MPDClient:
        c = mpdclient.MPDClient(socket_path=self.sock, timeout=timeout).connect()
        self.addCleanup(c.close)
        return c


class ReconnectTests(_MPDCase):
    def test_status_reconnects_after_server_drops_the_command(self) -> None:
        c = self._client()
        self.assertEqual(c.command_map("status").get("state"), "play")
        first_conns = self.mpd.connection_count
        self.mpd.drop_next_commands(1)
        status = c.command_map("status")
        self.assertEqual(status.get("state"), "play")
        self.assertGreaterEqual(self.mpd.connection_count, first_conns + 1)
        self.assertGreaterEqual(self.mpd.commands.count("status"), 3)  # initial + drop + retry

    def test_broken_pipe_on_write_reconnects_after_greeting_drop(self) -> None:
        c = self._client()
        self.mpd.drop_next_greetings(0)  # next drop is on the existing sock, via drop after greeting on reconnect
        # Close the live socket so the next write hits BrokenPipe / EOF, then
        # the retry connects to a healthy greeting.
        self.mpd.close_clients()
        status = c.command_map("status")
        self.assertEqual(status.get("state"), "play")
        self.assertGreaterEqual(self.mpd.connection_count, 2)

    def test_timeout_reconnects_and_retries_once(self) -> None:
        c = self._client(timeout=0.25)
        self.mpd.hang_next_commands(1)
        status = c.command_map("status")
        self.assertEqual(status.get("state"), "play")
        self.assertGreaterEqual(self.mpd.commands.count("status"), 2)

    def test_retry_is_exactly_once_then_raises(self) -> None:
        c = self._client()
        self.mpd.drop_next_commands(2)
        with self.assertRaises(mpdclient.MPDError):
            c.command_map("status")
        # original + one retry, no third attempt
        # first connect already issued no status; both attempts are the two drops
        dropped = [cmd for cmd in self.mpd.commands if cmd == "status"]
        self.assertEqual(len(dropped), 2)

    def test_ack_is_not_retried(self) -> None:
        c = self._client()
        conns = self.mpd.connection_count
        with self.assertRaises(mpdclient.MPDError) as ctx:
            c.command("this-is-not-a-command")
        self.assertIn("ACK", str(ctx.exception))
        self.assertEqual(self.mpd.connection_count, conns)
        self.assertEqual(self.mpd.commands.count("this-is-not-a-command"), 1)

    def test_idle_reconnects_and_reissues_idle(self) -> None:
        c = self._client()
        result: dict[str, list[str]] = {}
        error: list[BaseException] = []

        def run() -> None:
            try:
                result["subs"] = c.idle("player")
            except BaseException as exc:  # noqa: BLE001
                error.append(exc)

        t = threading.Thread(target=run, name="idle-retry", daemon=True)
        t.start()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.mpd._idle_events:
            time.sleep(0.02)
        self.assertTrue(self.mpd._idle_events, "idle was not pending on the fake server")
        idle_before = sum(1 for cmd in self.mpd.commands if cmd.startswith("idle"))
        conns = self.mpd.connection_count
        self.mpd.close_clients()
        # Wait until the client has reconnected and re-issued idle, then notify.
        # (A notify that only wakes the dropped waiter would consume the
        # pending change and leave the new idle blocked.)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            idle_now = sum(1 for cmd in self.mpd.commands if cmd.startswith("idle"))
            if idle_now > idle_before and self.mpd.connection_count > conns:
                break
            time.sleep(0.02)
        else:
            self.fail(
                f"did not re-idle: cmds={self.mpd.commands!r} "
                f"conns={self.mpd.connection_count} err={error!r}"
            )
        self.mpd.notify("player")
        t.join(timeout=2)
        self.assertFalse(t.is_alive())
        self.assertEqual(error, [])
        self.assertEqual(result.get("subs"), ["player"])
        self.assertGreaterEqual(self.mpd.connection_count, 2)
        self.assertGreaterEqual(sum(1 for cmd in self.mpd.commands if cmd.startswith("idle")), 2)
        c.close()


class TransportAndMprisTests(_MPDCase):
    def setUp(self) -> None:
        super().setUp()
        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_AUDIO_STATUS",)}
        self.audio = Path(self.td.name) / "audio.json"
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(self.audio)
        self.audio.write_text('{"active": true, "user_mute": false}')

    def tearDown(self) -> None:
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def test_transport_toggle_after_stale_connection_plays(self) -> None:
        self.mpd.set_state(state="pause")
        rt = PlayerRuntime(socket_path=self.sock, scan_on_start=False)
        # Establish a persistent command connection, then drop it.
        rt.transport("pause")
        self.mpd.drop_next_commands(1)
        rt.transport("toggle")
        self.assertEqual(self.mpd.status["state"], "play")
        self.assertIn("pause 0", self.mpd.commands)
        self.assertFalse(any(cmd.startswith("setvol") or "mute" in cmd.lower() for cmd in self.mpd.commands))

    def test_transport_respects_can_play_after_reconnect(self) -> None:
        self.mpd.set_state(state="pause")
        self.audio.write_text('{"active": true, "user_mute": true}')
        rt = PlayerRuntime(socket_path=self.sock, scan_on_start=False)
        rt.transport("pause")
        before = list(self.mpd.commands)
        self.mpd.drop_next_commands(1)
        rt.transport("play")
        new_cmds = self.mpd.commands[len(before):]
        # Reconnect retries status, but must not start playback.
        self.assertTrue(any(cmd == "status" for cmd in new_cmds))
        self.assertFalse(any(cmd == "play" or cmd == "pause 0" for cmd in new_cmds))
        self.assertEqual(self.mpd.status["state"], "pause")

    def test_transport_ignores_volume_even_after_reconnect(self) -> None:
        rt = PlayerRuntime(socket_path=self.sock, scan_on_start=False)
        rt.transport("pause")
        self.mpd.drop_next_commands(1)
        volume_before = self.mpd.status["volume"]
        rt.transport("volume 10")
        self.assertEqual(self.mpd.status["volume"], volume_before)
        self.assertFalse(any(cmd.startswith("setvol") or "volume" in cmd for cmd in self.mpd.commands))

    def test_mpris_handlers_log_instead_of_raising(self) -> None:
        def boom(_action: str) -> None:
            raise BrokenPipeError("flush")

        iface = PlayerInterface(PlayerState(), boom, lambda _p: None)
        with self.assertLogs("capstan-player", level="WARNING") as cm:
            iface.PlayPause()
            iface.Play()
            iface.Pause()
            iface.Next()
            iface.Previous()
        self.assertEqual(
            [r.getMessage() for r in cm.records],
            [
                "MPRIS PlayPause failed: flush",
                "MPRIS Play failed: flush",
                "MPRIS Pause failed: flush",
                "MPRIS Next failed: flush",
                "MPRIS Previous failed: flush",
            ],
        )

    def test_mpris_playpause_succeeds_after_stale_connection(self) -> None:
        self.mpd.set_state(state="pause")
        rt = PlayerRuntime(socket_path=self.sock, scan_on_start=False)
        iface = rt.mpris.player
        iface.Pause()
        self.mpd.drop_next_commands(1)
        iface.PlayPause()  # must not raise
        self.assertEqual(self.mpd.status["state"], "play")

    def test_mpris_playpause_when_mpd_is_down_does_not_raise(self) -> None:
        rt = PlayerRuntime(socket_path=self.sock, scan_on_start=False)
        iface = rt.mpris.player
        iface.Pause()
        self.mpd.stop()
        with self.assertLogs("capstan-player", level="WARNING"):
            iface.PlayPause()  # must not raise into D-Bus


class StaleHelperTests(unittest.TestCase):
    def test_is_stale_covers_named_errors_and_eof(self) -> None:
        self.assertTrue(mpdclient._is_stale(BrokenPipeError()))
        self.assertTrue(mpdclient._is_stale(ConnectionResetError()))
        self.assertTrue(mpdclient._is_stale(ConnectionAbortedError()))
        self.assertTrue(mpdclient._is_stale(socket.timeout()))
        self.assertTrue(mpdclient._is_stale(mpdclient.MPDError("MPD connection closed")))
        self.assertTrue(mpdclient._is_stale(OSError(32, "Broken pipe")))  # EPIPE
        self.assertFalse(mpdclient._is_stale(mpdclient.MPDError("ACK [5@0] {play} Not playing")))
        self.assertFalse(mpdclient._is_stale(ValueError("nope")))


if __name__ == "__main__":
    unittest.main()
