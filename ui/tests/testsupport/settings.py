"""Fakes for the Settings app: system status, job runner, CLI and the sysd Wi-Fi server."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import threading

from capstan_settings.state import SettingsState

SYSTEM = {
    "ok": True,
    "battery_pct": 80,
    "charging": False,
    "plugged": False,
    "battery_status": "Discharging",
    "battery_health": "Good",
    "voltage_mv": 3960,
    "temp_c": 27.5,
    "time_to_empty_min": 1260,
    "time_to_full_min": None,
    "brightness": 128,
    "brightness_max": 255,
    "screen_timeout_s": 120,
    "screen_timeout_enabled": True,
}


class Jobs:
    """Collects worker jobs instead of running them (spawn=Jobs())."""

    def __init__(self) -> None:
        self.jobs: list = []

    def __call__(self, fn) -> None:  # noqa: ANN001
        self.jobs.append(fn)

    def run_all(self) -> None:
        while self.jobs:
            self.jobs.pop(0)()


def state(**kw) -> SettingsState:
    jobs = kw.pop("spawn", None) or Jobs()
    st = SettingsState(spawn=jobs, display_available=kw.pop("display_available", True), **kw)
    st.apply_system(dict(kw.pop("system", SYSTEM)) if "system" in kw else dict(SYSTEM))
    return st


def rec(**kw) -> dict:
    data = {
        "id": "midnight-gold",
        "name": "Midnight Gold",
        "description": "navy and gold",
        "author": "Capstan",
        "license": "CC0 1.0",
        "version": "2",
        "path": "/usr/share/capstan/themes/midnight-gold",
        "preview": "/usr/share/capstan/themes/midnight-gold/preview.png",
        "current": True,
    }
    data.update(kw)
    return data


class FakeCLI:
    """Runnable stand-in for subprocess.run of capstan-theme."""

    def __init__(self, listing=None, returncode=0, stderr="", missing=False, sets=None):
        self.listing = listing if listing is not None else [rec()]
        self.returncode = returncode
        self.stderr = stderr
        self.missing = missing
        self.sets = sets if sets is not None else {}
        self.calls: list[list[str]] = []

    def __call__(self, cmd, **kwargs):  # noqa: ANN001
        self.calls.append(list(cmd))
        if self.missing:
            raise FileNotFoundError("capstan-theme")
        sub = cmd[1] if len(cmd) > 1 else ""
        if sub == "list":
            return subprocess.CompletedProcess(cmd, self.returncode, json.dumps(self.listing), self.stderr)
        if sub == "current":
            current = next((t for t in self.listing if t.get("current")), self.listing[0] if self.listing else {})
            return subprocess.CompletedProcess(cmd, self.returncode, json.dumps(current), self.stderr)
        if sub == "set":
            tid = cmd[2] if len(cmd) > 2 else ""
            code, err = self.sets.get(tid, (0, ""))
            if code == 0:
                for t in self.listing:
                    t["current"] = t.get("id") == tid
            return subprocess.CompletedProcess(cmd, code, "", err)
        return subprocess.CompletedProcess(cmd, 1, "", "unknown")


class FakeSysServer:
    """One-request-per-connection AF_UNIX server, same shape as sys.sock."""

    def __init__(self, handler=None):
        self.handler = handler or (lambda req: {"ok": True, "error": None, "state": "connected"})
        self.dir = tempfile.mkdtemp(prefix="capstan-wifi-")
        self.path = os.path.join(self.dir, "sys.sock")
        self.requests: list[dict] = []
        self.psks: list[str] = []
        self.pins: list[str] = []
        self._stop = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.path)
        os.chmod(self.path, 0o660)
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._run, daemon=True, name="fake-sys-sock")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                buf = b""
                try:
                    while b"\n" not in buf and len(buf) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    continue
                line = buf.split(b"\n", 1)[0]
                if not line:
                    continue
                req = json.loads(line.decode("utf-8"))
                psk = req.get("psk")
                if psk is not None:
                    self.psks.append(psk)
                pin = req.get("pin")
                if pin is not None:
                    self.pins.append(pin)
                redacted = dict(req)
                if "psk" in redacted:
                    redacted["psk"] = "***"
                if "pin" in redacted:
                    redacted["pin"] = "***"
                self.requests.append(redacted)
                reply = self.handler(req)
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass
        try:
            os.rmdir(self.dir)
        except OSError:
            pass
