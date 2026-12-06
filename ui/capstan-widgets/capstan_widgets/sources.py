"""Where the home's music comes from: the local library (MPD) and the optional
capstan-stream streaming services (Capstan 0.8.0).

Read-only. Three inputs:

  * capstan-stream's stream.json (capstan_player.stream_status): what is
    streaming now. Without capstan-stream this is a missing file and the home
    is the local library only;
  * capstan-stream's daemon, asked over its control socket
    ($XDG_RUNTIME_DIR/capstan-stream/stream.sock) with one read-only
    {"cmd": "services"} request: which services are signed in and which are
    offline (StreamServices / query_services; the spec of the call).
    The UI never opens, stats or lists ~/.config/capstan-stream: that
    directory holds the services' tokens and is the daemon's alone. The
    request runs on a worker thread with a short deadline; a missing, slow or
    older daemon is "unknown" (no Streaming row, or the last answer greyed
    out as Offline), never a stall of the UI thread;
  * /run/capstan/radio.json (capstan_shell.sysctl.load_radio): whether
    Wi-Fi is connected. This module never calls capstan-sys.

SourceState is what the home's Library / Streaming rows and its Now playing
block need. No streaming service signed in (or not known): no Streaming row.
Signed in but no network, or the daemon says the services are offline: the
row is greyed out with "Offline".
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .data import NowPlaying

# capstan-stream's services, in the order the home lists them, with the
# names written the way the services write them ("TIDAL", "Qobuz").
SERVICE_NAMES = {"tidal": "TIDAL", "qobuz": "Qobuz"}
SERVICE_ORDER = ("tidal", "qobuz")

# The daemon's read-only services call (spec). One JSON
# line each way on stream.sock; the reply carries per-service booleans only.
SERVICES_REQUEST = b'{"cmd": "services"}\n'
SERVICES_TIMEOUT_S = 0.25        # whole exchange (connect + send + reply)
SERVICES_MAX_REPLY = 16 * 1024   # a services reply is a few hundred bytes

# ServicesReport.reason values. Only "ok" means the daemon answered the call.
REASON_OK = "ok"
REASON_DOWN = "down"                # no socket / connection refused: daemon not running
REASON_TIMEOUT = "timeout"          # connected but no full reply before the deadline
REASON_UNSUPPORTED = "unsupported"  # an older daemon without the services call
REASON_BAD_REPLY = "bad_reply"      # not the documented reply shape
REASON_PENDING = "pending"          # not asked yet


@dataclass(frozen=True)
class SourceState:
    """The home's view of its two sources.

    active: "library" or "streaming" while that source is playing, else None.
    title / artist: the track of the active source.
    services: signed-in streaming services (SERVICE_ORDER keys); empty = no
    Streaming row. online: a network connection (Wi-Fi) is up.
    streaming: capstan-stream holds the output (playing or paused), so the
    Now playing block shows the stream and its source line."""
    active: str | None = None
    title: str = ""
    artist: str = ""
    services: tuple[str, ...] = ()
    online: bool = True
    streaming: bool = False
    service: str = ""            # the streaming service in use ("qobuz"), "" when not streaming

    @property
    def signed_in(self) -> bool:
        return bool(self.services)

    @property
    def offline(self) -> bool:
        """Signed in to a streaming service but no network (greyed Streaming row)."""
        return self.signed_in and not self.online

    @property
    def service_label(self) -> str:
        """Signed-in services for the Streaming row ("Qobuz", "TIDAL · Qobuz")."""
        return "  \u00b7  ".join(SERVICE_NAMES.get(s, s) for s in self.services)

    def row_kinds(self) -> tuple[str, ...]:
        """The rows the home shows, top to bottom."""
        return ("library", "streaming") if self.signed_in else ("library",)


def service_name(service: str) -> str:
    return SERVICE_NAMES.get((service or "").strip().lower(), "")


@dataclass(frozen=True)
class ServicesReport:
    """What the daemon said about its services, booleans only (never a token).

    known: the daemon answered the services call. signed_in / offline: service
    keys in SERVICE_ORDER. reason: REASON_* (why it is not known)."""
    known: bool = False
    signed_in: tuple[str, ...] = ()
    offline: tuple[str, ...] = ()
    reason: str = REASON_PENDING


def stream_socket_path() -> Path:
    """capstan-stream's control socket (capstan_player.stream_status's rule)."""
    try:
        from capstan_player import stream_status

        return stream_status.socket_path()
    except Exception:  # noqa: BLE001  no capstan-player: the daemon's own default
        xdg = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        return Path(xdg) / "capstan-stream" / "stream.sock"


def parse_services_reply(data: Any) -> ServicesReport:
    """The daemon's reply -> ServicesReport. Only the documented booleans are
    read; every other key (and any value that is not a bool) is ignored and
    nothing of the raw reply is kept."""
    if not isinstance(data, dict):
        return ServicesReport(reason=REASON_BAD_REPLY)
    if data.get("ok") is not True:
        # capstan-stream <= 0.8.0-1: {"ok": false, "error": "invalid request: unknown variant ..."}
        return ServicesReport(reason=REASON_UNSUPPORTED)
    block = data.get("services")
    if not isinstance(block, dict):
        return ServicesReport(reason=REASON_BAD_REPLY)
    signed: list[str] = []
    offline: list[str] = []
    for svc in SERVICE_ORDER:
        entry = block.get(svc)
        if not isinstance(entry, dict):
            continue
        if entry.get("signed_in") is True:
            signed.append(svc)
            if entry.get("offline") is True:
                offline.append(svc)
    return ServicesReport(known=True, signed_in=tuple(signed), offline=tuple(offline), reason=REASON_OK)


def query_services(sock: str | os.PathLike | None = None,
                   timeout: float = SERVICES_TIMEOUT_S) -> ServicesReport:
    """Ask the daemon {"cmd": "services"} (blocking; run it off the UI thread).

    The deadline covers the whole exchange. Nothing is logged here and the
    reply is never printed; no credential goes on argv, env or the wire."""
    path = Path(sock) if sock is not None else stream_socket_path()
    deadline = time.monotonic() + max(0.01, float(timeout))
    buf = b""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(max(0.01, deadline - time.monotonic()))
            s.connect(str(path))
            s.sendall(SERVICES_REQUEST)
            while b"\n" not in buf:
                left = deadline - time.monotonic()
                if left <= 0:
                    return ServicesReport(reason=REASON_TIMEOUT)
                s.settimeout(left)
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > SERVICES_MAX_REPLY:
                    return ServicesReport(reason=REASON_BAD_REPLY)
    except TimeoutError:
        return ServicesReport(reason=REASON_TIMEOUT)
    except OSError:
        return ServicesReport(reason=REASON_DOWN)
    if b"\n" not in buf:
        return ServicesReport(reason=REASON_BAD_REPLY if buf else REASON_DOWN)
    try:
        data = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ServicesReport(reason=REASON_BAD_REPLY)
    return parse_services_reply(data)


def _glib_idle(fn: Callable[[], None]) -> None:
    try:
        from gi.repository import GLib
    except Exception:  # noqa: BLE001  no GLib (tests, tools): apply in place
        fn()
        return

    def once() -> bool:
        fn()
        return False

    GLib.idle_add(once)


class StreamServices:
    """Non-blocking view of the daemon's services for the home.

    refresh() starts at most one worker thread (a request during a running one
    is coalesced into one more run). The answer is handed back on the UI
    thread through `schedule` (GLib.idle_add by default) and on_change() runs
    only when the signed-in / offline sets change. Until the daemon has
    answered nothing is signed in (no Streaming row). If it stops answering
    after a good answer, the last signed-in set stays, all of it offline
    (greyed row), so the row does not jump around while the daemon restarts."""

    def __init__(self, on_change: Callable[[], None] | None = None, *,
                 query: Callable[[], ServicesReport] = query_services,
                 schedule: Callable[[Callable[[], None]], None] = _glib_idle,
                 spawn: Callable[[Callable[[], None]], None] | None = None) -> None:
        self.on_change = on_change
        self._query = query
        self._schedule = schedule
        self._spawn = spawn or self._thread
        self._lock = threading.Lock()
        self._busy = False
        self._again = False
        self.report = ServicesReport()
        self._last_known: ServicesReport | None = None
        self._logged_reason = ""

    @staticmethod
    def _thread(fn: Callable[[], None]) -> None:
        threading.Thread(target=fn, name="capstan-stream-services", daemon=True).start()

    def refresh(self) -> None:
        with self._lock:
            if self._busy:
                self._again = True
                return
            self._busy = True
        self._spawn(self._run)

    def _run(self) -> None:
        while True:
            try:
                rep = self._query()
            except Exception:  # noqa: BLE001  a broken query is "unknown", never a dead worker
                rep = ServicesReport(reason=REASON_BAD_REPLY)
            self._schedule(lambda r=rep: self._apply(r))
            with self._lock:
                if not self._again:
                    self._busy = False
                    return
                self._again = False

    def _apply(self, rep: ServicesReport) -> None:
        before = (self.services, self.offline)
        self.report = rep
        if rep.known:
            self._last_known = rep
        if rep.reason != self._logged_reason and rep.reason != REASON_OK:
            # The reason code only, never the reply.
            print(f"capstan-widgets: capstan-stream services unknown ({rep.reason})", file=sys.stderr)
        self._logged_reason = rep.reason
        if (self.services, self.offline) != before and self.on_change is not None:
            self.on_change()

    @property
    def services(self) -> tuple[str, ...]:
        """Signed-in services (SERVICE_ORDER): the daemon's answer, or the last one."""
        if self.report.known:
            return self.report.signed_in
        return self._last_known.signed_in if self._last_known is not None else ()

    @property
    def offline(self) -> bool:
        """Every signed-in service is offline (or the daemon stopped answering)."""
        if not self.services:
            return False
        if not self.report.known:
            return True
        return set(self.report.offline) >= set(self.report.signed_in)


