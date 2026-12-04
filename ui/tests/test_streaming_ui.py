"""Tests for optional capstan-stream integration & gold service badge in capstan-player."""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-shell", "capstan-player", "capstan-widgets"):
    p = str(ROOT / pkg)
    if p not in sys.path:
        sys.path.insert(0, p)

from capstan_player import stream_status
from capstan_player_ui import render as R
from capstan_player_ui.model import UIState, player_rows
from capstan_widgets.data import NowPlaying


class TestStreamStatus(unittest.TestCase):
    def test_missing_and_malformed_return_inactive(self):
        with tempfile.TemporaryDirectory() as td:
            st = stream_status.read(Path(td) / "missing.json")
            self.assertFalse(st.present)
            self.assertFalse(st.active)
            self.assertEqual(st.service_label, "")

            bad = Path(td) / "bad.json"
            bad.write_text("{not-json", encoding="utf-8")
            st2 = stream_status.read(bad)
            self.assertFalse(st2.active)

    def test_active_tidal_parses_and_converts_to_now_playing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "stream.json"
            p.write_text(
                json.dumps({
                    "active": True,
                    "service": "tidal",
                    "service_label": "TIDAL",
                    "state": "playing",
                    "track_id": "55391790",
                    "title": "Time",
                    "artist": "Pink Floyd",
                    "album": "The Dark Side of the Moon",
                    "cover_path": "/run/user/1000/capstan-stream/stream-cover.jpg",
                    "codec": "FLAC",
                    "quality": "FLAC_HIRES",
                    "sample_rate": 96000,
                    "bits": 24,
                    "channels": 2,
                    "elapsed_s": 42.5,
                    "duration_s": 423.0,
                    "queue_index": 0,
                    "queue_len": 10,
                    "pid": os.getpid(),
                }),
                encoding="utf-8",
            )
            st = stream_status.read(p)
            self.assertTrue(st.present)
            self.assertTrue(st.active)
            self.assertTrue(st.is_playing)
            self.assertEqual(st.service_label, "TIDAL")
            self.assertEqual(st.sample_rate, 96000)
            self.assertEqual(st.bits, 24)

            np = st.to_now_playing()
            self.assertEqual(np.status, "Playing")
            self.assertEqual(np.title, "Time")
            self.assertEqual(np.artist, "Pink Floyd")
            self.assertEqual(np.format, "FLAC")
            self.assertEqual(np.sample_rate, 96000)
            self.assertEqual(np.bit_depth, 24)
            self.assertEqual(np.art_url, "file:///run/user/1000/capstan-stream/stream-cover.jpg")

    def test_send_command_roundtrip_unix_socket(self):
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "stream.sock"
            seen: list[dict] = []
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sp))
            srv.listen(1)

            def serve():
                conn, _ = srv.accept()
                with conn:
                    line = conn.recv(4096).decode("utf-8").strip()
                    seen.append(json.loads(line))
                    conn.sendall(b'{"ok":true,"status":{"active":true}}\n')
                srv.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            rep = stream_status.send_command("pause", sock=sp)
            t.join(timeout=2)
            self.assertTrue(rep.get("ok"))
            self.assertEqual(seen, [{"cmd": "pause"}])


