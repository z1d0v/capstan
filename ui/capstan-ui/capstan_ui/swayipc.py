"""Read-only, non-blocking sway output query (GET_OUTPUTS only).

Used by outputwatch to learn the compositor's real scale for the active
output when GDK's wl_output is stuck at an older value (AM2 deep-suspend
resume: sway re-creates DSI-1 at scale 2, GDK's GdkMonitor stays at 1).

* Only message type 3 (GET_OUTPUTS) is ever sent. No RUN_COMMAND, no
  subscribe: this module cannot change anything in sway.
* All I/O is Gio async on the GLib main loop (connect_async,
  write_all_async, read_bytes_async). A query that has not finished after
  `timeout_ms` (default 1000) is cancelled and reported as a timeout. The
  main loop is never blocked, even if sway accepts and never answers.
* Socket discovery follows swaymsg: $SWAYSOCK, then $I3SOCK. swaymsg's last
  resort (`sway --get-socketpath`) only prints sway's own $SWAYSOCK, so it
  is replaced by the path sway itself creates:
  $XDG_RUNTIME_DIR/sway-ipc.<uid>.<pid>.sock (newest one whose pid is a
  running sway). No subprocess is started.
"""
from __future__ import annotations

import glob
import json
import math
import os
import struct
from typing import Any, Callable

from capstan_ui.mainloop import log_once

MAGIC = b"i3-ipc"
GET_OUTPUTS = 3
HEADER_LEN = len(MAGIC) + 8
MAX_PAYLOAD = 1 << 20
TIMEOUT_MS = 1000


def pack(msg_type: int, payload: bytes = b"") -> bytes:
    """One i3/sway IPC frame (native byte order, as sway expects)."""
    return MAGIC + struct.pack("=II", len(payload), int(msg_type)) + payload


def unpack_header(head: bytes) -> tuple[int, int]:
    if len(head) != HEADER_LEN or not head.startswith(MAGIC):
        raise ValueError("bad sway ipc header")
    n, t = struct.unpack("=II", head[len(MAGIC):])
    return n, t