def network_online(radio: dict[str, Any] | None = None) -> bool:
    """Wi-Fi connected, from radio.json (read only; never calls capstan-sys)."""
    try:
        from capstan_shell import sysctl
        from capstan_shell.statusbar import parse_wifi
    except Exception:
        return True    # no capstan-shell: never grey the row out on a guess
    block = (radio if radio is not None else sysctl.load_radio()).get("wifi")
    state, _signal = parse_wifi(block if isinstance(block, dict) else {})
    return state == "connected"


def read_stream() -> Any:
    """capstan-stream's status (capstan_player.stream_status.StreamStatus) or None."""
    try:
        from capstan_player import stream_status
    except Exception:
        return None
    try:
        return stream_status.read()
    except Exception:
        return None


def home_state(np: NowPlaying | None, stream: Any = None, services: tuple[str, ...] = (),
               online: bool = True) -> tuple[NowPlaying, SourceState]:
    """What the home shows: the Now playing track and the SourceState.

    While capstan-stream is active (stream.json with a live PID) the stream is
    the track; otherwise MPD's (MPRIS) track."""
    local = np or NowPlaying()
    local_playing = bool(local.has_track and (local.playing or local.status == "Playing"))
    stream_active = bool(stream is not None and getattr(stream, "active", False))
    stream_playing = bool(stream is not None and getattr(stream, "is_playing", False))
    if stream_active and (stream_playing or not local_playing):
        shown = stream.to_now_playing()
        svc = str(getattr(stream, "service", "") or "")
        src = SourceState(active="streaming" if stream_playing else None,
                          title=shown.title if stream_playing else "", artist=shown.artist if stream_playing else "",
                          services=tuple(services), online=bool(online), streaming=True, service=svc)
        return shown, src
    src = SourceState(active="library" if local_playing else None,
                      title=local.display_title if local_playing else "", artist=local.artist if local_playing else "",
                      services=tuple(services), online=bool(online))
    return local, src


