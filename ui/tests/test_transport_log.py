"""Transport log lines and MPRIS source tagging."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "capstan-player"))
sys.path.insert(0, str(HERE))

from capstan_player import mpris as mpris_mod  # noqa: E402
from capstan_player.mpris import MPRISService, PlayerInterface, PlayerState  # noqa: E402
from capstan_player.service import PlayerRuntime  # noqa: E402
from testsupport.mpd import FakeMPD  # noqa: E402


def _status_count(cmds: list[str]) -> int:
    return sum(1 for c in cmds if c.split()[0].lower() == "status")


def _transport_lines(records: list[logging.LogRecord]) -> list[str]:
    return [r.getMessage() for r in records if r.getMessage().startswith("transport:")]


class TransportLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.sock = str(Path(self.td.name) / "mpd.socket")
        self.mpd = FakeMPD(self.sock).start()
        self.audio = Path(self.td.name) / "audio.json"
        self._old = os.environ.get("CAPSTAN_AUDIO_STATUS")
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(self.audio)
        self.audio.write_text(json.dumps({"active": True, "route": "se", "user_mute": False}))
        self.rt = PlayerRuntime(socket_path=self.sock, music_dir=self.td.name, scan_on_start=False)
        self.rt.state.playback = "Playing"

    def tearDown(self) -> None:
        self.mpd.stop()
        if self._old is None:
            os.environ.pop("CAPSTAN_AUDIO_STATUS", None)
        else:
            os.environ["CAPSTAN_AUDIO_STATUS"] = self._old
        self.td.cleanup()

    def test_playpause_from_mpris_logs_before_and_after(self):
        self.mpd.status["state"] = "pause"
        self.mpd.status["error"] = ""
        self.rt.state.playback = "Paused"
        with self.assertLogs("capstan-player", level="INFO") as cm:
            self.rt.transport("toggle", source="PlayPause from :1.42 (mpris)")
        lines = _transport_lines(cm.records)
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(
            lines[0],
            "transport: PlayPause from :1.42 (mpris) pause 0 pause->play error=''",
        )

    def test_pause_next_prev_stop_and_widgets_source(self):
        self.mpd.status["state"] = "play"
        cases = [
            ("pause", "ui", "pause 1", "play", "pause"),
            ("next", "widgets", "next", "play", "play"),
            ("previous", "shell", "prev", "play", "play"),
            ("stop", "player", "stop", "play", "stop"),
        ]
        for action, source, planned, before, after in cases:
            self.mpd.status["state"] = "play"
            self.rt.state.playback = "Playing"
            with self.assertLogs("capstan-player", level="INFO") as cm:
                self.rt.transport(action, source=source)
            lines = _transport_lines(cm.records)
            self.assertEqual(len(lines), 1, (action, lines))
            self.assertEqual(
                lines[0],
                f"transport: {source} {planned} {before}->{after} error=''",
                action,
            )

    def test_pause_uses_cached_state_and_one_status_after(self):
        self.mpd.status["state"] = "play"
        self.rt.state.playback = "Playing"
        before = list(self.mpd.commands)
        with self.assertLogs("capstan-player", level="INFO"):
            self.rt.transport("pause", source="ui")
        sent = self.mpd.commands[len(before):]
        self.assertEqual(_status_count(sent), 1, sent)
        self.assertTrue(any(c.split()[0].lower() == "pause" for c in sent), sent)

    def test_toggle_uses_existing_status_plus_one_after(self):
        self.mpd.status["state"] = "pause"
        before = list(self.mpd.commands)
        with self.assertLogs("capstan-player", level="INFO"):
            self.rt.transport("toggle", source="PlayPause (mpris)")
        sent = self.mpd.commands[len(before):]
        self.assertEqual(_status_count(sent), 2, sent)  # decision + after

    def test_route_off_play_is_sent_not_suppressed(self):
        self.audio.write_text(json.dumps({"active": False, "route": "off", "user_mute": False}))
        self.mpd.status["state"] = "pause"
        before = list(self.mpd.commands)
        with self.assertLogs("capstan-player", level="INFO") as cm:
            self.rt.transport("play", source="Play from :1.42 (mpris)")
        sent = self.mpd.commands[len(before):]
        self.assertTrue(any(c.split()[0].lower() in ("play", "pause") for c in sent), sent)
        for line in _transport_lines(cm.records):
            self.assertNotIn("suppressed='", line.replace("suppressed=''", ""))

    def test_direct_transport_defaults_source_to_player(self):
        self.mpd.status["state"] = "stop"
        with self.assertLogs("capstan-player", level="INFO") as cm:
            self.rt.transport("play")
        lines = _transport_lines(cm.records)
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("transport: player play stop->play error=''"), lines[0])


class MprisSourceTests(unittest.TestCase):
    def test_playpause_passes_method_and_sender(self):
        seen: list[tuple[str, str | None]] = []

        def transport(action: str, source: str | None = None) -> None:
            seen.append((action, source))

        iface = PlayerInterface(PlayerState(), transport, lambda p: None)
        token = mpris_mod._dbus_sender.set(":1.42")
        try:
            iface.PlayPause()
            iface.Play()
            iface.Pause()
            iface.Stop()
            iface.Next()
            iface.Previous()
        finally:
            mpris_mod._dbus_sender.reset(token)
        self.assertEqual(
            seen,
            [
                ("toggle", "PlayPause from :1.42 (mpris)"),
                ("play", "Play from :1.42 (mpris)"),
                ("pause", "Pause from :1.42 (mpris)"),
                ("stop", "Stop from :1.42 (mpris)"),
                ("next", "Next from :1.42 (mpris)"),
                ("previous", "Previous from :1.42 (mpris)"),
            ],
        )

    def test_playpause_without_sender_still_tags_mpris(self):
        seen: list[tuple[str, str | None]] = []

        def transport(action: str, source: str | None = None) -> None:
            seen.append((action, source))

        iface = PlayerInterface(PlayerState(), transport, lambda p: None)
        token = mpris_mod._dbus_sender.set("")
        try:
            iface.PlayPause()
        finally:
            mpris_mod._dbus_sender.reset(token)
        self.assertEqual(seen, [("toggle", "PlayPause (mpris)")])

    def test_legacy_transport_without_source_kw_still_works(self):
        seen: list[str] = []

        def transport(action: str) -> None:
            seen.append(action)

        iface = PlayerInterface(PlayerState(), transport, lambda p: None)
        iface.PlayPause()
        self.assertEqual(seen, ["toggle"])


def _have_session_bus() -> bool:
    return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))


@unittest.skipUnless(_have_session_bus(), "needs a D-Bus session (dbus-run-session)")
class MprisSenderBusTests(unittest.TestCase):
    def test_playpause_over_the_bus_includes_the_invocation_sender(self):
        import asyncio
        from dbus_next.aio import MessageBus

        seen: list[tuple[str, str | None]] = []

        def transport(action: str, source: str | None = None) -> None:
            seen.append((action, source))

        async def scenario():
            os.environ["CAPSTAN_MPRIS_BUS_NAME"] = "org.mpris.MediaPlayer2.capstantest.log"
            svc = MPRISService(PlayerState(), transport, lambda p: None)
            bus = await MessageBus().connect()
            await svc.export(bus)
            client_bus = await MessageBus().connect()
            sender = client_bus.unique_name
            intro = await client_bus.introspect(
                "org.mpris.MediaPlayer2.capstantest.log",
                "/org/mpris/MediaPlayer2",
            )
            obj = client_bus.get_proxy_object(
                "org.mpris.MediaPlayer2.capstantest.log",
                "/org/mpris/MediaPlayer2",
                intro,
            )
            player = obj.get_interface("org.mpris.MediaPlayer2.Player")
            await player.call_play_pause()
            await asyncio.sleep(0.05)
            client_bus.disconnect()
            bus.disconnect()
            return sender

        sender = asyncio.run(scenario())
        self.assertEqual(len(seen), 1, seen)
        self.assertEqual(seen[0][0], "toggle")
        self.assertEqual(seen[0][1], f"PlayPause from {sender} (mpris)")


if __name__ == "__main__":
    unittest.main()
