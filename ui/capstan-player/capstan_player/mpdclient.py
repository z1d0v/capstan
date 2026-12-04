#!/usr/bin/env python3
"""Tiny MPD client and status mapper for the Capstan player tile.

Talks the MPD protocol over a Unix socket or TCP. Stdlib only.
Never opens an ALSA device, never starts MPD, never starts playback.
idle() blocks on MPD events; callers must not poll.

If a command (including idle) hits a stale connection — BrokenPipe,
reset, abort, timeout, a send OSError, or EOF — the client closes,
reconnects (reads the OK MPD greeting again) and retries the command
exactly once.
"""
from __future__ import annotations

import errno
import os
import socket
from pathlib import Path
from typing import Any
from capstan_ui import config as _config

DEFAULT_SOCKET = os.path.expanduser("~/.config/capstan-player/mpd.socket")
PATH_CONF = os.path.expanduser("~/.config/capstan-player/path.conf")

_EXT_CODEC = {
    ".flac": "FLAC",
    ".dsf": "DSF",
    ".dff": "DFF",
    ".wav": "WAV",
    ".aiff": "AIFF",
    ".aif": "AIFF",
    ".mp3": "MP3",
    ".m4a": "M4A",
    ".alac": "ALAC",
    ".ogg": "OGG",
    ".oga": "OGG",
    ".opus": "OPUS",
    ".wv": "WavPack",
    ".ape": "APE",
    ".wma": "WMA",
    ".aax": "AAX",
}


class MPDError(Exception):
    """Protocol or connection error. Never used to signal audio-path issues."""


# Connection deaths that should close, reconnect, and retry once.
_STALE_ERRNO = {
    errno.EPIPE,
    errno.ECONNRESET,
    errno.ECONNABORTED,
    errno.ETIMEDOUT,
    errno.ESHUTDOWN,
    errno.ENOTCONN,
    errno.ECONNREFUSED,
    errno.EIO,
    errno.EHOSTUNREACH,
    errno.ENETUNREACH,
}


def _is_stale(exc: BaseException) -> bool:
    """True when a command failed because the MPD connection is dead."""
    if isinstance(exc, MPDError):
        msg = str(exc).lower()
        return "connection closed" in msg or "not connected" in msg
    if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
                        TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, (InterruptedError, BlockingIOError, FileNotFoundError,
                        PermissionError, IsADirectoryError)):
        return False
    if isinstance(exc, OSError):
        if exc.errno in _STALE_ERRNO:
            return True
        # Some socket send failures arrive as a bare OSError with no errno.
        return exc.errno is None
    return False


def _env_socket() -> str | None:
    v = _config.get("CAPSTAN_MPD_SOCKET")
    return v if v else None


def _env_host() -> tuple[str, int] | None:
    host = _config.get("CAPSTAN_MPD_HOST")
    if not host:
        return None
    port = int(_config.get("CAPSTAN_MPD_PORT") or "6600")
    return host, port


def default_targets() -> list[tuple[str, Any]]:
    """Connection targets, in order. Socket wins if the path exists."""
    out: list[tuple[str, Any]] = []
    env_sock = _env_socket()
    if env_sock:
        out.append(("unix", env_sock))
    env_tcp = _env_host()
    if env_tcp:
        out.append(("tcp", env_tcp))
    if not env_sock:
        for cand in (
            DEFAULT_SOCKET,
            os.path.expanduser("~/.cache/capstan-player/mpd.socket"),
            os.path.expanduser("~/.config/mpd/socket"),
        ):
            if os.path.exists(cand):
                out.append(("unix", cand))
                break
    return out


