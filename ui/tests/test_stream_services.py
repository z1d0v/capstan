"""the home asks capstan-stream's daemon which services are signed in.

The UI must never open, stat or list ~/.config/capstan-stream (the services'
tokens). These tests run a fake daemon on a Unix socket for every state, the
daemon being down / slow / older, and two regression guards: a runtime
tripwire on every file-system entry point and a static (AST) check of the UI
packages.
"""
from __future__ import annotations

import ast
import builtins
import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for pkg in ("capstan-ui", "capstan-shell", "capstan-player", "capstan-widgets"):
    p = str(ROOT / pkg)
    if p not in sys.path:
        sys.path.insert(0, p)

from capstan_player import stream_status
from capstan_widgets import app as A
from capstan_widgets import sources as S

SECRET = "fake-sentinel-never-surface"


class FakeDaemon:
    """One-line JSON request -> scripted reply on a Unix socket (like capstan-stream's stream.sock)."""

    def __init__(self, path: Path, reply=None, delay: float = 0.0, raw: bytes | None = None,
                 close_silently: bool = False) -> None:
        self.path, self.reply, self.delay, self.raw, self.close_silently = path, reply, delay, raw, close_silently
        self.requests: list[bytes] = []
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(str(path))
        self._srv.listen(4)
        self._srv.settimeout(0.1)
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except (TimeoutError, OSError):
                continue
            with conn:
                conn.settimeout(2)
                buf = b""
                try:
                    while b"\n" not in buf:
                        chunk = conn.recv(1024)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    continue
                self.requests.append(buf)
                if self.delay:
                    self._stop.wait(self.delay)
                if self.close_silently:
                    continue
                out = self.raw if self.raw is not None else (json.dumps(self.reply) + "\n").encode()
                with contextlib.suppress(OSError):
                    conn.sendall(out)

    def close(self) -> None:
        self._stop.set()
        self._t.join(2)
        self._srv.close()


def services_reply(tidal=None, qobuz=None, **extra):
    svc = {}
    if tidal is not None:
        svc["tidal"] = tidal
    if qobuz is not None:
        svc["qobuz"] = qobuz
    return {"ok": True, "services": svc, **extra}


