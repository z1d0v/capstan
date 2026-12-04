"""Finger-following top-edge swipe: the shade-pull socket (shade-fps, 2026-11-23).

The system input service (am2-input) sees the raw touchscreen. Today it
calls org.capstan.Shell.OpenShade once the finger has travelled 120 px, and
the shade plays a fixed 180-250 ms ease: it does not follow the finger. A
per-event D-Bus call (dbus-send, one process per event) is far too slow for
50 Hz touch, so the shell offers a datagram socket instead:

    $XDG_RUNTIME_DIR/capstan/shade-pull.sock   (AF_UNIX, SOCK_DGRAM, 0600)

One datagram per touch report, ASCII, at most 64 bytes:

    "v1 <phase> <x> <y>\\n"   phase = begin | move | end | cancel
                              x, y  = screen px (720x1280 portrait = design px)

`begin` is sent when a top-edge contact starts (inside edge_px), `move` for
every report after it, `end` on lift, `cancel` on a second finger / lock /
hold. The shell decides open vs closed on `end` exactly like a drag on its
own window. Capability check, both ways:
  - the socket only exists while a shell that understands it runs; if
    sendto() fails (ENOENT / ECONNREFUSED) the sender falls back to OpenShade;
  - org.capstan.Shell has the read-only property ShadePullSocket (s), the
    path, empty when off. Old input services never use it: OpenShade still
    works unchanged.

Nothing here runs a command or touches the audio, power or display state;
malformed datagrams are dropped.
"""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path
from typing import Callable
from capstan_ui import config as _config

PHASES = ("begin", "move", "end", "cancel")
MAX_DGRAM = 64
_LIMIT = 4096.0


def socket_path() -> Path:
    base = _config.get("CAPSTAN_SHADE_PULL_SOCK", "").strip()
    if base and enabled():
        return Path(base)
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(run) / "capstan" / "shade-pull.sock"


def enabled() -> bool:
    return _config.get("CAPSTAN_SHADE_PULL_SOCK", "").strip().lower() not in ("0", "off", "no", "false")


def parse(data: bytes) -> tuple[str, float, float] | None:
    """(phase, x, y) from one datagram, or None when it is not a v1 message."""
    if not data or len(data) > MAX_DGRAM:
        return None
    try:
        parts = data.decode("ascii").split()
    except UnicodeDecodeError:
        return None
    if len(parts) != 4 or parts[0] != "v1" or parts[1] not in PHASES:
        return None
    try:
        x, y = float(parts[2]), float(parts[3])
    except ValueError:
        return None
    if not (-_LIMIT < x < _LIMIT and -_LIMIT < y < _LIMIT) or x != x or y != y:
        return None
    return parts[1], x, y


def coalesce(msgs: list[tuple[str, float, float]]) -> list[tuple[str, float, float]]:
    """Drop every move that a later move in the same batch supersedes."""
    out: list[tuple[str, float, float]] = []
    for m in msgs:
        if m[0] == "move" and out and out[-1][0] == "move":
            out[-1] = m
        else:
            out.append(m)
    return out


MAX_PENDING = 64
GDK_PRIORITY_REDRAW = 120   # GLib.PRIORITY_HIGH_IDLE + 20 (gdk/gdkframeclockidle)