class MPDClient:
    def __init__(
        self,
        socket_path: str | None = None,
        host: str | None = None,
        port: int | None = None,
        timeout: float = 2.0,
    ) -> None:
        self.socket_path = socket_path
        self.host = host
        self.port = 6600 if port is None else port
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._fp = None

    def connect(self) -> "MPDClient":
        self.close()
        last_err: Exception | None = None
        targets: list[tuple[str, Any]] = []
        if self.socket_path:
            targets.append(("unix", self.socket_path))
        elif self.host:
            targets.append(("tcp", (self.host, self.port)))
        else:
            targets = default_targets()
        if not targets:
            raise MPDError("no MPD socket or host configured")
        for kind, dest in targets:
            try:
                if kind == "unix":
                    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    sock.settimeout(self.timeout)
                    sock.connect(dest)
                else:
                    sock = socket.create_connection(dest, timeout=self.timeout)
                    sock.settimeout(self.timeout)
                fp = sock.makefile("rwb")
                greeting = fp.readline().decode("utf-8", "replace")
                if not greeting.startswith("OK"):
                    sock.close()
                    raise MPDError(f"bad MPD greeting: {greeting.strip()!r}")
                self._sock = sock
                self._fp = fp
                return self
            except (OSError, MPDError) as exc:
                last_err = exc
                continue
        raise MPDError(f"cannot connect to MPD: {last_err}")

    def close(self) -> None:
        if self._fp is not None:
            try:
                self._fp.close()
            except OSError:
                pass
            self._fp = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> "MPDClient":
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _write(self, line: str) -> None:
        if self._fp is None:
            raise MPDError("not connected")
        try:
            self._fp.write((line + "\n").encode("utf-8"))
            self._fp.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
                TimeoutError, socket.timeout):
            raise
        except OSError as exc:
            # "OSError on send": a dead socket during write/flush.
            raise OSError(exc.errno, f"MPD send failed: {exc}") from exc

    def _read_response(self) -> list[str]:
        if self._fp is None:
            raise MPDError("not connected")
        lines: list[str] = []
        while True:
            raw = self._fp.readline()
            if not raw:
                raise MPDError("MPD connection closed")
            text = raw.decode("utf-8", "replace").rstrip("\r\n")
            if text == "OK" or text.startswith("OK "):
                return lines
            if text.startswith("ACK"):
                raise MPDError(text)
            lines.append(text)

    def _command_once(self, *parts: str) -> list[str]:
        def quote(p: str) -> str:
            if p == "" or any(c in p for c in ' \t"\'\n'):
                return '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'
            return p

        self._write(" ".join(quote(p) for p in parts))
        return self._read_response()

    def _with_retry(self, fn, *args):
        """Run fn(*args); on a stale connection, reconnect and retry once."""
        try:
            return fn(*args)
        except Exception as exc:
            if not _is_stale(exc):
                raise
            self.close()
            try:
                self.connect()
            except Exception as exc2:
                raise MPDError(f"reconnect failed: {exc2}") from exc2
            try:
                return fn(*args)
            except MPDError:
                raise
            except Exception as exc3:
                raise MPDError(str(exc3)) from exc3

    def command(self, *parts: str) -> list[str]:
        return self._with_retry(self._command_once, *parts)

    def command_blocks(self, *parts: str, start_key: str = "file") -> list[dict[str, str]]:
        """Split a multi-item reply (listallinfo, playlistinfo) into dicts."""
        blocks: list[dict[str, str]] = []
        cur: dict[str, str] = {}
        key_l = start_key.lower()
        for line in self.command(*parts):
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k == key_l and cur:
                blocks.append(cur)
                cur = {}
            cur[k] = v
        if cur:
            blocks.append(cur)
        return blocks

    def command_map(self, *parts: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in self.command(*parts):
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            out[key.strip().lower()] = val.strip()
        return out

    def idle(self, *subsystems: str, timeout: float | None = None) -> list[str]:
        """Block until MPD reports a change. timeout=None waits forever.

        A dropped connection reconnects and re-issues idle exactly once.
        The idle timeout is re-applied on the new socket before that retry.
        """
        def once() -> list[str]:
            if self._sock is None:
                raise MPDError("not connected")
            self._sock.settimeout(timeout)
            return self._command_once("idle", *subsystems) if subsystems else self._command_once("idle")

        try:
            lines = self._with_retry(once)
        finally:
            if self._sock is not None:
                try:
                    self._sock.settimeout(self.timeout)
                except OSError:
                    pass
        changed: list[str] = []
        for line in lines:
            if line.lower().startswith("changed:"):
                changed.append(line.split(":", 1)[1].strip().lower())
        return changed

    def noidle(self) -> list[str]:
        """Cancel a pending idle on this connection. Safe if not idling."""
        try:
            return self.command("noidle")
        except MPDError:
            return []



def available(
    socket_path: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> bool:
    try:
        with MPDClient(socket_path=socket_path, host=host, port=port, timeout=1.0):
            return True
    except MPDError:
        return False


def parse_audio(audio: str | None) -> dict[str, Any]:
    """Parse MPD's '96000:24:2' or 'dsd64:2' status field."""
    info: dict[str, Any] = {}
    raw = (audio or "").strip().lower()
    if not raw:
        return info
    parts = raw.split(":")
    first = parts[0]
    if first.startswith("dsd"):
        # dsd64, dsd128, dsd256, dsd512
        tag = first.upper()
        if tag == "DSD":
            tag = "DSD64"
        info["dsd"] = tag
        return info
    try:
        rate = int(first)
        if rate > 0:
            info["rate_hz"] = rate
    except ValueError:
        pass
    if len(parts) >= 2:
        try:
            depth = int(parts[1])
            if depth > 0:
                info["bit_depth"] = depth
        except ValueError:
            pass
    return info


def codec_from_file(path: str, format_tag: str | None = None) -> str:
    ext = Path(path or "").suffix.lower()
    if ext in _EXT_CODEC:
        return _EXT_CODEC[ext]
    # MPD Format is usually rate:bits:ch, not a codec name.
    tag = (format_tag or "").strip()
    if tag and ":" not in tag and " " not in tag:
        return tag.upper()
    return ""


def load_path_conf(path: str | None = None) -> dict[str, str]:
    cfg = {"stage": "a", "pcm": "", "jack": ""}
    p = Path(path or _config.get("CAPSTAN_PATH_CONF") or PATH_CONF)
    if not p.is_file():
        return cfg
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip().lower(), v.strip()
            if k in cfg or k in {"stage", "pcm", "jack"}:
                cfg[k] = v
    except OSError:
        pass
    return cfg


def _hms_pair(blob: str) -> tuple[float, float] | None:
    if ":" not in blob:
        return None
    a, b = blob.split(":", 1)
    try:
        return float(a), float(b)
    except ValueError:
        return None


def map_state(
    status: dict[str, str],
    song: dict[str, str],
    path_cfg: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Map MPD status + currentsong to the player.py state fields."""
    cfg = path_cfg if path_cfg is not None else load_path_conf()
    stage = (cfg.get("stage") or "a").lower()
    if stage in {"b", "stage-b", "stage_b"}:
        stage = "b"
    else:
        stage = "a"

    title = song.get("title") or ""
    if not title:
        f = song.get("file") or ""
        title = Path(f).stem if f else ""

    state: dict[str, Any] = {
        "playing": (status.get("state") or "") == "play",
        "title": title,
        "artist": song.get("artist") or "",
        "album": song.get("album") or "",
        "codec": codec_from_file(song.get("file") or "", song.get("format")),
        "pcm": cfg.get("pcm") or "",
        "jack": cfg.get("jack") or "",
        "bit_perfect": stage == "b",
        "status": "bit-perfect" if stage == "b" else "pulse",
        "position_s": 0,
        "duration_s": 0,
        "art": None,
        "stage": stage,
        "note": (
            "Stage B: MPD bit-perfect ALSA hw: (hardware volume, DSP off)."
            if stage == "b"
            else "Stage A: MPD in the proot guest (Pulse or null output; no ALSA hw:)."
        ),
    }

    audio = parse_audio(status.get("audio") or song.get("format"))
    # song format is the source; status audio is the output. After SE-path
    # conversion, audio looks like 352800:32:2 while format stays dsd64:2.
    source = parse_audio(song.get("format"))
    if "dsd" in audio:
        state["dsd"] = audio["dsd"]
        if not state["codec"]:
            state["codec"] = audio["dsd"]
    elif "dsd" in source:
        state["dsd"] = source["dsd"]
        if not state["codec"]:
            state["codec"] = source["dsd"]
    if "rate_hz" in audio:
        state["rate_hz"] = audio["rate_hz"]
    if "bit_depth" in audio:
        state["bit_depth"] = audio["bit_depth"]

    elapsed = status.get("elapsed")
    duration = status.get("duration") or song.get("duration") or song.get("time")
    if elapsed:
        try:
            state["position_s"] = float(elapsed)
        except ValueError:
            pass
    if duration:
        try:
            state["duration_s"] = float(duration)
        except ValueError:
            pair = _hms_pair(str(duration))
            if pair:
                state["duration_s"] = pair[1] if ":" in str(duration) else pair[0]
    pair = _hms_pair(status.get("time") or "")
    if pair:
        if not elapsed:
            state["position_s"] = pair[0]
        if not state["duration_s"]:
            state["duration_s"] = pair[1]
    return state



def idle_state(path_cfg: dict[str, str] | None = None) -> dict[str, Any]:
    """Empty now-playing state when MPD is up but nothing is queued."""
    cfg = path_cfg if path_cfg is not None else load_path_conf()
    stage = (cfg.get("stage") or "a").lower()
    if stage in {"b", "stage-b", "stage_b"}:
        stage = "b"
    else:
        stage = "a"
    return {
        "version": 1,
        "playing": False,
        "title": "",
        "artist": "",
        "album": "",
        "codec": "",
        "rate_hz": 0,
        "bit_depth": 0,
        "pcm": cfg.get("pcm") or "",
        "jack": cfg.get("jack") or "",
        "bit_perfect": stage == "b",
        "status": "bit-perfect" if stage == "b" else "pulse",
        "position_s": 0,
        "duration_s": 0,
        "art": None,
        "stage": stage,
        "note": (
            "Stage B: MPD bit-perfect ALSA hw: (hardware volume, DSP off)."
            if stage == "b"
            else "Stage A: MPD in the proot guest (Pulse or null output; no ALSA hw:)."
        ),
        "peaks": [],
    }


def fetch(
    socket_path: str | None = None,
    host: str | None = None,
    port: int | None = None,
    path_cfg: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Return mapped state, or None if MPD is not reachable."""
    try:
        with MPDClient(socket_path=socket_path, host=host, port=port) as c:
            status = c.command_map("status")
            song = c.command_map("currentsong")
            return map_state(status, song, path_cfg)
    except MPDError:
        return None


def transport(
    action: str,
    socket_path: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> None:
    """Send a transport command to MPD. Raises MPDError if unreachable."""
    act = (action or "").strip().lower()
    alias = {
        "prev": "previous",
        "toggle": None,
        "play": "play",
        "pause": "pause",
        "next": "next",
        "previous": "previous",
        "stop": "stop",
    }
    if act not in alias:
        raise MPDError(f"unknown transport action: {action!r}")
    with MPDClient(socket_path=socket_path, host=host, port=port) as c:
        if act == "toggle":
            state = (c.command_map("status").get("state") or "")
            if state == "play":
                c.command("pause", "1")
            else:
                c.command("pause", "0") if state == "pause" else c.command("play")
        elif act == "pause":
            c.command("pause", "1")
        elif act == "play":
            c.command("play")
        else:
            c.command(alias[act])