class _SockDir(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.dir = Path(self._td.name)
        self.sock = self.dir / "stream.sock"
        self.daemons: list[FakeDaemon] = []

    def tearDown(self) -> None:
        for d in self.daemons:
            d.close()
        self._td.cleanup()

    def daemon(self, **kw) -> FakeDaemon:
        d = FakeDaemon(self.sock, **kw)
        self.daemons.append(d)
        return d


class QueryServicesTests(_SockDir):
    def test_request_is_the_documented_line(self):
        d = self.daemon(reply=services_reply())
        S.query_services(self.sock)
        self.assertEqual(d.requests, [b'{"cmd": "services"}\n'])
        self.assertEqual(json.loads(d.requests[0]), {"cmd": "services"})

    def test_each_state(self):
        on = {"signed_in": True, "offline": False, "error": None}
        off = {"signed_in": True, "offline": True, "error": "network"}
        out = {"signed_in": False, "offline": False, "error": None}
        cases = [
            (services_reply(tidal=on, qobuz=on), ("tidal", "qobuz"), ()),
            (services_reply(tidal=out, qobuz=on), ("qobuz",), ()),
            (services_reply(tidal=on, qobuz=out), ("tidal",), ()),
            (services_reply(tidal=off, qobuz=on), ("tidal", "qobuz"), ("tidal",)),
            (services_reply(tidal=off, qobuz=off), ("tidal", "qobuz"), ("tidal", "qobuz")),
            (services_reply(tidal=out, qobuz=out), (), ()),
            (services_reply(), (), ()),
            # offline without signed_in counts for nothing
            (services_reply(tidal={"signed_in": False, "offline": True}), (), ()),
        ]
        for reply, signed, offline in cases:
            with self.subTest(reply=reply):
                d = self.daemon(reply=reply)
                rep = S.query_services(self.sock)
                d.close()
                self.daemons.remove(d)
                self.sock.unlink()
                self.assertTrue(rep.known)
                self.assertEqual(rep.reason, S.REASON_OK)
                self.assertEqual(rep.signed_in, signed)
                self.assertEqual(rep.offline, offline)

    def test_only_strict_booleans_count(self):
        self.daemon(reply=services_reply(tidal={"signed_in": "yes"}, qobuz={"signed_in": 1}))
        self.assertEqual(S.query_services(self.sock).signed_in, ())

    def test_daemon_down_no_socket(self):
        t0 = time.monotonic()
        rep = S.query_services(self.dir / "missing.sock")
        self.assertLess(time.monotonic() - t0, 0.2)
        self.assertEqual((rep.known, rep.reason, rep.signed_in), (False, S.REASON_DOWN, ()))

    def test_daemon_down_stale_socket_file(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(self.sock))
        s.close()   # the file stays, nobody listens: ECONNREFUSED
        rep = S.query_services(self.sock)
        self.assertEqual((rep.known, rep.reason), (False, S.REASON_DOWN))

    def test_slow_daemon_times_out_within_the_deadline(self):
        self.daemon(reply=services_reply(tidal={"signed_in": True}), delay=1.5)
        t0 = time.monotonic()
        rep = S.query_services(self.sock, timeout=0.2)
        took = time.monotonic() - t0
        self.assertLess(took, 0.5)
        self.assertEqual((rep.known, rep.reason), (False, S.REASON_TIMEOUT))

    def test_default_deadline_is_short(self):
        self.assertLessEqual(S.SERVICES_TIMEOUT_S, 0.5)

    def test_older_daemon_without_the_call_is_unsupported(self):
        # capstan-stream 0.8.0-1's serde error for an unknown "cmd".
        self.daemon(reply={"ok": False, "status": {"active": False},
                           "error": "invalid request: unknown variant `services`"})
        rep = S.query_services(self.sock)
        self.assertEqual((rep.known, rep.reason), (False, S.REASON_UNSUPPORTED))

    def test_bad_replies(self):
        for raw in (b"not json\n", b"[1, 2]\n", b'{"ok": true}\n', b'{"ok": true, "services": []}\n',
                    b'{"ok": true, "services": {"tidal": {"signed_in": true}}}'):   # no newline, then EOF
            with self.subTest(raw=raw):
                d = self.daemon(raw=raw)
                rep = S.query_services(self.sock)
                d.close()
                self.daemons.remove(d)
                self.sock.unlink()
                self.assertFalse(rep.known)
                self.assertEqual(rep.reason, S.REASON_BAD_REPLY)

    def test_daemon_closes_without_reply(self):
        self.daemon(close_silently=True)
        rep = S.query_services(self.sock)
        self.assertFalse(rep.known)
        self.assertIn(rep.reason, (S.REASON_DOWN, S.REASON_BAD_REPLY))

    def test_oversized_reply_is_refused(self):
        self.daemon(raw=b'{"ok": true, "x": "' + b"a" * (S.SERVICES_MAX_REPLY + 10) + b'"}\n')
        self.assertEqual(S.query_services(self.sock).reason, S.REASON_BAD_REPLY)

    def test_secrets_in_a_reply_are_never_kept_or_logged(self):
        # A misbehaving daemon that leaks a token: the UI keeps booleans only and prints nothing of it.
        leak = services_reply(tidal={"signed_in": True, "access_token": SECRET, "error": SECRET},
                              qobuz={"signed_in": True, "user_auth_token": SECRET}, token=SECRET)
        self.daemon(reply=leak)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            rep = S.query_services(self.sock)
            svc = S.StreamServices(spawn=lambda fn: fn(), schedule=lambda fn: fn(),
                                   query=lambda: S.query_services(self.sock))
            svc.refresh()
        self.assertEqual(rep.signed_in, ("tidal", "qobuz"))
        self.assertNotIn(SECRET, repr(rep))
        self.assertNotIn(SECRET, repr(vars(svc)))
        self.assertNotIn(SECRET, err.getvalue())

    def test_failure_logs_the_reason_code_only(self):
        self.daemon(raw=f'{{"ok": false, "error": "{SECRET}"}}\n'.encode())
        err = io.StringIO()
        svc = S.StreamServices(spawn=lambda fn: fn(), schedule=lambda fn: fn(),
                               query=lambda: S.query_services(self.sock))
        with contextlib.redirect_stderr(err):
            svc.refresh()
            svc.refresh()   # same reason: logged once
        self.assertNotIn(SECRET, err.getvalue())
        self.assertEqual(err.getvalue().count("capstan-stream services unknown (unsupported)"), 1)

    def test_socket_path_is_the_runtime_dir_not_config(self):
        with tempfile.TemporaryDirectory() as run, \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run, "XDG_CONFIG_HOME": "/nonexistent-cfg"}):
            os.environ.pop("CAPSTAN_STREAM_RUN_DIR", None)
            os.environ.pop("CAPSTAN_STREAM_SOCK", None)
            self.assertEqual(S.stream_socket_path(), Path(run) / "capstan-stream" / "stream.sock")


