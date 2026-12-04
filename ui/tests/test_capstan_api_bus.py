"""org.capstan.Player queue API and OpenView -> capstan-player-ui over a real session bus."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "capstan-player"))
sys.path.insert(0, str(HERE))

from capstan_player.mpris import CAPSTAN_IFACE, OBJECT_PATH, OPEN_VIEW_OK, UI_BUS_NAME  # noqa: E402
from capstan_player.service import PlayerRuntime  # noqa: E402
from testsupport.mpd import FakeMPD  # noqa: E402


@unittest.skipUnless(os.environ.get("DBUS_SESSION_BUS_ADDRESS"), "needs a D-Bus session (dbus-run-session)")
class CapstanApiBusTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.td.name, "mpd.sock")
        self.mpd = FakeMPD(self.sock).start()
        songs = [{"file": f"M/K/{i}.flac", "Title": t, "Album": "Kiln Of Blue", "Artist": "Mirel Davanzo",
                  "Track": str(i), "duration": "60"} for i, t in enumerate(["So Warm", "Freddo Freewheeler"], 1)]
        self.mpd.library = songs
        self.mpd.load_queue(songs, current=0)
        self._prev = os.environ.get("CAPSTAN_MPRIS_BUS_NAME")
        os.environ["CAPSTAN_MPRIS_BUS_NAME"] = "org.mpris.MediaPlayer2.capstanapitest"
        from testsupport.libctl import make_index

        make_index(Path(self.td.name)).close()
        self.audio = os.path.join(self.td.name, "audio.json")
        self._env = {k: os.environ.get(k) for k in ("CAPSTAN_LIBRARY_DB", "CAPSTAN_STATS", "CAPSTAN_ART_CACHE",
                                                     "CAPSTAN_MUSIC_DIR", "CAPSTAN_AUDIO_STATUS")}
        os.environ.update(CAPSTAN_LIBRARY_DB=os.path.join(self.td.name, "lib.db"),
                          CAPSTAN_STATS=os.path.join(self.td.name, "stats.json"),
                          CAPSTAN_ART_CACHE=os.path.join(self.td.name, "art"),
                          CAPSTAN_MUSIC_DIR="/music", CAPSTAN_AUDIO_STATUS=self.audio)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.mpd.stop()
        self.td.cleanup()
        if self._prev is None:
            os.environ.pop("CAPSTAN_MPRIS_BUS_NAME", None)
        else:
            os.environ["CAPSTAN_MPRIS_BUS_NAME"] = self._prev

    def test_api_and_open_view(self):
        async def scenario():
            from dbus_next.aio import MessageBus

            rt = PlayerRuntime(socket_path=self.sock, scan_on_start=False)
            spawned = []
            # Unit start fails here, so _ensure_ui falls back to a last-resort exec.
            rt.start_unit = lambda: False
            rt.spawn_exec = lambda view: spawned.append(view)
            bus = await MessageBus().connect()
            rt._bus = bus
            await rt.mpris.export(bus)
            name = os.environ["CAPSTAN_MPRIS_BUS_NAME"]

            client = await MessageBus().connect()
            intro = await client.introspect(name, OBJECT_PATH)
            capstan = client.get_proxy_object(name, OBJECT_PATH, intro).get_interface(CAPSTAN_IFACE)

            q = json.loads(await capstan.call_get_queue())
            self.assertEqual(q["current"], 0)
            self.assertEqual([t["title"] for t in q["tracks"]], ["So Warm", "Freddo Freewheeler"])
            self.assertEqual(await capstan.call_enqueue("", "next"), "ok")
            self.assertTrue((await capstan.call_enqueue("x/y.m4a", "end")).startswith("error:"))
            fav = json.loads(await capstan.call_toggle_favorite(""))
            self.assertEqual(fav, {"favorite": True})
            self.assertTrue(await capstan.call_is_favorite(""))
            self.assertEqual(json.loads(await capstan.call_list_playlists()), ["Favorites"])
            self.assertEqual(await capstan.call_new_playlist("Late Night", ""), "ok")
            tracks = json.loads(await capstan.call_get_album_tracks())
            self.assertEqual(len(tracks["tracks"]), 2)
            self.assertEqual(json.loads(await capstan.call_get_lyrics())["lines"], [])
            self.assertEqual(await capstan.call_play_queue_position(1), "ok")

            # Library view API (library DB + stored playlists).
            albums = json.loads(await capstan.call_get_library_albums())
            self.assertEqual([a["title"] for a in albums["albums"]], ["Blue & Wistful", "Gentlest Hits", "Kiln Of Blue"])
            artists = json.loads(await capstan.call_get_library_artists())
            self.assertEqual(len(artists["artists"]), 3)
            page = json.loads(await capstan.call_get_artist("Mirel Davanzo"))
            self.assertEqual(page["top"][0]["title"], "Blue in Grey")
            album = json.loads(await capstan.call_get_album("Tessa Chalmers", "Gentlest Hits"))
            self.assertEqual([t["playable"] for t in album["tracks_list"]], [False, True])
            self.assertIn("error", json.loads(await capstan.call_get_album("No", "Body")))
            pls = json.loads(await capstan.call_get_playlists())
            self.assertIn("Favorites", [p["name"] for p in pls])
            self.assertEqual(json.loads(await capstan.call_get_playlist("Late Night"))["name"], "Late Night")
            Path(self.audio).write_text('{"active": false}')
            self.assertEqual(await capstan.call_play_album("Mirel Davanzo", "Kiln Of Blue", "", False), "ok")  # no headphones still plays
            Path(self.audio).write_text('{"active": true, "user_mute": true}')
            self.assertEqual(await capstan.call_play_playlist("Favorites", 0, False), "error: muted")
            Path(self.audio).unlink()
            self.assertEqual(await capstan.call_play_album("Tessa Chalmers", "Gentlest Hits", "", False), "ok")
            self.assertEqual([t["file"] for t in self.mpd.queue], ["Tessa Chalmers/Gentlest Hits/02 - Baby Can I Call You.flac"])
            self.assertTrue((await capstan.call_play_album("Tessa Chalmers", "Gentlest Hits",
                                                       "/music/Tessa Chalmers/Gentlest Hits/01 - Fast Cab.m4a", False)).startswith("error:"))

            # UI not running: OpenView("player") returns ok and starts the
            # last-resort exec when the user unit cannot be started.
            self.assertEqual(await capstan.call_open_view("player"), OPEN_VIEW_OK)
            await asyncio.sleep(0.2)
            self.assertEqual(spawned, ["player"])
            # UI running (owns its bus name): it raises itself, no second start.
            ui = await MessageBus().connect()
            await ui.request_name(UI_BUS_NAME)
            self.assertEqual(await capstan.call_open_view("player"), OPEN_VIEW_OK)
            await asyncio.sleep(0.2)
            self.assertEqual(spawned, ["player"])
            # library and eq are built now; the running UI raises itself, no new process.
            self.assertEqual(await capstan.call_open_view("eq"), OPEN_VIEW_OK)
            self.assertEqual(await capstan.call_open_view("library"), OPEN_VIEW_OK)
            await asyncio.sleep(0.1)
            self.assertEqual(spawned, ["player"])

            # QueueChanged / PlaylistsChanged signals have no arguments.
            seen = []
            capstan.on_queue_changed(lambda: seen.append("q"))
            rt.mpris.capstan.QueueChanged()
            await asyncio.sleep(0.1)
            self.assertEqual(seen, ["q"])
            rt._cmd and rt._cmd.close()
            for b in (ui, client, bus):
                b.disconnect()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
