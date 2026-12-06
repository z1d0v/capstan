"""Read-only status & control client for the optional capstan-stream daemon.

capstan-stream is a separate, optional package (TIDAL / Qobuz). Its daemon
writes $XDG_RUNTIME_DIR/capstan-stream/stream.json atomically (with its PID) and
listens on stream.sock next to it.

When capstan-stream is not installed, not running (the PID in stream.json is
gone) or idle (active=false), this module is a complete no-op so local-library
playback is untouched. Only the services capstan-stream implements get a badge.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from capstan_ui import config as _config

# Services capstan-stream implements (badge labels). Anything else in stream.json is ignored.
SERVICES = {"tidal": "TIDAL", "qobuz": "QOBUZ"}


def run_dir() -> Path:
    """capstan-stream's runtime directory (same rule as the daemon: $XDG_RUNTIME_DIR/capstan-stream)."""
    raw = _config.get("CAPSTAN_STREAM_RUN_DIR")
    if raw:
        return Path(raw).expanduser()
    xdg = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(xdg) / "capstan-stream"


def status_path(override: str | os.PathLike | None = None) -> Path:
    raw = override if override is not None else _config.get("CAPSTAN_STREAM_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / "stream.json"


def socket_path(override: str | os.PathLike | None = None) -> Path:
    raw = override if override is not None else _config.get("CAPSTAN_STREAM_SOCK")
    return Path(raw).expanduser() if raw else run_dir() / "stream.sock"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _int(v: Any, default: int = 0) -> int:
    if v is None or isinstance(v, bool):
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _float(v: Any, default: float = 0.0) -> float:
    if v is None or isinstance(v, bool):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class StreamStatus:
    present: bool = False
    active: bool = False
    service: str = ""
    service_label: str = ""
    state: str = "stopped"
    track_id: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    cover_url: str = ""
    cover_path: str = ""
    codec: str = ""
    quality: str = ""
    sample_rate: int = 0
    bits: int = 0
    channels: int = 2
    elapsed_s: float = 0.0
    duration_s: float = 0.0
    queue_index: int = 0
    queue_len: int = 0
    error: str = ""
    pid: int = 0             # the daemon's PID (a new PID = a restarted daemon)
    services_rev: int = 0    # bumped by the daemon when a service's sign-in / offline state changes

    @property
    def is_playing(self) -> bool:
        return self.active and self.state in ("playing", "buffering")

    def to_now_playing(self) -> Any:
        """Convert active stream state into a capstan_ui.nowplaying.NowPlaying."""
        from capstan_ui.nowplaying import NowPlaying

        status_str = {
            "playing": "Playing",
            "buffering": "Playing",
            "paused": "Paused",
        }.get(self.state, "Stopped")
        art = f"file://{self.cover_path}" if self.cover_path else ""
        return NowPlaying(
            playing=(status_str == "Playing"),
            status=status_str,
            title=self.title,
            artist=self.artist,
            album=self.album,
            art_url=art,
            duration_s=self.duration_s,
            position_s=self.elapsed_s,
            format=self.codec,
            sample_rate=self.sample_rate,
            bit_depth=self.bits,
        )


def takes_precedence(stream: Any, local_np: Any = None) -> bool:
    """True when capstan-stream should override local MPD in UI and transport.

    An actively playing/buffering stream always takes precedence. A paused
    stream stays shown while local MPD is paused or stopped, but yields
    immediately whenever local MPD is actively playing.
    """
    if stream is None or not getattr(stream, "active", False):
        return False
    if getattr(stream, "is_playing", False):
        return True
    local_playing = bool(
        local_np is not None
        and (getattr(local_np, "playing", False) or getattr(local_np, "status", "") == "Playing")
    )
    return not local_playing


def read(path: str | os.PathLike | None = None) -> StreamStatus:
    p = status_path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return StreamStatus()
    if not isinstance(raw, dict):
        return StreamStatus()

    service = str(raw.get("service") or "").strip().lower()
    # A crashed daemon must not leave a "playing" overlay: the status counts only while its PID lives.
    active = bool(raw.get("active")) and service in SERVICES and _pid_alive(_int(raw.get("pid")))
    label = SERVICES.get(service, "")
    return StreamStatus(
        present=True,
        active=active,
        service=service,
        service_label=label if active else "",
        state=str(raw.get("state") or "stopped").strip().lower(),
        track_id=str(raw.get("track_id") or ""),
        title=str(raw.get("title") or ""),
        artist=str(raw.get("artist") or ""),
        album=str(raw.get("album") or ""),
        cover_url=str(raw.get("cover_url") or ""),
        cover_path=str(raw.get("cover_path") or ""),
        codec=str(raw.get("codec") or ""),
        quality=str(raw.get("quality") or ""),
        sample_rate=_int(raw.get("sample_rate")),
        bits=_int(raw.get("bits")),
        channels=_int(raw.get("channels"), 2),
        elapsed_s=_float(raw.get("elapsed_s")),
        duration_s=_float(raw.get("duration_s")),
        queue_index=_int(raw.get("queue_index")),
        queue_len=_int(raw.get("queue_len")),
        error=str(raw.get("error") or ""),
        pid=_int(raw.get("pid")),
        services_rev=_int(raw.get("services_rev")),
    )


def send_command(
    cmd: str,
    *,
    sock: str | os.PathLike | None = None,
    timeout: float = 2.0,
    **extra: Any,
) -> dict[str, Any]:
    """Send a command (pause|resume|next|prev|stop|status|get_queue|play_index|...) to capstan-stream."""
    import socket

    sp = socket_path(sock)
    if not sp.exists():
        return {"ok": False, "error": "capstan-stream socket not found"}
    body: dict[str, Any] = {"cmd": cmd}
    body.update(extra)
    payload = (json.dumps(body) + "\n").encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(sp))
            s.sendall(payload)
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        if buf:
            data = json.loads(buf.decode("utf-8", errors="replace").strip())
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "empty reply"}


def send_command_async(
    cmd: str,
    *,
    on_done: Callable[[dict[str, Any]], None] | None = None,
    sock: str | os.PathLike | None = None,
    timeout: float = 2.0,
    **extra: Any,
) -> None:
    """Non-blocking wrapper around send_command() for GTK UI callbacks.

    Runs the Unix socket round-trip on a daemon thread and delivers any reply
    to ``on_done`` on the GLib main loop (falling back to direct invocation
    when GLib is unavailable in headless unit tests).
    """
    import threading

    def _deliver(rep: dict[str, Any]) -> None:
        if on_done is None:
            return
        try:
            from gi.repository import GLib

            GLib.idle_add(lambda: (on_done(rep), False)[1])
        except Exception:
            on_done(rep)

    def _run() -> None:
        rep = send_command(cmd, sock=sock, timeout=timeout, **extra)
        _deliver(rep)

    threading.Thread(target=_run, name=f"stream-cmd-{cmd}", daemon=True).start()