class StreamServicesTests(unittest.TestCase):
    def _svc(self, answers, calls=None):
        it = iter(answers)
        return S.StreamServices(on_change=(lambda: calls.append(1)) if calls is not None else None,
                                query=lambda: next(it), spawn=lambda fn: fn(), schedule=lambda fn: fn())

    def test_unknown_until_answered(self):
        svc = self._svc([])
        self.assertEqual(svc.services, ())
        self.assertFalse(svc.offline)
        self.assertEqual(svc.report.reason, S.REASON_PENDING)

    def test_never_answered_daemon_means_no_row(self):
        svc = self._svc([S.ServicesReport(reason=S.REASON_DOWN)])
        svc.refresh()
        self.assertEqual(svc.services, ())
        self.assertFalse(svc.offline)

    def test_on_change_only_when_sets_change(self):
        calls: list[int] = []
        a = S.ServicesReport(known=True, signed_in=("qobuz",), reason=S.REASON_OK)
        svc = self._svc([a, a, S.ServicesReport(known=True, signed_in=("qobuz",), offline=("qobuz",),
                                                reason=S.REASON_OK)], calls)
        svc.refresh()
        svc.refresh()
        self.assertEqual(len(calls), 1)
        svc.refresh()
        self.assertEqual(len(calls), 2)
        self.assertTrue(svc.offline)

    def test_partial_offline_keeps_the_row_online(self):
        svc = self._svc([S.ServicesReport(known=True, signed_in=("tidal", "qobuz"), offline=("tidal",),
                                          reason=S.REASON_OK)])
        svc.refresh()
        self.assertFalse(svc.offline)

    def test_daemon_gone_after_an_answer_greys_the_last_set(self):
        calls: list[int] = []
        svc = self._svc([S.ServicesReport(known=True, signed_in=("tidal",), reason=S.REASON_OK),
                         S.ServicesReport(reason=S.REASON_TIMEOUT),
                         S.ServicesReport(known=True, signed_in=(), reason=S.REASON_OK)], calls)
        with contextlib.redirect_stderr(io.StringIO()):
            svc.refresh()
            self.assertEqual((svc.services, svc.offline), (("tidal",), False))
            svc.refresh()
            self.assertEqual((svc.services, svc.offline), (("tidal",), True))
            svc.refresh()
        self.assertEqual((svc.services, svc.offline), ((), False))
        self.assertEqual(len(calls), 3)

    def test_query_exception_is_unknown(self):
        def boom():
            raise RuntimeError(SECRET)

        err = io.StringIO()
        svc = S.StreamServices(query=boom, spawn=lambda fn: fn(), schedule=lambda fn: fn())
        with contextlib.redirect_stderr(err):
            svc.refresh()
        self.assertFalse(svc.report.known)
        self.assertNotIn(SECRET, err.getvalue())

    def test_refresh_never_blocks_the_caller(self):
        release = threading.Event()
        got: list = []

        def slow():
            release.wait(2)
            return S.ServicesReport(known=True, signed_in=("qobuz",), reason=S.REASON_OK)

        svc = S.StreamServices(query=slow, schedule=got.append)   # real worker thread
        t0 = time.monotonic()
        svc.refresh()
        svc.refresh()   # coalesced while the first runs
        self.assertLess(time.monotonic() - t0, 0.05)
        self.assertEqual(svc.services, ())
        release.set()
        deadline = time.monotonic() + 2
        while len(got) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(got), 2)   # one run + one coalesced rerun, not three
        for fn in got:
            fn()                        # the UI thread applies it
        self.assertEqual(svc.services, ("qobuz",))

    def test_answer_is_applied_through_schedule_only(self):
        pending: list = []
        svc = S.StreamServices(query=lambda: S.ServicesReport(known=True, signed_in=("tidal",), reason=S.REASON_OK),
                               spawn=lambda fn: fn(), schedule=pending.append)
        svc.refresh()
        self.assertEqual(svc.services, ())   # not applied off the UI thread
        pending.pop()()
        self.assertEqual(svc.services, ("tidal",))