@dataclass
class _Mon:
    path: Path
    parent: Any = None
    dir: Any = None
    names: tuple[str, ...] = field(default_factory=tuple)


class SourcesWatcher:
    """Calls on_change() when stream.json or stream.sock (capstan-stream's
    runtime directory) or radio.json changes. Never ~/.config/capstan-stream. Directory monitors only (atomic replace safe); a
    directory that does not exist yet is picked up when it appears."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self.on_change = on_change
        self._mons: list[_Mon] = []

    def _targets(self) -> list[tuple[Path, tuple[str, ...]]]:
        out: list[tuple[Path, tuple[str, ...]]] = []
        try:
            from capstan_player import stream_status

            sp = stream_status.status_path()
            # stream.json, and stream.sock appearing (the daemon started: ask it again).
            out.append((sp.parent, (sp.name, stream_status.socket_path().name)))
        except Exception:
            pass
        try:
            from capstan_shell import sysctl

            rp = sysctl.radio_path()
            out.append((rp.parent, (rp.name,)))
        except Exception:
            pass
        return out

    def start(self) -> None:
        try:
            from gi.repository import Gio
        except Exception as exc:
            print(f"capstan-widgets: sources watch off ({exc})", file=sys.stderr)
            return
        for d, names in self._targets():
            mon = _Mon(path=d, names=names)
            self._mons.append(mon)
            self._attach(Gio, mon)

    def _attach(self, Gio, mon: _Mon) -> None:  # noqa: ANN001
        if mon.path.is_dir():
            mon.dir = Gio.File.new_for_path(str(mon.path)).monitor_directory(Gio.FileMonitorFlags.NONE, None)

            def changed(_m, child, _o, _ev) -> None:  # noqa: ANN001
                if child is not None and child.get_basename() in mon.names:
                    self.on_change()

            mon.dir.connect("changed", changed)
            return
        parent = mon.path.parent
        if not parent.is_dir():
            return
        mon.parent = Gio.File.new_for_path(str(parent)).monitor_directory(Gio.FileMonitorFlags.NONE, None)

        def appeared(_m, child, _o, _ev) -> None:  # noqa: ANN001
            if child is None or child.get_basename() != mon.path.name or not mon.path.is_dir():
                return
            if mon.parent is not None:
                mon.parent.cancel()
                mon.parent = None
            self._attach(Gio, mon)
            self.on_change()

        mon.parent.connect("changed", appeared)

    def stop(self) -> None:
        for mon in self._mons:
            for m in (mon.dir, mon.parent):
                if m is not None:
                    m.cancel()
        self._mons = []
