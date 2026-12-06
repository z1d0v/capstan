"""Unit tests for Capstan core streaming integration, QR code login, and hardware hooks."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cairo

from capstan_player import stream_status
from capstan_player_ui import model as PM
from capstan_player_ui import render as PR
from capstan_shell import home as SH
from capstan_ui import qrcode as QR


def _load_script(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


REPO_ROOT = Path(__file__).resolve().parents[2]


class TestQrEncoder(unittest.TestCase):
    def test_encodes_tidal_url_and_versions_1_to_6(self):
        self.assertIsNone(QR.encode_qr(""))
        self.assertIsNone(QR.encode_qr("x" * 200))
        for sample in ("https://link.tidal.com/ABCDE", "A" * 12, "B" * 24, "C" * 40, "D" * 60, "E" * 82, "F" * 100):
            mat = QR.encode_qr(sample)
            self.assertIsNotNone(mat, f"len={len(sample)}")
            assert mat is not None
            self.assertEqual(len(mat), len(mat[0]))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 320)
            cr = cairo.Context(surf)
            self.assertTrue(QR.paint_qr(cr, 10, 10, 300, sample))
            if shutil.which("zbarimg"):
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                    p = tf.name
                try:
                    surf.write_to_png(p)
                    out = subprocess.check_output(["zbarimg", "--raw", "-q", p], text=True).strip()
                    self.assertEqual(out, sample)
                finally:
                    os.unlink(p)


class TestStreamCoreIntegration(unittest.TestCase):
    def test_stream_status_sets_playing_bool(self):
        playing = stream_status.StreamStatus(active=True, service="tidal", service_label="TIDAL", state="playing", title="Time")
        paused = stream_status.StreamStatus(active=True, service="tidal", service_label="TIDAL", state="paused", title="Time")
        self.assertTrue(playing.to_now_playing().playing)
        self.assertEqual(playing.to_now_playing().status, "Playing")
        self.assertFalse(paused.to_now_playing().playing)
        self.assertEqual(paused.to_now_playing().status, "Paused")

    def test_lossy_stream_format_quality_shows_sample_rate(self):
        # Local PCM with unknown bit depth stays blank; active streaming allows rate-only.
        self.assertEqual(PM.format_player_quality(44100, 0), "")
        self.assertEqual(PM.format_player_quality(44100, 0, allow_rate_only=True), "44.1 kHz")
        self.assertEqual(PM.format_player_quality(48000, 0, allow_rate_only=True), "48 kHz")
        self.assertEqual(PM.format_player_quality(96000, 24), "96 kHz / 24 bit")
        s = stream_status.StreamStatus(active=True, service="tidal", service_label="TIDAL", state="playing", title="T", sample_rate=44100, bits=0, codec="AAC")
        rows = dict(PM.player_rows(s.to_now_playing(), stream=s))
        self.assertEqual(rows.get("quality"), "44.1 kHz")

    def test_stream_ui_registered_in_shell_go_home(self):
        apps = SH.registered_apps()
        self.assertIn("capstan-stream-ui", apps)
        self.assertIn("org.capstan.StreamUI", apps)
        self.assertEqual(apps["capstan-stream-ui"].bus, "org.capstan.StreamUI")
        self.assertEqual(apps["capstan-stream-ui"].method, "Hide")

    def test_load_art_cache_invalidates_when_stream_cover_rewritten(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "stream-cover.jpg"
            # Write two distinct solid PNGs to the same path with different mtime/size
            s1 = cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 32)
            c1 = cairo.Context(s1)
            c1.set_source_rgb(1, 0, 0)
            c1.paint()
            s1.write_to_png(str(p))
            key1 = PR._art_cache_key(str(p), 64)

            time.sleep(0.02)
            s2 = cairo.ImageSurface(cairo.FORMAT_ARGB32, 48, 48)
            c2 = cairo.Context(s2)
            c2.set_source_rgb(0, 1, 0)
            c2.paint()
            s2.write_to_png(str(p))
            key2 = PR._art_cache_key(str(p), 64)
            self.assertNotEqual(key1, key2)

    def test_home_play_pause_handler_pauses_stream_even_when_muted(self):
        from capstan_widgets import app as WA

        sent: list[str] = []
        toasts: list[str] = []
        tile = SimpleNamespace(show_toast=toasts.append, np=SimpleNamespace(playing=True, status="Playing"))
        handler = WA._play_pause_handler(tile)

        active_playing = stream_status.StreamStatus(active=True, service="tidal", state="playing")
        active_paused = stream_status.StreamStatus(active=True, service="tidal", state="paused")
        blocked_audio = SimpleNamespace(can_play=False, play_block_message="muted", message="muted")

        with mock.patch("capstan_player.stream_status.read", return_value=active_playing), \
             mock.patch("capstan_player.stream_status.send_command_async", side_effect=lambda cmd, **kw: sent.append(cmd)), \
             mock.patch("capstan_player.audio_status.read", return_value=blocked_audio):
            handler()
        self.assertEqual(sent, ["pause"])
        self.assertEqual(toasts, [])

        # Resuming while blocked shows toast and does NOT send resume
        sent.clear()
        with mock.patch("capstan_player.stream_status.read", return_value=active_paused), \
             mock.patch("capstan_player.stream_status.send_command_async", side_effect=lambda cmd, **kw: sent.append(cmd)), \
             mock.patch("capstan_player.audio_status.read", return_value=blocked_audio):
            handler()
        self.assertEqual(sent, [])
        self.assertEqual(toasts, ["muted"])

    def test_audio_route_unplug_pauses_active_stream(self):
        mod = _load_script(REPO_ROOT / "packages/capstan-audio/capstan-audio-route", "capstan_audio_route_test")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "stream.json").write_text(json.dumps({"active": True, "state": "playing", "pid": os.getpid()}))
            sp = d / "stream.sock"
            seen: list[dict] = []
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sp))
            srv.listen(1)

            def serve():
                conn, _ = srv.accept()
                with conn:
                    seen.append(json.loads(conn.recv(4096).decode("utf-8")))
                    conn.sendall(b'{"ok":true}\n')
                srv.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            res = mod.stream_pause_if_playing("unplug", status_glob=str(d / "stream.json"))
            t.join(timeout=2)
            self.assertEqual(res, "paused")
            self.assertEqual(seen, [{"cmd": "pause"}])

    def test_capstan_input_play_pause_kind_checks_active_stream_first(self):
        mod = _load_script(REPO_ROOT / "packages/capstan-input/capstan-input", "capstan_input_test")
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "stream.json"
            sf.write_text(json.dumps({"active": True, "state": "playing", "pid": os.getpid()}))
            self.assertEqual(mod.stream_state(status_glob=str(sf)), "play")
            with mock.patch.object(mod, "stream_state", return_value="play"), \
                 mock.patch.object(mod, "mpd_state", return_value="pause"):
                self.assertEqual(mod.play_pause_kind(), "pause")
            sf.write_text(json.dumps({"active": True, "state": "paused", "pid": os.getpid()}))
            self.assertEqual(mod.stream_state(status_glob=str(sf)), "pause")

    def test_paused_stream_yields_to_playing_local_library(self):
        from capstan_shell.chrome import ChromeApp
        from capstan_ui.nowplaying import NowPlaying
        from capstan_widgets import app as WA
        from capstan_widgets import sources as WS

        paused_stream = stream_status.StreamStatus(
            present=True, active=True, service="tidal", service_label="TIDAL",
            state="paused", title="Old Stream Track", artist="Stream Artist",
        )
        playing_stream = stream_status.StreamStatus(
            present=True, active=True, service="tidal", service_label="TIDAL",
            state="playing", title="Live Stream Track", artist="Stream Artist",
        )
        local_playing = NowPlaying(
            playing=True, status="Playing", title="Local Library Track", artist="Local Artist",
        )
        local_paused = NowPlaying(
            playing=False, status="Paused", title="Local Library Track", artist="Local Artist",
        )

        # takes_precedence: paused stream yields to playing MPD, wins over paused MPD
        self.assertFalse(stream_status.takes_precedence(paused_stream, local_playing))
        self.assertTrue(stream_status.takes_precedence(paused_stream, local_paused))
        self.assertTrue(stream_status.takes_precedence(playing_stream, local_playing))

        # Home state shows local playing track instead of stale paused stream
        shown, src = WS.home_state(local_playing, paused_stream, ("tidal",), True)
        self.assertEqual(shown.title, "Local Library Track")
        self.assertTrue(shown.playing)
        self.assertEqual(src.active, "library")
        self.assertFalse(src.streaming)

        # Home Play/Pause routes to MPD when library is playing over a paused stream
        stream_cmds: list[str] = []
        mpris_calls: list[str] = []
        tile = SimpleNamespace(
            show_toast=lambda _m: None,
            nowplaying=local_playing,
            sources=src,
        )
        with mock.patch("capstan_player.stream_status.read", return_value=paused_stream), \
             mock.patch("capstan_player.stream_status.send_command_async", side_effect=lambda c, **_: stream_cmds.append(c)), \
             mock.patch("capstan_player_ui.client.play_pause", side_effect=lambda: mpris_calls.append("toggle")):
            WA._play_pause_handler(tile)()
        self.assertEqual(stream_cmds, [])
        self.assertEqual(mpris_calls, ["toggle"])

        # Shell chrome (_active_np) prefers playing local MPD over paused stream
        chrome = ChromeApp.__new__(ChromeApp)
        chrome.np = local_playing
        chrome._stream_np = paused_stream.to_now_playing()
        self.assertEqual(chrome._active_np().title, "Local Library Track")

        # PlayerRuntime._stream_transport yields to playing MPD when stream is paused
        try:
            from capstan_player.service import PlayerRuntime
        except ModuleNotFoundError:
            return
        rt = PlayerRuntime(scan_on_start=False)
        rt.state.playback = "Playing"
        with mock.patch("capstan_player.stream_status.read", return_value=paused_stream):
            self.assertFalse(rt._stream_transport("toggle", "player"))

    def test_library_play_stops_active_stream_before_starting_mpd(self):
        try:
            from capstan_player.service import PlayerRuntime
        except ModuleNotFoundError as exc:
            self.skipTest(f"optional dependency missing: {exc}")

        events: list[str] = []
        paused_stream = stream_status.StreamStatus(present=True, active=True, service="tidal", state="paused")
        rt = PlayerRuntime(scan_on_start=False)
        rt._gate = lambda: None
        rt._with_client = lambda fn: events.append("mpd-play") or "ok"
        rt.album_page = lambda artist, title: {
            "tracks_list": [{"file": "a.flac", "path": "/music/a.flac", "playable": True}]
        }
        rt.playlist_page = lambda name: {
            "tracks": [{"file": "a.flac", "path": "/music/a.flac", "playable": True}]
        }

        with mock.patch("capstan_player.stream_status.read", return_value=paused_stream), \
             mock.patch("capstan_player.stream_status.send_command", side_effect=lambda c, **_: events.append(f"stream-{c}") or {"ok": True}):
            rt.play_album("Artist", "Album")
            rt.play_playlist("Favs")
            rt.play_position(0)
        self.assertEqual(
            events,
            ["stream-stop", "mpd-play", "stream-stop", "mpd-play", "stream-stop", "mpd-play"],
        )

    def test_player_ui_restores_local_track_after_paused_stream(self):
        from capstan_player import audio_status
        from capstan_player_ui.app import PlayerWindow
        from capstan_player_ui.model import UIState
        from capstan_ui.nowplaying import NowPlaying

        paused_stream = stream_status.StreamStatus(
            present=True, active=True, service="tidal", service_label="TIDAL",
            state="paused", title="Old Stream Track", artist="Stream Artist",
        )
        local_np = NowPlaying(
            playing=True, status="Playing", title="Local Library Track",
            artist="Local Artist", album="Local Album",
        )
        fake_client = SimpleNamespace(
            np=local_np,
            file="Local Artist/Local Album/01.flac",
            live_position=lambda _a: 12.5,
            is_favorite=lambda _f: True,
            get_queue=lambda: {"current": 0, "tracks": [{"file": "Local Artist/Local Album/01.flac", "title": "Local Library Track"}]},
            album_tracks=lambda: {"tracks": [], "current": "Local Artist/Local Album/01.flac"},
        )
        app = PlayerWindow.__new__(PlayerWindow)
        app.st = UIState()
        app.st.nav.visible = True
        app.client = fake_client
        app._last_file = fake_client.file
        app._last_album_key = (local_np.artist, local_np.album)
        app._cover_update = lambda animate=False: None
        app._update_tick = lambda: None
        app._save_last_soon = lambda: None
        app._reveal_due = lambda first=False: False
        app._start_fade = lambda: None
        drawn: list[bool] = []
        app.da = SimpleNamespace(queue_draw=lambda: drawn.append(True))
        app.frames = SimpleNamespace(valid=lambda _k: True)

        # First overlay active stream (clears _last_file / _last_album_key)
        app._apply_active_stream(paused_stream)
        self.assertEqual(app.st.np.title, "Old Stream Track")
        self.assertTrue(app.st.stream.active)
        self.assertIsNone(app._last_file)

        # Now MPD plays the local library track while stream.json is still paused:
        # _sync_body must switch Player & Library mini-player back to the playing local track!
        with mock.patch.object(audio_status, "read", return_value=audio_status.AudioStatus()), \
             mock.patch.object(stream_status, "read", return_value=paused_stream), \
             mock.patch("capstan_player_ui.notes.load_bio", return_value={}), \
             mock.patch("capstan_player_ui.notes.load_album", return_value={}):
            app._sync_body(full=True)

        self.assertFalse(app.st.stream.active)
        self.assertEqual(app.st.np.title, "Local Library Track")
        self.assertTrue(app.st.np.playing)
        self.assertEqual(app.st.np.status, "Playing")
        self.assertEqual(app.st.file, fake_client.file)
        self.assertTrue(app.st.favorite)
        self.assertTrue(drawn)


if __name__ == "__main__":
    unittest.main()
