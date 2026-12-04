"""Streaming page (capstan-stream): DSEE setting over stream.sock, sign-in state,
hub row and scroll, and the top-zone swipe to quick settings.

A fake daemon listens on a temporary UNIX socket; nothing reaches a real
capstan-stream, capstan-sys or the shell. No test reads ~/.config/capstan-stream.
"""
from __future__ import annotations

import builtins
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(ROOT / "tests"))

from capstan_settings import layout as L  # noqa: E402
from capstan_settings import stream as S  # noqa: E402
from capstan_settings.state_stream import DSEE_ACTIVE, DSEE_DETAIL  # noqa: E402
from testsupport.settings import Jobs, state  # noqa: E402

OLD_DAEMON_ERROR = {"ok": False, "status": {"active": False}, "error": "invalid request: unknown variant `get_settings`"}
SERVICES_OK = {"ok": True, "services_rev": 3, "services": {
    "tidal": {"signed_in": True, "offline": False, "error": None, "token": "SECRET-TOKEN"},
    "qobuz": {"signed_in": False, "offline": False, "error": "config"},
}}


class FakeDaemon:
    """capstan-stream's stream.sock: one JSON line in, one out (or nothing: silent)."""

    def __init__(self, mode: str = "new") -> None:
        self.mode = mode
        self.dsee = False
        self.rev = 1
        self.requests: list[dict] = []
        self.raw: list[bytes] = []
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.sock = str(self.dir / "stream.sock")
        self.status = str(self.dir / "stream.json")
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(self.sock)
        self._srv.listen(8)
        self._stop = False
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()
        self.write_status()

    def write_status(self, **kw) -> None:
        data = {"active": False, "pid": os.getpid(), "services_rev": 3, "settings_rev": self.rev,
                "dsee_active": False}
        data.update(kw)
        Path(self.status).write_text(json.dumps(data))

    def _reply(self, req: dict):
        cmd = req.get("cmd")
        if cmd == "services":
            return SERVICES_OK
        if cmd in ("get_settings", "set_settings"):
            if self.mode == "old":
                return OLD_DAEMON_ERROR
            if cmd == "set_settings":
                if self.mode == "refuse":
                    return {"ok": False, "status": {}, "error": "settings not saved: read-only"}
                if isinstance(req.get("dsee"), bool) and req["dsee"] != self.dsee:
                    self.dsee = req["dsee"]
                    self.rev += 1
            return {"ok": True, "settings": {"dsee": self.dsee}, "settings_rev": self.rev}
        return {"ok": False, "error": "invalid request"}

    def _serve(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while b"\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                if not buf:
                    continue
                self.raw.append(buf)
                req = json.loads(buf.split(b"\n", 1)[0])
                self.requests.append(req)
                if self.mode == "silent":
                    time.sleep(1.0)
                    continue
                conn.sendall((json.dumps(self._reply(req)) + "\n").encode())

    def cmds(self) -> list[str]:
        return [r.get("cmd") for r in self.requests]

    def close(self) -> None:
        self._stop = True
        self._srv.close()
        self.tmp.cleanup()


def stream_state(d: FakeDaemon, **kw):
    st = state(**kw)
    st.stream_sock, st.stream_status_path = d.sock, d.status
    return st


def run(st) -> None:
    st.spawn.run_all()
    st.writes.spawn.run_all() if isinstance(st.writes.spawn, Jobs) else None


class IpcTests(unittest.TestCase):
    def tearDown(self) -> None:
        if getattr(self, "d", None) is not None:
            self.d.close()

    def test_get_settings_from_a_new_daemon(self):
        self.d = FakeDaemon()
        rep = S.get_settings(sock=self.d.sock)
        self.assertEqual((rep.known, rep.dsee, rep.rev, rep.reason), (True, False, 1, S.REASON_OK))
        self.assertEqual(self.d.requests, [{"cmd": "get_settings"}])

    def test_old_daemon_is_unsupported_not_known(self):
        self.d = FakeDaemon("old")
        rep = S.get_settings(sock=self.d.sock)
        self.assertFalse(rep.known)
        self.assertEqual(rep.reason, S.REASON_UNSUPPORTED)

    def test_silent_daemon_times_out_within_the_deadline(self):
        self.d = FakeDaemon("silent")
        t0 = time.monotonic()
        rep = S.get_settings(sock=self.d.sock, timeout=0.2)
        self.assertLess(time.monotonic() - t0, 0.6)
        self.assertEqual(rep.reason, S.REASON_TIMEOUT)
        self.assertFalse(rep.known)

    def test_no_daemon_is_down(self):
        with tempfile.TemporaryDirectory() as td:
            rep = S.get_settings(sock=os.path.join(td, "stream.sock"))
        self.assertEqual(rep.reason, S.REASON_DOWN)

    def test_set_settings_and_a_refused_change(self):
        self.d = FakeDaemon()
        rep = S.set_settings(dsee=True, sock=self.d.sock)
        self.assertEqual((rep.known, rep.dsee, rep.rev), (True, True, 2))
        self.assertEqual(self.d.requests[-1], {"cmd": "set_settings", "dsee": True})
        self.d.mode = "refuse"
        rep = S.set_settings(dsee=False, sock=self.d.sock)
        self.assertFalse(rep.known)
        self.assertTrue(self.d.dsee)   # nothing changed on the daemon

    def test_services_keep_booleans_and_fixed_codes_only(self):
        rep = S.parse_services_reply(SERVICES_OK)
        self.assertTrue(rep.known)
        self.assertEqual(rep.signed_in, ("tidal",))
        self.assertEqual(rep.get("qobuz").error, "config")
        self.assertNotIn("SECRET", repr(rep))
        weird = S.parse_services_reply({"ok": True, "services": {"tidal": {"signed_in": True, "error": "boom: x"}}})
        self.assertEqual(weird.get("tidal").error, "")

    def test_status_revs_and_a_dead_pid(self):
        self.d = FakeDaemon()
        self.d.write_status(active=True, dsee_active=True, settings_rev=7)
        info = S.read_status(self.d.status)
        self.assertEqual((info.present, info.settings_rev, info.dsee_active), (True, 7, True))
        self.d.write_status(active=True, dsee_active=True, pid=2 ** 22 + 12345)
        info = S.read_status(self.d.status)
        self.assertFalse(info.present)
        self.assertFalse(info.dsee_active)


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.d = FakeDaemon()

    def tearDown(self) -> None:
        self.d.close()

    def ids(self, st) -> list[str]:  # noqa: ANN001
        return [r.id for r in st.rows("streaming")]

    def test_refresh_never_touches_the_socket_on_the_calling_thread(self):
        st = stream_state(self.d)
        st.refresh_stream(force=True)
        self.assertEqual(self.d.requests, [])          # queued for the worker only
        self.assertNotIn("stream-dsee", self.ids(st))
        run(st)
        # 0.8.0-3 answers account with ok:false: the services call, as before.
        self.assertEqual(sorted(self.d.cmds()), ["account", "get_settings", "services"])
        self.assertIn("stream-dsee", self.ids(st))

    def test_old_daemon_hides_the_dsee_toggle(self):
        self.d.mode = "old"
        st = stream_state(self.d)
        st.refresh_stream(force=True)
        run(st)
        ids = self.ids(st)
        self.assertNotIn("stream-dsee", ids)
        self.assertNotIn("s-stream-sound", ids)
        self.assertIn("stream-tidal", ids)             # the accounts still show
        st.toggle_stream_dsee()
        self.assertEqual(st.writes.pending, {})
        self.assertNotIn("set_settings", self.d.cmds())

    def test_daemon_down_shows_a_note_and_no_toggle(self):
        st = state()
        with tempfile.TemporaryDirectory() as td:
            st.stream_sock, st.stream_status_path = os.path.join(td, "stream.sock"), os.path.join(td, "stream.json")
            st.refresh_stream(force=True)
            st.spawn.run_all()
        rows = st.rows("streaming")
        self.assertEqual([r.id for r in rows], ["stream-state"])
        self.assertEqual(rows[0].label, "streaming is not running")

    def test_settings_are_asked_again_only_when_the_revision_moves(self):
        st = stream_state(self.d)
        st.refresh_stream(force=True)
        run(st)
        st.refresh_stream()
        run(st)
        self.assertEqual(self.d.cmds().count("get_settings"), 1)
        self.assertEqual(self.d.cmds().count("services"), 1)
        self.d.dsee, self.d.rev = True, 2                # changed elsewhere (CLI)
        self.d.write_status(settings_rev=2)
        st.refresh_stream()
        run(st)
        self.assertEqual(self.d.cmds().count("get_settings"), 2)
        self.assertTrue(st.stream_view()["dsee"])

    def test_toggle_is_optimistic_and_set_off_the_ui_thread(self):
        st = stream_state(self.d)
        st.writes.spawn = Jobs()
        st.refresh_stream(force=True)
        run(st)
        self.assertEqual(st.handle_hit("toggle:stream-dsee"), "redraw")
        self.assertTrue(st.stream_view()["dsee"])        # drawn at once
        self.assertNotIn("set_settings", self.d.cmds())   # not sent on the tap
        st.writes.spawn.run_all()
        self.assertEqual(self.d.requests[-1], {"cmd": "set_settings", "dsee": True})
        self.assertEqual(st.writes.pending, {})
        self.assertEqual((st.stream_settings.dsee, st.stream_settings.rev), (True, 2))

    def test_a_refused_change_rolls_back_with_a_note(self):
        st = stream_state(self.d)
        st.writes.spawn = Jobs()
        st.refresh_stream(force=True)
        run(st)
        self.d.mode = "refuse"
        st.toggle_stream_dsee()
        st.writes.spawn.run_all()
        self.assertFalse(st.stream_view()["dsee"])
        self.assertEqual(st.writes.note, "could not change DSEE Ultimate")

    def test_dsee_row_helper_line_and_active_indicator(self):
        self.d.dsee = True
        st = stream_state(self.d)
        st.refresh_stream(force=True)
        run(st)
        row = next(r for r in st.rows("streaming") if r.id == "stream-dsee")
        self.assertEqual(row.kind, "toggle")
        self.assertTrue(row.on)
        self.assertEqual(row.detail, DSEE_DETAIL)
        self.assertIn("44.1 and 48 kHz", row.detail)
        self.assertIn("next track", row.detail)
        self.assertEqual(row.status, "")                 # not streaming now
        self.d.write_status(active=True, dsee_active=True)
        st.refresh_stream()
        run(st)
        row = next(r for r in st.rows("streaming") if r.id == "stream-dsee")
        self.assertEqual(row.status, DSEE_ACTIVE)
        # The status sublabel never changes the 100 px band, and hit rows match drawn rows.
        box = next(b for r, b in L.row_boxes(st.rows("streaming")) if r.id == "stream-dsee")
        self.assertEqual(L.usb_switch_band_h(row), float(L.row_h()))
        self.assertGreaterEqual(box[3], L.row_h())

    def test_service_status_texts(self):
        st = stream_state(self.d)
        st.refresh_stream(force=True)
        run(st)
        rows = {r.id: r.label for r in st.rows("streaming")}
        self.assertEqual(rows["stream-tidal"], "signed in")
        self.assertEqual(rows["stream-qobuz"], "not set up")

    def test_never_reads_the_capstan_stream_config_directory(self):
        opened: list[str] = []
        real_open = builtins.open

        def spy(file, *a, **k):  # noqa: ANN001
            opened.append(str(file))
            return real_open(file, *a, **k)

        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home, ".config", "capstan-stream")
            cfg.mkdir(parents=True)
            (cfg / "tidal-session.json").write_text('{"access_token": "SECRET"}')
            with mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": str(Path(home, ".config"))}), \
                    mock.patch("builtins.open", spy), mock.patch("io.open", spy):
                st = stream_state(self.d)
                st.writes.spawn = Jobs()
                st.refresh_stream(force=True)
                run(st)
                st.toggle_stream_dsee()
                st.writes.spawn.run_all()
        self.assertTrue(opened)                           # the spy saw stream.json
        self.assertFalse([p for p in opened if ".config" in p], opened)
        for mod in ("stream.py", "state_stream.py"):
            src = (ROOT / "capstan-settings" / "capstan_settings" / mod).read_text()
            self.assertNotIn(".config", src.replace("sign-in directory", ""))