class _Tile:
    def __init__(self) -> None:
        self.last = None

    def set_home(self, shown, src, line) -> None:
        self.last = src


class HomeModelTests(unittest.TestCase):
    def _model(self, answers, stream=None, online=True):
        self.queries = 0
        it = iter(answers)

        def q():
            self.queries += 1
            return next(it)

        svc = S.StreamServices(query=q, spawn=lambda fn: fn(), schedule=lambda fn: fn())
        self.stream = stream or stream_status.StreamStatus()
        self.online = online
        p1 = mock.patch.object(S, "read_stream", lambda: self.stream)
        p2 = mock.patch.object(S, "network_online", lambda radio=None: self.online)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        np_tile, src_tile = _Tile(), _Tile()
        kinds: list = []
        m = A.HomeModel(np_tile, src_tile, kinds.append, services=svc)
        return m, src_tile, kinds

    def test_streaming_row_follows_the_daemon(self):
        ok = S.ServicesReport(known=True, signed_in=("qobuz",), reason=S.REASON_OK)
        _m, tile, kinds = self._model([ok])
        self.assertEqual(self.queries, 1)
        self.assertEqual(kinds[-1], ("library", "streaming"))
        self.assertEqual(tile.last.services, ("qobuz",))
        self.assertFalse(tile.last.offline)

    def test_daemon_offline_greys_the_row(self):
        off = S.ServicesReport(known=True, signed_in=("qobuz",), offline=("qobuz",), reason=S.REASON_OK)
        _m, tile, _k = self._model([off])
        self.assertTrue(tile.last.offline)

    def test_no_wifi_greys_the_row(self):
        ok = S.ServicesReport(known=True, signed_in=("tidal",), reason=S.REASON_OK)
        _m, tile, _k = self._model([ok], online=False)
        self.assertTrue(tile.last.offline)

    def test_daemon_down_means_no_row(self):
        m, tile, _kinds = self._model([S.ServicesReport(reason=S.REASON_DOWN)])
        m.update()
        self.assertEqual(tile.last.row_kinds(), ("library",))

    def test_progress_ticks_do_not_requery(self):
        ok = S.ServicesReport(known=True, signed_in=("tidal",), reason=S.REASON_OK)
        st = stream_status.StreamStatus(present=True, pid=4242, services_rev=1)
        m, _t, _k = self._model([ok, ok, ok], stream=st)
        for _ in range(5):
            m.on_files()                          # stream.json rewritten (elapsed_s), same pid/rev
        self.assertEqual(self.queries, 1)
        self.stream = stream_status.StreamStatus(present=True, pid=4242, services_rev=2)
        m.on_files()                              # the daemon bumped services_rev
        self.assertEqual(self.queries, 2)
        self.stream = stream_status.StreamStatus(present=True, pid=5151, services_rev=0)
        m.on_files()                              # restarted daemon
        self.assertEqual(self.queries, 3)

    def test_no_probe_before_the_first_frame(self):
        svc = S.StreamServices(query=lambda: self.fail("queried before first frame"),
                               spawn=lambda fn: fn(), schedule=lambda fn: fn())
        with mock.patch.object(S, "read_stream", lambda: None), \
                mock.patch.object(S, "network_online", lambda radio=None: True):
            A.HomeModel(_Tile(), _Tile(), lambda k: None, services=svc, probe=False)

    def test_stream_status_carries_pid_and_services_rev(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "stream.json"
            p.write_text(json.dumps({"active": False, "pid": 77, "services_rev": 3}))
            st = stream_status.read(p)
        self.assertEqual((st.pid, st.services_rev), (77, 3))


class NeverTouchStreamConfigTests(_SockDir):
    """Regression: no UI code path opens, stats or lists ~/.config/capstan-stream."""

    def _tripwire(self, cfg: Path):
        hits: list[str] = []
        root = str(cfg)

        def bad(p) -> bool:
            try:
                s = os.fsdecode(p) if not isinstance(p, int) else ""
            except TypeError:
                s = str(p)
            s = os.path.abspath(s) if s else s
            return bool(s) and (s == root or s.startswith(root + os.sep))

        def wrap(name, fn):
            def guarded(p, *a, **k):
                if bad(p):
                    hits.append(f"{name}({p})")
                    raise PermissionError(f"stream-config tripwire: {name} under ~/.config/capstan-stream")
                return fn(p, *a, **k)
            return guarded

        patches = [mock.patch.object(builtins, "open", wrap("open", builtins.open)),
                   mock.patch.object(io, "open", wrap("io.open", io.open))]
        for n in ("open", "stat", "lstat", "listdir", "scandir", "access", "readlink"):
            patches.append(mock.patch.object(os, n, wrap(f"os.{n}", getattr(os, n))))
        for n in ("exists", "isfile", "isdir", "getsize", "getmtime"):
            patches.append(mock.patch.object(os.path, n, wrap(f"os.path.{n}", getattr(os.path, n))))
        return hits, patches

    def test_runtime_paths_never_touch_the_config_dir(self):
        cfg_home = self.dir / "cfg"
        cfg = cfg_home / "capstan-stream"
        cfg.mkdir(parents=True)
        (cfg / "tidal-session.json").write_text(json.dumps({"access_token": SECRET}))
        (cfg / "qobuz-session.json").write_text(json.dumps({"user_auth_token": SECRET}))
        run = self.dir / "run"
        (run / "capstan-stream").mkdir(parents=True)
        sock = run / "capstan-stream" / "stream.sock"
        d = FakeDaemon(sock, reply=services_reply(tidal={"signed_in": True}))
        self.daemons.append(d)
        env = {"XDG_CONFIG_HOME": str(cfg_home), "XDG_RUNTIME_DIR": str(run), "HOME": str(self.dir)}
        hits, patches = self._tripwire(cfg)
        with mock.patch.dict(os.environ, env), contextlib.ExitStack() as stack, \
                mock.patch.object(S, "network_online", lambda radio=None: True):
            for k in ("CAPSTAN_STREAM_RUN_DIR", "CAPSTAN_STREAM_SOCK", "CAPSTAN_STREAM_STATUS"):
                os.environ.pop(k, None)
            for p in patches:
                stack.enter_context(p)
            rep = S.query_services()
            svc = S.StreamServices(spawn=lambda fn: fn(), schedule=lambda fn: fn())
            m = A.HomeModel(_Tile(), _Tile(), lambda k: None, services=svc)
            m.on_files()
            m.update()
            targets = S.SourcesWatcher(on_change=lambda: None)._targets()
            S.read_stream()
        self.assertEqual(hits, [])
        self.assertEqual(rep.signed_in, ("tidal",))
        self.assertEqual(m.services, ("tidal",))
        for tdir, _names in targets:
            self.assertFalse(str(tdir).startswith(str(cfg_home)), tdir)

    def test_tripwire_itself_fires(self):
        cfg = self.dir / "capstan-stream"
        cfg.mkdir()
        (cfg / "tidal-session.json").write_text("{}")
        hits, patches = self._tripwire(cfg)
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            with self.assertRaises(PermissionError):
                (cfg / "tidal-session.json").read_text()
            with self.assertRaises(PermissionError):
                os.listdir(cfg)
        self.assertTrue(hits)


UI_PACKAGES = ("capstan-ui", "capstan-widgets", "capstan-player", "capstan-shell", "capstan-settings")
FORBIDDEN_LITERALS = ("tidal-session", "qobuz-session", "access_token", "user_auth_token", "refresh_token",
                      ".config/capstan-stream")


def _docstring_nodes(tree: ast.AST) -> set[int]:
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


class StaticNoStreamConfigTests(unittest.TestCase):
    """Static guard: no UI package builds a path into capstan-stream's config dir."""

    def _sources(self):
        for pkg in UI_PACKAGES:
            for f in sorted((ROOT / pkg).rglob("*.py")):
                yield f, ast.parse(f.read_text(encoding="utf-8"), filename=str(f))

    def test_no_token_or_session_literals(self):
        bad = []
        for f, tree in self._sources():
            docs = _docstring_nodes(tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs \
                        and any(x in node.value for x in FORBIDDEN_LITERALS):
                    bad.append(f"{f.relative_to(ROOT)}:{node.lineno}: {node.value!r}")
        self.assertEqual(bad, [])

    def test_no_function_joins_config_home_and_capstan_stream(self):
        bad = []
        for f, tree in self._sources():
            docs = _docstring_nodes(tree)
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    continue
                consts = {n.value for n in ast.walk(fn)
                          if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs}
                cfg = any(c in ("XDG_CONFIG_HOME", ".config") or c.endswith("/.config") for c in consts)
                if cfg and any("capstan-stream" in c for c in consts):
                    bad.append(f"{f.relative_to(ROOT)}:{fn.lineno}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
