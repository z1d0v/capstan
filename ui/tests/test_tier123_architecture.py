"""Unit tests covering Tier 1/2/3 architectural fixes and shared primitives."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from capstan_player import stream_status
from capstan_player_ui import sheetctl
from capstan_ui import artcache, filewatch, nowplaying, qrcode, theme
from capstan_widgets import data as WData

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class SharedPrimitivesTests(unittest.TestCase):
    def test_capstan_common_atomic_write_and_unix_json_rpc(self):
        mod = _load_script(REPO_ROOT / "packages/capstan-base/capstan_common.py", "capstan_common_test")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "state.json"
            mod.atomic_write(p, '{"ok":true}\n', mode=0o640)
            self.assertEqual(p.read_text(encoding="utf-8"), '{"ok":true}\n')
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o640)

            sp = Path(td) / "rpc.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sp))
            srv.listen(1)

            def serve():
                conn, _ = srv.accept()
                with conn:
                    req = json.loads(conn.recv(4096).decode("utf-8"))
                    conn.sendall((json.dumps({"ok": True, "echo": req["cmd"]}) + "\n").encode("utf-8"))
                srv.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            rep = mod.unix_json_rpc(sp, {"cmd": "ping"}, timeout=2.0)
            t.join(timeout=2.0)
            self.assertEqual(rep, {"ok": True, "echo": "ping"})

    def test_nowplaying_canonical_in_capstan_ui_and_reexported(self):
        self.assertIs(WData.NowPlaying, nowplaying.NowPlaying)
        st = stream_status.StreamStatus(active=True, service="tidal", state="playing", title="Track")
        np = st.to_now_playing()
        self.assertIsInstance(np, nowplaying.NowPlaying)
        self.assertTrue(np.playing)

    def test_artcache_zero_stat_on_immutable_and_stat_on_stream_cover(self):
        self.assertEqual(artcache.art_cache_key("/cache/abc123-640.png", 128), ("/cache/abc123-640.png", 128))
        with tempfile.TemporaryDirectory() as td:
            sc = Path(td) / "stream-cover.jpg"
            sc.write_bytes(b"img-v1")
            k1 = artcache.art_cache_key(str(sc), 128)
            self.assertEqual(len(k1), 4)
            time.sleep(0.01)
            sc.write_bytes(b"img-v2-longer")
            k2 = artcache.art_cache_key(str(sc), 128)
            self.assertNotEqual(k1, k2)

        c = artcache.ArtCache(maxsize=2)
        c.put(("a", 1), "A")
        c.put(("b", 1), "B")
        hit, val = c.get(("a", 1))
        self.assertTrue(hit)
        self.assertEqual(val, "A")
        c.put(("c", 1), "C")
        self.assertEqual(c.get(("b", 1)), (False, None))
        self.assertEqual(c.get(("a", 1)), (True, "A"))

    def test_qrcode_encode_is_lru_cached(self):
        qrcode.encode_qr.cache_clear()
        m1 = qrcode.encode_qr("https://link.tidal.com/CACHE")
        m2 = qrcode.encode_qr("https://link.tidal.com/CACHE")
        self.assertIsNotNone(m1)
        self.assertIs(m1, m2)
        self.assertGreaterEqual(qrcode.encode_qr.cache_info().hits, 1)

    def test_filewatcher_upgrades_from_missing_dir(self):
        class FakeChild:
            def __init__(self, name: str):
                self._name = name

            def get_basename(self) -> str:
                return self._name

        class FakeMonitor:
            def __init__(self, path: str):
                self.path = path
                self.cb = None
                self.cancelled = False

            def connect(self, sig: str, cb):
                self.cb = cb

            def cancel(self):
                self.cancelled = True

        monitors: list[FakeMonitor] = []

        class FakeGio:
            class FileMonitorFlags:
                NONE = 0
                WATCH_MOVES = 1

            class File:
                @staticmethod
                def new_for_path(p: str):
                    class _F:
                        def monitor_directory(self, _flags, _cancellable):
                            m = FakeMonitor(p)
                            monitors.append(m)
                            return m
                    return _F()

        with tempfile.TemporaryDirectory() as td:
            target_dir = Path(td) / "capstan-stream"
            events: list[str] = []
            w = filewatch.DirFileWatcher(
                target_dir,
                ("stream.json",),
                lambda: events.append("change"),
                gio=FakeGio,
                on_dir_appeared=lambda: events.append("appeared"),
            )
            self.assertTrue(w.start())
            self.assertEqual(len(monitors), 1)
            self.assertEqual(monitors[0].path, td)

            # Simulate directory creation
            target_dir.mkdir()
            monitors[0].cb(monitors[0], FakeChild("capstan-stream"), None, 0)
            self.assertTrue(monitors[0].cancelled)
            self.assertEqual(len(monitors), 2)
            self.assertEqual(monitors[1].path, str(target_dir))
            self.assertEqual(events, ["appeared"])

            # Simulate stream.json update
            monitors[1].cb(monitors[1], FakeChild("stream.json"), None, 0)
            self.assertEqual(events, ["appeared", "change"])
            w.cancel()
            self.assertTrue(monitors[1].cancelled)


class RegressionFixTests(unittest.TestCase):
    def test_sheet_advance_hides_before_restoring_opaque_on_home_commit(self):
        events: list[str] = []

        class DummySheetCtl(sheetctl.SheetControls):
            def __init__(self):
                self.on_close = lambda: events.append("on_close")
                self._sheet_init()
                self.on_sheet_state = lambda k, active: events.append(f"state:{k}:{active}")
                self._sheet_on = True
                self._sheet_kind = "home"
                self._sheet_forward = True
                self._sheet_front = object()
                self._sheet_back = None
                self._sheet_snap = None
                self._sheet_result = "home"
                self.sheet = SimpleNamespace(
                    settling=True,
                    active=False,
                    target=1,
                    advance=lambda _t=None: None,
                )

        ctl = DummySheetCtl()
        self.assertTrue(ctl.sheet_advance(1.0))
        self.assertEqual(events, ["on_close", "state:home:False"])

    def test_audio_route_notify_dsd_policy_uses_socket_first(self):
        mod = _load_script(REPO_ROOT / "packages/capstan-audio/capstan-audio-route", "capstan_audio_route_sock_test")
        with mock.patch.object(mod, "sys_sock_request", return_value={"ok": True}) as sock_req, \
             mock.patch.object(mod.subprocess, "run") as sub_run:
            mod.notify_dsd_policy()
        sock_req.assert_called_once_with({"cmd": "dsp", "op": "dsd-apply"}, timeout=5.0)
        sub_run.assert_not_called()

    def test_capstan_input_is_locked_caches_failures_and_save_osd_seq_skips_fsync(self):
        mod = _load_script(REPO_ROOT / "packages/capstan-input/capstan-input", "capstan_input_cache_test")
        client = mod.ShellClient()
        with mock.patch.object(mod, "_session_dbus", return_value=(1, "", "no shell")) as dbus_call:
            self.assertFalse(client.is_locked())
            self.assertFalse(client.is_locked())
            self.assertEqual(dbus_call.call_count, 1)

        with tempfile.TemporaryDirectory() as td:
            seq_file = str(Path(td) / "osd.seq")
            with mock.patch.object(mod, "OSD_SEQ_FILE", seq_file), \
                 mock.patch.object(mod.os, "fsync") as fsync_mock:
                mod.save_osd_seq(42)
            fsync_mock.assert_not_called()
            self.assertEqual(Path(seq_file).read_text(encoding="utf-8").strip(), "42")

    def test_bt_codec_avrcp_forwards_to_active_stream(self):
        mod = _load_script(REPO_ROOT / "packages/capstan-bluealsa/capstan-bt-codec", "capstan_bt_codec_stream_test")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "stream.json").write_text(json.dumps({"active": True, "state": "playing", "pid": os.getpid()}))
            sp = d / "stream.sock"
            got: list[dict] = []
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sp))
            srv.listen(1)

            def serve():
                conn, _ = srv.accept()
                with conn:
                    got.append(json.loads(conn.recv(4096).decode("utf-8")))
                    conn.sendall(b'{"ok":true}\n')
                srv.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            res = mod.stream_remote("toggle", status_glob=str(d / "stream.json"))
            t.join(timeout=2.0)
            self.assertEqual(res, "stream:pause")
            self.assertEqual(got, [{"cmd": "pause"}])

    def test_theme_own_layer_count_ignores_explicit_modern_inherit(self):
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td) / "minimal-custom"
            tdir.mkdir()
            (tdir / "theme.toml").write_text(
                '[theme]\nid = "minimal-custom"\nname = "Minimal Custom"\ninherits = "modern"\n',
                encoding="utf-8",
            )
            (tdir / "colors.toml").write_text(
                '[colors]\nbackground = "#102030"\nforeground = "#F0F4F8"\naccent = "#40C0FF"\n',
                encoding="utf-8",
            )
            th = theme.load_theme(tdir)
            self.assertEqual(th._own_layer_count, 1)


if __name__ == "__main__":
    unittest.main()
