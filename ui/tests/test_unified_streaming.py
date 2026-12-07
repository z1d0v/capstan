"""Tests for 0.9.0 unified Library/Streaming player mode, Quick Settings toggle,
player-first default, and streaming-aware Sound page."""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import cairo

from capstan_player.stream_status import StreamStatus
from capstan_player_ui import layout as L
from capstan_player_ui import model as M
from capstan_player_ui import render as R
from capstan_player_ui import render_library as RL
from capstan_player_ui import soundpage as SP
from capstan_player_ui.gestures import Controller
from capstan_player_ui.pages import SCREEN_LIBRARY, SCREEN_PLAYER, SCREEN_SOUND
from capstan_player_ui.stream_client import StreamBrowseClient
from capstan_shell import shade as SH
from capstan_shell.statusbar import BarState
from capstan_ui import homeprefs, playermode, template
from capstan_widgets.data import NowPlaying


class _FakeStreamServer:
    def __init__(self, handler):
        self._dir = tempfile.mkdtemp(prefix="capstan-stream-test-")
        self.path = Path(self._dir) / "stream.sock"
        self.requests: list[dict] = []
        self._handler = handler
        self._stop = threading.Event()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(str(self.path))
        self._srv.listen(8)
        self._srv.settimeout(0.1)
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                buf = b""
                while b"\n" not in buf:
                    chunk = conn.recv(8192)
                    if not chunk:
                        break
                    buf += chunk
                if not buf:
                    continue
                req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
                self.requests.append(req)
                rep = self._handler(req)
                conn.sendall((json.dumps(rep) + "\n").encode("utf-8"))

    def close(self) -> None:
        self._stop.set()
        try:
            self._srv.close()
        except OSError:
            pass
        self._t.join(timeout=1.0)
        try:
            self.path.unlink(missing_ok=True)
            os.rmdir(self._dir)
        except OSError:
            pass


class _DummyApi:
    def __getattr__(self, _name):
        return lambda *a, **kw: None


def _draw_surface(fn, *args) -> None:
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.W), int(L.H))
    cr = cairo.Context(surf)
    fn(cr, *args)