@contextmanager
def shipped(root: Path):
    """Draw with a shipped theme tree (copied, so nothing writes into it)."""
    import shutil

    from capstan_ui import style, theme

    td = tempfile.TemporaryDirectory()
    dst = Path(td.name) / root.name
    shutil.copytree(root, dst, symlinks=True)
    old = os.environ.get("CAPSTAN_THEME_DIR")
    os.environ["CAPSTAN_THEME_DIR"] = str(dst)
    try:
        th = theme.reload(dst)
        theme.register_fonts(th)
        style.retheme(th)
        yield th
    finally:
        if old is None:
            os.environ.pop("CAPSTAN_THEME_DIR", None)
        else:
            os.environ["CAPSTAN_THEME_DIR"] = old
        style.retheme(theme.reload())
        td.cleanup()


class HubTests(unittest.TestCase):
    def _st(self, available: bool = True, signed=("tidal",)):  # noqa: ANN001
        st = state()
        services = S.ServicesReport(known=True, reason=S.REASON_OK, services=tuple(
            (k, S.ServiceState(signed_in=k in signed)) for k, _ in S.SERVICES))
        st.apply_stream(S.StreamInfo(present=available, pid=1), services if available else None,
                        None, available=available)
        return st

    def test_streaming_row_sits_after_sound(self):
        ids = [r.id for r in self._st().rows("hub")]
        self.assertEqual(ids[:2], ["sound", "streaming"])
        row = self._st(signed=("tidal", "qobuz")).rows("hub")[1]
        self.assertEqual((row.value, row.target), ("TIDAL  \u00b7  Qobuz", "streaming"))
        self.assertEqual(self._st(signed=()).rows("hub")[1].value, "not signed in")

    def test_no_streaming_row_without_capstan_stream(self):
        self.assertNotIn("streaming", [r.id for r in self._st(available=False).rows("hub")])

    def test_hub_scrolls_and_keeps_storage(self):
        from testsupport.paths import shipped_theme

        root = shipped_theme("modern")
        if root is None or not (root / "theme.toml").is_file():
            self.skipTest("modern theme not on this box")
        with shipped(root), mock.patch("capstan_ui.device.has_any_radio", return_value=True):
            st = self._st()
            st.usb_data_available = st.usb_dac_available = True
            rows = st.rows("hub")
            ids = [r.id for r in rows]
            self.assertIn("storage", ids)
            self.assertIn("about", ids)
            # Modern's 100 px rows no longer fit: the hub scrolls instead of dropping a row.
            self.assertGreater(L.max_scroll(rows), 0.0)