class TestStreamBoundaries(unittest.TestCase):
    """capstan-stream is optional: stale, unknown or absent status must leave the local player alone."""

    def _write(self, td, **kw):
        base = {"active": True, "service": "tidal", "service_label": "TIDAL", "state": "playing", "pid": os.getpid()}
        base.update(kw)
        p = Path(td) / "stream.json"
        p.write_text(json.dumps(base), encoding="utf-8")
        return p

    def test_dead_pid_is_inactive(self):
        import subprocess
        child = subprocess.Popen(["true"])
        child.wait()
        with tempfile.TemporaryDirectory() as td:
            self.assertFalse(stream_status.read(self._write(td, pid=child.pid)).active)
            self.assertFalse(stream_status.read(self._write(td, pid=None)).active)

    def test_spotify_or_unknown_service_gets_no_badge(self):
        with tempfile.TemporaryDirectory() as td:
            st = stream_status.read(self._write(td, service="spotify", service_label="SPOTIFY"))
            self.assertFalse(st.active)
            self.assertEqual(st.service_label, "")
            st2 = stream_status.read(self._write(td, service="qobuz", service_label="whatever"))
            self.assertTrue(st2.active)
            self.assertEqual(st2.service_label, "QOBUZ")

    def test_default_paths_are_capstan_streams_own_dir(self):
        old = os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = "/run/user/1000"
        try:
            self.assertEqual(stream_status.status_path(), Path("/run/user/1000/capstan-stream/stream.json"))
            self.assertEqual(stream_status.socket_path(), Path("/run/user/1000/capstan-stream/stream.sock"))
        finally:
            if old is None:
                os.environ.pop("XDG_RUNTIME_DIR", None)
            else:
                os.environ["XDG_RUNTIME_DIR"] = old

    def test_hardware_key_resume_respects_audio_gate(self):
        """Ported from capstan-deck 73a714d: a key press never resumes a stream while the audio route blocks play."""
        from types import SimpleNamespace
        from unittest import mock

        from capstan_player import service

        sent: list[str] = []
        paused = stream_status.StreamStatus(present=True, active=True, service="tidal", state="paused")
        playing = stream_status.StreamStatus(present=True, active=True, service="tidal", state="playing")
        blocked = SimpleNamespace(can_play=False, play_block_message="Headphones unplugged", message="")
        open_gate = SimpleNamespace(can_play=True, play_block_message="", message="")

        def run(key, st, gate):
            with mock.patch.object(stream_status, "read", return_value=st), \
                    mock.patch.object(stream_status, "send_command", side_effect=lambda c, **_: sent.append(c) or {"ok": True}), \
                    mock.patch.object(service.audio_status, "read", return_value=gate):
                return service.PlayerRuntime._stream_transport(object(), key, "key")

        self.assertTrue(run("toggle", paused, blocked))
        self.assertTrue(run("play", paused, blocked))
        self.assertEqual(sent, [])
        self.assertTrue(run("toggle", paused, open_gate))
        self.assertTrue(run("play", playing, open_gate))
        self.assertTrue(run("toggle", playing, blocked))
        self.assertTrue(run("next", playing, blocked))
        self.assertEqual(sent, ["resume", "pause", "next"])

    def test_send_command_without_daemon_is_harmless(self):
        rep = stream_status.send_command("pause", sock="/nonexistent/capstan-stream/stream.sock")
        self.assertFalse(rep["ok"])


class TestGoldServiceBadgeRender(unittest.TestCase):
    def test_local_player_rows_unchanged_when_stream_inactive(self):
        np = NowPlaying(
            status="Playing",
            title="Time",
            artist="Pink Floyd",
            album="The Dark Side of the Moon",
            format="FLAC",
            sample_rate=96000,
            bit_depth=24,
        )
        rows = player_rows(np, stream=stream_status.StreamStatus())
        keys = [k for k, _ in rows]
        self.assertNotIn("source", keys)

    def test_streaming_adds_gold_source_row_and_renders_both_layouts(self):
        st_stream = stream_status.StreamStatus(
            present=True,
            active=True,
            service="tidal",
            service_label="TIDAL",
            state="playing",
            title="Time",
            artist="Pink Floyd",
            album="The Dark Side of the Moon",
            codec="FLAC",
            sample_rate=96000,
            bits=24,
            duration_s=423.0,
            elapsed_s=12.0,
        )
        st = UIState(np=st_stream.to_now_playing(), stream=st_stream)
        self.assertEqual(st.stream_label, "TIDAL")

        rows = player_rows(st.np, stream=st.stream)
        self.assertEqual(dict(rows)["source"], "TIDAL")

        # Render both rows and stage layouts onto real Cairo surfaces (verifies no crash/ellipsis)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
        cr = cairo.Context(surf)
        R._rows(cr, st)
        R._stage_info(cr, st)


if __name__ == "__main__":
    unittest.main()
