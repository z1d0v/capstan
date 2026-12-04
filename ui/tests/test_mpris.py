#!/usr/bin/env python3
"""MPRIS service against a fake MPD idle stream on a private session bus."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from testsupport.mpd import FakeMPD  # noqa: E402
from capstan_player import mpdclient  # noqa: E402
from capstan_player.mpris import (  # noqa: E402
    CAPSTAN_IFACE,
    OBJECT_PATH,
    PLAYER_IFACE,
    ROOT_IFACE,
    MPRISService,
    PlayerState,
    apply_mpd,
    metadata_dict,
)


class ApplyMpdTests(unittest.TestCase):
    def test_maps_status_and_quality(self):
        state = PlayerState()
        status = {
            "state": "play",
            "volume": "80",
            "elapsed": "151.0",
            "duration": "252.0",
            "audio": "96000:24:2",
        }
        song = {
            "file": "/tmp/So Warm.flac",
            "title": "So Warm",
            "artist": "Mirel Davanzo",
            "album": "Kiln of Blue",
        }
        changed, qchanged = apply_mpd(
            state, status, song,
            path_cfg={"stage": "b", "pcm": "hw:0,0", "jack": "4.4mm"},
            art_url="file:///tmp/art-256.png",
        )
        self.assertIn("PlaybackStatus", changed)
        self.assertIn("Metadata", changed)
        self.assertTrue(qchanged)
        self.assertEqual(state.playback, "Playing")
        self.assertEqual(state.title, "So Warm")
        self.assertEqual(state.quality["sample_rate"], 96000)
        self.assertEqual(state.quality["bit_depth"], 24)
        self.assertEqual(state.quality["format"], "FLAC")
        self.assertTrue(state.quality["bit_perfect"])
        self.assertIn("hw:0,0", state.quality["output_path"])
        self.assertAlmostEqual(state.volume, 0.8)
        meta = metadata_dict(state)
        self.assertEqual(meta["xesam:title"].value, "So Warm")
        self.assertEqual(meta["mpris:artUrl"].value, "file:///tmp/art-256.png")
        self.assertEqual(meta["mpris:length"].value, 252_000_000)

    def test_hardware_volume_minus_one_means_no_mixer(self):
        state = PlayerState()
        apply_mpd(state, {"state": "stop", "volume": "-1"}, {}, path_cfg={"stage": "b"})
        self.assertFalse(state.has_mixer)
        self.assertEqual(state.volume, 1.0)


def _have_session_bus() -> bool:
    return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))


@unittest.skipUnless(_have_session_bus(), "needs a D-Bus session (dbus-run-session)")
class MprisBusTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.sock = str(Path(self.td.name) / "mpd.socket")
        self.mpd = FakeMPD(self.sock).start()
        os.environ["CAPSTAN_MPD_SOCKET"] = self.sock
        os.environ["CAPSTAN_MPRIS_BUS_NAME"] = "org.mpris.MediaPlayer2.capstantest"
        os.environ["CAPSTAN_PATH_CONF"] = str(Path(self.td.name) / "path.conf")
        Path(os.environ["CAPSTAN_PATH_CONF"]).write_text("stage=b\npcm=hw:0,0\njack=4.4mm\n")

    def tearDown(self):
        self.mpd.stop()
        self.td.cleanup()

    def test_export_properties_methods_and_idle_refresh(self):
        async def scenario():
            from dbus_next.aio import MessageBus

            runtime_state = PlayerState()
            client = mpdclient.MPDClient(socket_path=self.sock, timeout=2.0).connect()

            def transport(action: str) -> None:
                if action.startswith("volume "):
                    client.command("setvol", action.split(None, 1)[1])
                    return
                if action == "toggle":
                    st = client.command_map("status").get("state")
                    if st == "play":
                        client.command("pause", "1")
                    else:
                        client.command("play")
                    return
                if action == "pause":
                    client.command("pause", "1")
                    return
                client.command(action)

            def seek(position_us: int) -> None:
                client.command("seekcur", f"{position_us / 1_000_000:.3f}")

            svc = MPRISService(runtime_state, transport, seek)
            bus = await MessageBus().connect()
            await svc.export(bus)

            status = client.command_map("status")
            song = client.command_map("currentsong")
            changed, qchanged = apply_mpd(
                runtime_state, status, song,
                path_cfg=mpdclient.load_path_conf(),
            )
            svc.notify(changed or ["PlaybackStatus", "Metadata", "Volume"], qchanged or True)

            client_bus = await MessageBus().connect()
            intro = await client_bus.introspect("org.mpris.MediaPlayer2.capstantest", OBJECT_PATH)
            obj = client_bus.get_proxy_object("org.mpris.MediaPlayer2.capstantest", OBJECT_PATH, intro)
            root = obj.get_interface(ROOT_IFACE)
            player = obj.get_interface(PLAYER_IFACE)
            capstan = obj.get_interface(CAPSTAN_IFACE)

            self.assertEqual(await root.get_identity(), "Capstan Player")
            self.assertEqual(await player.get_playback_status(), "Playing")
            meta = await player.get_metadata()
            # dbus-next may return dict of Variants
            def unwrap(v):
                return v.value if hasattr(v, "value") else v
            title = unwrap(meta.get("xesam:title"))
            self.assertEqual(title, "So Warm")
            self.assertTrue(await capstan.get_bit_perfect())
            self.assertEqual(await capstan.get_sample_rate(), 96000)
            self.assertEqual(await capstan.get_bit_depth(), 24)
            self.assertEqual(await capstan.get_format(), "FLAC")
            self.assertIn("hw:0,0", await capstan.get_output_path())

            quality_events = []

            def on_quality(q):
                quality_events.append(q)

            capstan.on_quality_changed(on_quality)

            await player.call_pause()
            # Let FakeMPD apply the command
            await asyncio.sleep(0.05)
            status = client.command_map("status")
            song = client.command_map("currentsong")
            changed, qchanged = apply_mpd(runtime_state, status, song, mpdclient.load_path_conf())
            svc.notify(changed, qchanged)
            self.assertEqual(runtime_state.playback, "Paused")
            self.assertEqual(await player.get_playback_status(), "Paused")

            await player.call_next()
            await asyncio.sleep(0.05)
            status = client.command_map("status")
            song = client.command_map("currentsong")
            changed, qchanged = apply_mpd(runtime_state, status, song, mpdclient.load_path_conf())
            svc.notify(changed, qchanged)
            self.assertEqual(runtime_state.title, "Freddo Freewheeler")

            # Idle: FakeMPD notify should unblock a second connection.
            # Drain leftover player events from the transport commands above.
            with self.mpd._lock:
                self.mpd._pending.clear()
            idle_client = mpdclient.MPDClient(socket_path=self.sock, timeout=2.0).connect()

            def waiter():
                return idle_client.idle("player", "mixer", "database", timeout=2.0)

            loop = asyncio.get_running_loop()
            fut = loop.run_in_executor(None, waiter)
            await asyncio.sleep(0.15)
            self.mpd.notify("database")
            changed_subs = await asyncio.wait_for(fut, timeout=2)
            self.assertIn("database", changed_subs)
            idle_client.close()
            client.close()
            client_bus.disconnect()
            bus.disconnect()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