class UnifiedStreamingTests(unittest.TestCase):
    def test_player_first_default(self):
        self.assertFalse(template.HOME)
        self.assertEqual(homeprefs.default_page(), "player")
        with tempfile.TemporaryDirectory() as td:
            self.assertTrue(homeprefs.boot_to_player_now(runtime_dir=td))

    def test_playermode_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mode.json"
            self.assertEqual(playermode.load(p)["mode"], "library")
            playermode.save("streaming", "qobuz", path=p)
            got = playermode.load(p)
            self.assertEqual(got["mode"], "streaming")
            self.assertEqual(got["service"], "qobuz")

    def test_quick_settings_shade_mode_toggle(self):
        off_model = SH.ShadeModel(streaming_available=False)
        on_model = SH.ShadeModel(streaming_available=True, player_mode="library")
        self.assertGreater(SH.shade_panel_height(on_model), SH.shade_panel_height(off_model))
        lay = SH.layout_shade(on_model)
        hit_ids = [rid for rid, _ in lay.hits]
        self.assertIn("mode:library", hit_ids)
        self.assertIn("mode:streaming", hit_ids)
        nxt, action = SH.apply_tap(on_model, "mode:streaming")
        self.assertEqual(nxt.player_mode, "streaming")
        self.assertEqual(action, ("mode", "streaming"))
        _draw_surface(SH.draw_shade, BarState(), nxt)

    def test_streaming_library_tabs_have_tidal_qobuz_top_right(self):
        st = M.UIState()
        st.nav.screen = SCREEN_LIBRARY
        st.streaming.available = True
        st.streaming.mode = "streaming"
        st.streaming.service = "tidal"
        st.streaming.tab = "albums"
        st.streaming.albums = [
            {"id": "a1", "title": "Kind of Blue", "artist": "Miles Davis", "art": "", "service": "tidal", "_stream": True},
        ]
        _draw_surface(RL.draw_library_screen, st)
        hit_ids = [rid for rid, _ in st.lib.hits]
        self.assertIn("svc:tidal", hit_ids)
        self.assertIn("svc:qobuz", hit_ids)
        self.assertIn("stab:albums", hit_ids)
        self.assertIn("stab:playlists", hit_ids)
        self.assertIn("stab:tracks", hit_ids)
        self.assertIn("mode:toggle", hit_ids)
        self.assertIn("s-album:0", hit_ids)
        self.assertNotIn("sort:artist", hit_ids)
        self.assertNotIn("sort:title", hit_ids)

    def test_streaming_controller_switching_and_play(self):
        st = M.UIState()
        st.nav.screen = SCREEN_LIBRARY
        st.streaming.available = True
        st.streaming.mode = "streaming"
        st.streaming.service = "tidal"
        st.streaming.tracks = [
            {"id": "t1", "title": "So What", "artist": "Miles Davis", "album": "Kind of Blue", "duration": 545, "_stream": True},
        ]
        played = []
        loaded = []
        toasts = []
        ctl = Controller(st, _DummyApi(), toast=toasts.append)
        ctl.on_stream_load = lambda force: loaded.append((st.streaming.service, st.streaming.tab, force))
        ctl.on_stream_play = lambda svc, tracks, idx: played.append((svc, len(tracks), idx))
        with mock.patch.object(ctl, "audio_ok", return_value=True):
            _draw_surface(RL.draw_library_screen, st)
            # Switch service to Qobuz
            r_qobuz = next(r for rid, r in st.lib.hits if rid == "svc:qobuz")
            ctl.lib_tap(r_qobuz[0] + 5, r_qobuz[1] + 5)
            self.assertEqual(st.streaming.service, "qobuz")
            self.assertTrue(any(s == "qobuz" for s, _, _ in loaded))
            # Switch to Tracks tab and play track 0
            r_tracks = next(r for rid, r in st.lib.hits if rid == "stab:tracks")
            ctl.lib_tap(r_tracks[0] + 5, r_tracks[1] + 5)
            self.assertEqual(st.streaming.tab, "tracks")
            _draw_surface(RL.draw_library_screen, st)
            r_t0 = next(r for rid, r in st.lib.hits if rid == "s-track:0")
            ctl.lib_tap(r_t0[0] + 10, r_t0[1] + 10)
            self.assertEqual(played, [("qobuz", 1, 0)])

    def test_player_screen_draws_streaming_badge_when_streaming(self):
        st = M.UIState()
        st.nav.screen = SCREEN_PLAYER
        st.np = NowPlaying(title="So What", artist="Miles Davis", album="Kind of Blue", duration_s=545, position_s=30, playing=True, status="Playing")
        st.stream = StreamStatus(active=True, service="tidal", service_label="TIDAL", state="playing", track_id="t1")
        _draw_surface(R.draw_screen, st)

    def test_sound_page_disables_local_only_rows_while_streaming(self):
        state = {
            "mode": "bitperfect", "eq": "off", "dsee": False, "dcpl": "off",
            "replaygain": "track", "normalizer": False, "vinyl": 0, "vinyl_available": True,
            "dsp_capabilities": {"remaster": True, "dsee": True, "dcpl": True, "eq": True, "normalizer": True, "peq": True, "crossfeed": True},
        }
        lay_local = SP.sound_page_layout(state, streaming=False)
        lay_stream = SP.sound_page_layout(state, streaming=True)
        by_id_local = {r["id"]: r for r in lay_local["rows"]}
        by_id_stream = {r["id"]: r for r in lay_stream["rows"]}
        self.assertEqual(list(by_id_local.keys()), list(by_id_stream.keys()))
        self.assertTrue(by_id_local["replaygain"]["available"])
        self.assertFalse(by_id_stream["replaygain"]["available"])
        self.assertFalse(by_id_stream["remaster"]["available"])
        self.assertTrue(by_id_stream["dsee"]["available"])
        self.assertTrue(by_id_stream["eq"]["available"])
        # Tapping replaygain while streaming shows toast and does not change sound state.
        st = M.UIState(sound=dict(state))
        st.nav.screen = SCREEN_SOUND
        st.stream = StreamStatus(active=True, service="tidal", service_label="TIDAL", state="playing")
        toasts = []
        ctl = Controller(st, _DummyApi(), toast=toasts.append)
        self.assertEqual(ctl.sound_tap("toggle:replaygain"), "")
        self.assertEqual(toasts, ["local library only"])

    def test_stream_browse_client_over_unix_socket(self):
        def handler(req):
            cmd = req.get("cmd")
            if cmd == "services":
                return {"ok": True, "services": {"tidal": {"signed_in": True}, "qobuz": {"signed_in": False}}}
            if cmd == "browse" and req.get("kind") == "favorite_albums":
                return {"ok": True, "albums": [{"id": "al1", "title": "Blue Train", "artist": "John Coltrane"}]}
            if cmd == "browse" and req.get("kind") == "search_tracks":
                return {"ok": True, "tracks": [{"id": "tr1", "title": "Blue Train", "artist": "John Coltrane", "duration_s": 643}]}
            if cmd == "browse" and req.get("kind") == "search_albums":
                return {"ok": True, "albums": [{"id": "al1", "title": "Blue Train", "artist": "John Coltrane"}]}
            if cmd == "play_queue":
                return {"ok": True}
            return {"ok": True}

        srv = _FakeStreamServer(handler)
        try:
            with tempfile.TemporaryDirectory() as cache_dir:
                cli = StreamBrowseClient(sock_path=srv.path, cache_dir=cache_dir)
                self.assertTrue(cli.available())
                self.assertTrue(cli.services()["tidal"]["signed_in"])
                albums, err = cli.favorite_albums("tidal")
                self.assertEqual(err, "")
                self.assertEqual(albums[0]["title"], "Blue Train")
                # Disk cache persisted
                self.assertEqual(cli.load_cache("tidal", "albums")[0]["title"], "Blue Train")
                sa, st_tracks, serr = cli.search("tidal", "Blue")
                self.assertEqual(serr, "")
                self.assertEqual(len(sa), 1)
                self.assertEqual(len(st_tracks), 1)
                rep = cli.play_tracks("tidal", st_tracks, 0)
                self.assertTrue(rep["ok"])
                pq = next(r for r in srv.requests if r.get("cmd") == "play_queue")
                self.assertEqual(pq["tracks"][0]["service"], "tidal")
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