def _pid_is_sway(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8") as f:
            return f.read().strip() == "sway"
    except OSError:
        return False


def find_socket(env: Any = None) -> str | None:
    env = os.environ if env is None else env
    for key in ("SWAYSOCK", "I3SOCK"):
        p = env.get(key) or ""
        if p and os.path.exists(p):
            return p
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    cands = []
    for p in glob.glob(os.path.join(rt, f"sway-ipc.{os.getuid()}.*.sock")):
        try:
            pid = int(os.path.basename(p).split(".")[2])
        except (IndexError, ValueError):
            continue
        if _pid_is_sway(pid):
            try:
                cands.append((os.stat(p).st_mtime, p))
            except OSError:
                continue
    return max(cands)[1] if cands else None


class OutputState:
    """What sway says about the active output(s)."""

    __slots__ = ("scale", "scale_f", "power", "name", "n_active")

    def __init__(self, scale: int = 0, scale_f: float = 0.0, power: bool | None = None,
                 name: str = "", n_active: int = 0) -> None:
        self.scale = scale  # integer buffer scale a client sees (ceil)
        self.scale_f = scale_f
        self.power = power  # None: sway did not say
        self.name = name
        self.n_active = n_active

    @property
    def on(self) -> bool:
        """An active output that is powered (or sway does not report power)."""
        return self.n_active > 0 and self.power is not False

    def describe(self) -> str:
        pw = "?" if self.power is None else ("true" if self.power else "false")
        return f"output={self.name or '-'} power={pw}"

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"OutputState({self.scale}, {self.scale_f}, {self.power}, {self.name!r}, {self.n_active})"


def parse_outputs(payload: bytes | str) -> OutputState:
    """GET_OUTPUTS reply -> the active output with the highest scale."""
    data = json.loads(payload)
    best: OutputState | None = None
    n = 0
    for o in data if isinstance(data, list) else []:
        if not isinstance(o, dict) or not o.get("active", False):
            continue
        n += 1
        try:
            sf = float(o.get("scale") or 1.0)
        except (TypeError, ValueError):
            sf = 1.0
        power = o.get("power", o.get("dpms"))
        st = OutputState(int(math.ceil(sf - 1e-6)) if sf > 0 else 1, sf,
                         None if power is None else bool(power), str(o.get("name") or ""))
        if best is None or (st.on, st.scale) > (best.on, best.scale):
            best = st
    if best is None:
        return OutputState()
    best.n_active = n
    return best


class _OutputsQuery:
    """One in-flight GET_OUTPUTS exchange: connect, write, read header, read payload."""

    def __init__(self, owner: "SwayOutputs", cb: Callable[[OutputState | None, str], None]) -> None:
        self.owner = owner
        self.cb = cb
        self.Gio, self.GLib = owner.gio, owner.glib
        self.cancel = self.Gio.Cancellable()
        self.done = False
        self.conn: Any = None
        self.buf = b""
        self.timer = 0

    def start(self) -> None:
        GLib, Gio, owner = self.GLib, self.Gio, self.owner
        self.timer = GLib.timeout_add(owner.timeout_ms, self.on_timeout)
        try:
            client = Gio.SocketClient.new()
            client.connect_async(Gio.UnixSocketAddress.new(owner.path), self.cancel, self.on_connect)
        except Exception as exc:
            self.finish(None, f"connect failed ({exc})")

    def finish(self, state: OutputState | None, err: str) -> None:
        if self.done:
            return
        self.done = True
        self.owner.busy = False
        if self.timer:
            self.GLib.source_remove(self.timer)
            self.timer = 0
        conn = self.conn
        self.conn = None
        if conn is not None:
            try:
                conn.close_async(self.GLib.PRIORITY_DEFAULT, None, None, None)
            except Exception:
                pass
        try:
            self.cb(state, err)
        except Exception as exc:   # a caller's callback must not break the main loop
            log_once("swayipc callback", exc)

    def on_timeout(self) -> bool:
        self.timer = 0
        self.cancel.cancel()
        self.finish(None, f"timeout after {self.owner.timeout_ms} ms")
        return False

    def want(self, n: int, then: Callable[[bytes], None]) -> None:
        if len(self.buf) >= n:
            data, self.buf = self.buf[:n], self.buf[n:]
            then(data)
            return
        conn = self.conn
        if conn is None:
            return

        def on_read(stream: Any, res: Any) -> None:
            if self.done:
                return
            try:
                chunk = stream.read_bytes_finish(res).get_data() or b""
            except Exception as exc:
                self.finish(None, f"read failed ({exc})")
                return
            if not chunk:
                self.finish(None, "sway closed the socket")
                return
            self.buf += bytes(chunk)
            self.want(n, then)

        conn.get_input_stream().read_bytes_async(
            max(4096, n - len(self.buf)), self.GLib.PRIORITY_DEFAULT, self.cancel, on_read)

    def on_payload(self, data: bytes) -> None:
        try:
            self.finish(parse_outputs(data), "")
        except Exception as exc:
            self.finish(None, f"bad reply ({exc})")

    def on_header(self, head: bytes) -> None:
        try:
            n, t = unpack_header(head)
        except ValueError as exc:
            self.finish(None, str(exc))
            return
        if t != GET_OUTPUTS or n > MAX_PAYLOAD:
            self.finish(None, f"unexpected reply type={t} len={n}")
            return
        self.want(n, self.on_payload)

    def on_written(self, stream: Any, res: Any) -> None:
        if self.done:
            return
        try:
            stream.write_all_finish(res)
        except Exception as exc:
            self.finish(None, f"write failed ({exc})")
            return
        self.want(HEADER_LEN, self.on_header)

    def on_connect(self, client: Any, res: Any) -> None:
        try:
            conn = client.connect_finish(res)
        except Exception as exc:
            self.finish(None, f"connect failed ({exc})")
            return
        if self.done:
            try:
                conn.close_async(self.GLib.PRIORITY_DEFAULT, None, None, None)
            except Exception:
                pass
            return
        self.conn = conn
        conn.get_output_stream().write_all_async(
            pack(GET_OUTPUTS), self.GLib.PRIORITY_DEFAULT, self.cancel, self.on_written)


class SwayOutputs:
    """`query(cb)`: async GET_OUTPUTS; cb(state: OutputState | None, err: str)."""

    def __init__(self, path: str, *, glib: Any = None, gio: Any = None, timeout_ms: int = TIMEOUT_MS) -> None:
        if glib is None or gio is None:
            import gi

            gi.require_version("Gio", "2.0")
            from gi.repository import Gio, GLib

            glib = glib or GLib
            gio = gio or Gio
        self.path = path
        self.glib = glib
        self.gio = gio
        self.timeout_ms = int(timeout_ms)
        self.busy = False

    @classmethod
    def from_env(cls, env: Any = None, **kw: Any) -> "SwayOutputs | None":
        p = find_socket(env)
        return cls(p, **kw) if p else None

    def query(self, cb: Callable[[OutputState | None, str], None]) -> bool:
        """Start one query. False (and no callback) if one is still running."""
        if self.busy:
            return False
        self.busy = True
        _OutputsQuery(self, cb).start()
        return True
