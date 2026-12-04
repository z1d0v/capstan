"""Shared stdlib-only primitives for Capstan system daemons.

Zero external dependencies: safe to import from root daemons running under
minimal systemd environments (capstan-sys, capstan-audio-route, capstan-input,
capstan-clock, capstan-radio-autooff, capstan-library-sync).
"""
from __future__ import annotations

import json
import os
import socket
from typing import Any


def atomic_write(
    path: str | os.PathLike[str],
    data: str | bytes,
    *,
    mode: int = 0o644,
    sync: bool = False,
) -> None:
    """Atomically write *data* to *path* using a PID-qualified sibling temp file."""
    target = os.fspath(path)
    parent = os.path.dirname(target) or "."
    os.makedirs(parent, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    tmp = os.path.join(parent, f".{os.path.basename(target)}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        try:
            view = memoryview(raw)
            written = 0
            while written < len(view):
                written += os.write(fd, view[written:])
            if sync:
                os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def unix_json_rpc(
    sock_path: str | os.PathLike[str],
    req: dict[str, Any],
    *,
    timeout: float = 1.0,
) -> dict[str, Any]:
    """Send one newline-delimited JSON request over a Unix stream socket and return the decoded dict."""
    payload = (json.dumps(req, separators=(",", ":")) + "\n").encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(os.fspath(sock_path))
        s.sendall(payload)
        buf = bytearray()
        while b"\n" not in buf:
            chunk = s.recv(8192)
            if not chunk:
                break
            buf.extend(chunk)
    line = bytes(buf).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
    if not line:
        raise ValueError("empty JSON-RPC reply")
    parsed = json.loads(line)
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object reply, got {type(parsed).__name__}")
    return parsed


class MPDClient:
    """Minimal synchronous MPD client over TCP or Unix socket (stdlib only)."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 6600,
        *,
        timeout: float = 0.5,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._rfile: Any = None

    def connect(self) -> MPDClient:
        if self.host.startswith("/"):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(self.timeout)
            s.connect(self.host)
        else:
            s = socket.create_connection((self.host, self.port), timeout=self.timeout)
            s.settimeout(self.timeout)
        self._sock = s
        self._rfile = s.makefile("r", encoding="utf-8", errors="replace", newline="\n")
        banner = self._rfile.readline()
        if not banner.startswith("OK MPD"):
            self.close()
            raise OSError(f"unexpected MPD greeting: {banner!r}")
        return self

    def close(self) -> None:
        try:
            if self._rfile is not None:
                self._rfile.close()
        except OSError:
            pass
        try:
            if self._sock is not None:
                self._sock.close()
        except OSError:
            pass
        self._rfile = None
        self._sock = None

    def __enter__(self) -> MPDClient:
        return self.connect()

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def run(self, command: str) -> list[str]:
        if self._sock is None or self._rfile is None:
            raise OSError("MPDClient is not connected")
        self._sock.sendall((command + "\n").encode("utf-8"))
        lines: list[str] = []
        while True:
            line = self._rfile.readline()
            if not line:
                raise OSError("MPD closed connection")
            line = line.rstrip("\r\n")
            if line == "OK":
                return lines
            if line.startswith("ACK "):
                raise ValueError(line)
            lines.append(line)

    def status(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in self.run("status"):
            if ": " in line:
                k, v = line.split(": ", 1)
                out[k] = v
        return out