class SettingsUsesTheCoreSwipeTests(unittest.TestCase):
    """The top-zone swipe is capstan_ui's now (tests/test_core_shadepull.py): Settings has no copy."""

    def _win(self, page: str):
        from capstan_settings import app as sapp
        from capstan_ui.scroll import RubberDrag

        win = sapp.SettingsWindow.__new__(sapp.SettingsWindow)
        st = state()
        services = S.ServicesReport(known=True, reason=S.REASON_OK, services=(
            ("tidal", S.ServiceState(signed_in=True)), ("qobuz", S.ServiceState())))
        st.apply_stream(S.StreamInfo(present=True, pid=1), services,
                        S.SettingsReport(known=True, dsee=False, rev=1, reason=S.REASON_OK), available=True)
        st.open_view(page)
        st.flash = None
        win.st = st
        win.scale = 1.0
        win.da = SimpleNamespace(queue_draw=lambda: None, queue_draw_area=lambda *a: None)
        win._pressed = False
        win._drag_from = win._drag_last = None
        win._edge_drag = win._help_drag = win._page_drag = False
        win._rail_drag = win._carousel_drag = False
        win._slider_row = None
        win._press_rid = win._press_rect = None
        win._rubber = RubberDrag()
        win._spring_id = 0
        return win

    @staticmethod
    def ev(x: float, y: float):  # noqa: ANN205
        return SimpleNamespace(x=x, y=y)

    def test_the_settings_copy_is_gone(self):
        import importlib.util

        self.assertIsNone(importlib.util.find_spec("capstan_settings.shadepull"))
        src = (Path(__file__).resolve().parents[1] / "capstan-settings" / "capstan_settings" / "app.py").read_text()
        self.assertNotIn("shadepull", src)
        self.assertNotIn("_shade", src)
        self.assertIsNotNone(importlib.util.find_spec("capstan_ui.shadepull"))

    def test_the_window_has_no_shade_state(self):
        win = self._win("streaming")
        self.assertFalse(hasattr(win, "_shade"))

    def test_body_drag_still_scrolls(self):
        win = self._win("streaming")
        win._press(self.ev(360, 500))
        for y in (520, 700, 900):
            win._motion(self.ev(360, y))
        self.assertNotEqual(win.st.page_overscroll, 0.0)  # the list follows the finger

    def test_back_chevron_tap_in_the_zone_still_goes_back(self):
        win = self._win("streaming")
        st = win.st
        rect = next(r for hid, r in L.page_hits(st.page, st.rows(), st.themes, back=True,
                                                 help_open=False, scroll=0.0, state=st) if hid == "back")
        x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        win._press(self.ev(x, y))
        win._release(self.ev(x, y))
        self.assertEqual(st.page, "hub")


if __name__ == "__main__":
    unittest.main()