class PullSocket:
    """Bound datagram socket + GLib watch; calls on_event(phase, x, y).

    shadefix 2026-11-23 (shell -25 froze on the first socket pull): the watch
    was at PRIORITY_HIGH and ran the shade code inside it. While a HIGH source
    is ready GLib does not dispatch GDK's default-priority Wayland source, so
    the show_all() roundtrip in the first pull waited forever. Now:
      - the watch runs at PRIORITY_DEFAULT, the same as Wayland, and only
        drains the socket (non-blocking) into a small queue that keeps the
        newest move only. Nothing GTK runs in the watch.
      - after a batch the watch steps aside; one idle just below GDK's redraw
        priority hands the queue to on_event (like the D-Bus path) and a
        second one re-arms the watch. So even a continuous flood gets one
        batch per main-loop cycle: Wayland dispatch and redraws keep their turn.
    """

    def __init__(self, on_event: Callable[[str, float, float], None], path: Path | None = None):
        self.on_event = on_event
        self.path = Path(path) if path else socket_path()
        self.sock: socket.socket | None = None
        self._watch = 0
        self._glib = None
        self._idle = 0
        self.pending: list[tuple[str, float, float]] = []

    def _dispatch_priority(self) -> int:
        return GDK_PRIORITY_REDRAW + 10

    def open(self, GLib=None) -> bool:  # noqa: ANN001, N803
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            old = os.umask(0o177)
            try:
                s.bind(str(self.path))
            finally:
                os.umask(old)
            os.chmod(self.path, 0o600)
            s.setblocking(False)
            self.sock = s
        except OSError as exc:
            print(f"capstan-shell: shade-pull socket off ({exc})", file=sys.stderr)
            self.sock = None
            return False
        if GLib is not None:
            self._glib = GLib
            self._arm()
        return True

    def _arm(self) -> None:
        if self._glib is None or self.sock is None or self._watch:
            return
        GLib = self._glib  # noqa: N806
        self._watch = GLib.io_add_watch(self.sock.fileno(), GLib.PRIORITY_DEFAULT,
                                        GLib.IOCondition.IN, self._readable)

    read = 0   # datagrams read by the last drain(), valid or not

    def drain(self) -> list[tuple[str, float, float]]:
        msgs = []
        self.read = 0
        while self.sock is not None:
            try:
                data = self.sock.recv(MAX_DGRAM + 1)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break
            self.read += 1
            m = parse(data)
            if m is not None:
                msgs.append(m)
            if len(msgs) > 512:
                break
        return coalesce(msgs)

    def _readable(self, *_a) -> bool:  # noqa: ANN002
        """Watch callback: drain + queue only. Never calls on_event."""
        msgs = self.drain()
        if msgs:
            self.pending = coalesce(self.pending + msgs)
            if len(self.pending) > MAX_PENDING:   # keep order, drop the oldest
                self.pending = self.pending[-MAX_PENDING:]
        if self._glib is None:
            self.dispatch()
            return True
        if not self.read and not self.pending:
            return True          # spurious wakeup
        # Step aside after every batch (junk floods too) until an idle below
        # redraw has run: the socket can never hold the loop.
        self._watch = 0
        if not self._idle:
            cb = self.dispatch if self.pending else self._rearm
            self._idle = self._glib.idle_add(cb, priority=self._dispatch_priority())
        return False

    def dispatch(self, *_a) -> bool:  # noqa: ANN002
        """Idle: hand the queued phases to the shell, oldest first; re-arm."""
        self._idle = 0
        batch, self.pending = self.pending, []
        for phase, x, y in batch:
            try:
                self.on_event(phase, x, y)
            except Exception as exc:
                print(f"capstan-shell: shade-pull event failed ({exc})", file=sys.stderr)
        # Re-arm from one more idle below redraw: a pending frame always paints
        # before the socket can take the loop again.
        if self._glib is not None and self.sock is not None:
            self._idle = self._glib.idle_add(self._rearm, priority=self._dispatch_priority())
        else:
            self._arm()
        return False

    def _rearm(self, *_a) -> bool:  # noqa: ANN002
        self._idle = 0
        self._arm()
        return False

    def close(self) -> None:
        for attr in ("_watch", "_idle"):
            sid = getattr(self, attr)
            if sid and self._glib is not None:
                try:
                    self._glib.source_remove(sid)
                except Exception:
                    pass
            setattr(self, attr, 0)
        self.pending = []
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
            try:
                self.path.unlink()
            except OSError:
                pass
