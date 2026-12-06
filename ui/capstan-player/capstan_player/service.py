"""capstan-player user service: MPRIS + incremental library scans.

Listens for MPD idle events only. A `database` (or `update`) change
triggers a library rescan; player/mixer/playlist changes refresh MPRIS.
Never polls MPD. Does not open an ALSA device.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import audio_status, libraryops, mpdclient, queueops
from .mpris import UI_BUS_NAME, MPRISService, PlayerState, apply_mpd, file_uri
from capstan_ui import config as _config

IDLE_SUBSYSTEMS = ("player", "mixer", "playlist", "stored_playlist", "database", "update")
UI_UNIT = "capstan-player-ui.service"
SCAN_PROGRESS_MIN_S = 0.25   # ScanProgress signals at most 4 per second

log = logging.getLogger("capstan-player")


def _status_state_error(client) -> tuple[str, str]:
    """One MPD status: playback state and the error field (may be empty)."""
    st = client.command_map("status") or {}
    return (st.get("state") or ""), (st.get("error") or "")


def ui_command(view: str) -> list[str]:
    """How to start capstan-player-ui (CAPSTAN_UI_EXEC overrides, for tests and dev)."""
    raw = _config.get("CAPSTAN_UI_EXEC")
    if raw:
        return raw.split() + [view]
    found = shutil.which("capstan-player-ui")
    if found:
        return [found, view]
    here = Path(__file__).resolve().parents[2] / "capstan-widgets" / "bin" / "capstan-player-ui"
    return [str(here), view]


# Wait this long for org.capstan.PlayerUI after starting the user unit.
NAME_WAIT_S = 6.0
# The UI claims the bus name before it subscribes to ViewRequested; sit
# this long after NameHasOwner before re-emitting the view.
UI_SETTLE_S = 0.2


def _env_exec_override() -> bool:
    """CAPSTAN_UI_EXEC skips the user unit (tests and dev)."""
    return bool(_config.get("CAPSTAN_UI_EXEC"))


def start_ui_unit(run=subprocess.run) -> bool:
    """Start capstan-player-ui.service, no-block. False if skipped or failed."""
    if _env_exec_override():
        return False
    try:
        res = run(
            ["systemctl", "--user", "start", "--no-block", UI_UNIT],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=3, check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def spawn_ui_exec(view: str, popen=subprocess.Popen) -> None:
    """Last-resort direct spawn of capstan-player-ui <view>."""
    popen(
        ui_command(view),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=None,
        start_new_session=True,
    )


def _name_has_owner_sync(bus_name: str = UI_BUS_NAME) -> bool:
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (bus_name,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        return bool(reply.unpack()[0])
    except Exception:
        return False


def wait_for_ui_name_sync(
    timeout: float = NAME_WAIT_S,
    *,
    has_owner=None,
    sleep=time.sleep,
) -> bool:
    """Poll NameHasOwner. For the no-running-loop fallback only."""
    check = has_owner or _name_has_owner_sync
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        sleep(0.05)


def spawn_ui(
    view: str,
    popen=subprocess.Popen,
    run=subprocess.run,
    *,
    has_owner=None,
    wait_name=None,
    emit=None,
    sleep=time.sleep,
) -> str:
    """Start the user unit, wait for org.capstan.PlayerUI, then re-emit the view.

    A direct exec of capstan-player-ui is the last resort: when the unit
    cannot be started or the bus name never appears, or when
    CAPSTAN_UI_EXEC overrides the unit (tests and dev).
    Never start the unit and a second process at the same time — the two
    would race for the GApplication name, the exec would win, and the
    unit's --hidden process would become the remote instance, forward,
    and exit 0, leaving a stray PlayerUI outside the unit.
    """
    if _env_exec_override():
        spawn_ui_exec(view, popen=popen)
        return "exec"
    owned = bool(has_owner()) if has_owner is not None else _name_has_owner_sync()
    started = False
    if not owned:
        started = start_ui_unit(run=run)
        if started:
            if wait_name is not None:
                owned = bool(wait_name())
            else:
                owned = wait_for_ui_name_sync(
                    NAME_WAIT_S,
                    has_owner=has_owner,
                    sleep=sleep,
                )
    if owned:
        if emit is not None:
            emit(view)
        return "unit" if started else "running"
    spawn_ui_exec(view, popen=popen)
    return "exec"


def _path_cfg() -> dict[str, str]:
    return mpdclient.load_path_conf()


def _command_client(socket_path: str | None, host: str | None, port: int | None) -> mpdclient.MPDClient:
    return mpdclient.MPDClient(socket_path=socket_path, host=host, port=port, timeout=2.0).connect()


def _art_url_for(path: str, music_dir: str | None = None) -> str:
    """Resolve mpris:artUrl from the pre-scaled thumbnail cache, if indexed."""
    if not path:
        return ""
    candidates = [path]
    if music_dir and not os.path.isabs(path):
        candidates.insert(0, str(Path(music_dir) / path))
    try:
        from capstan_library.index import LibraryIndex
        from capstan_library.thumbs import thumb_path
    except ImportError:
        return ""
    try:
        idx = LibraryIndex()
    except Exception:
        return ""
    try:
        for cand in candidates:
            rec = idx.track_by_path(cand)
            if rec and rec.get("art_hash"):
                thumb = thumb_path(rec["art_hash"], size=256, cache=idx.art_cache)
                if thumb:
                    return file_uri(thumb)
        # Last resort: extract once if the track is not in the index yet.
        from capstan_library.art import embedded_pictures, folder_cover, pick_picture, sniff_mime
        from capstan_library.thumbs import ensure_thumbs

        for cand in candidates:
            if not os.path.isfile(cand):
                continue
            pics = embedded_pictures(cand)
            picked = pick_picture(pics)
            data, mime = (picked or (b"", ""))
            if not data:
                cover = folder_cover(cand)
                if cover:
                    try:
                        data = Path(cover).read_bytes()
                        mime = sniff_mime(data)
                    except OSError:
                        data = b""
            if data:
                info = ensure_thumbs(data, mime, cache=idx.art_cache)
                thumbs = info.get("thumbs") or {}
                thumb = thumbs.get(256) or thumbs.get(96)
                if thumb:
                    return file_uri(thumb)
    finally:
        try:
            idx.close()
        except Exception:
            pass
    return ""


class PlayerRuntime:
    def __init__(
        self,
        socket_path: str | None = None,
        host: str | None = None,
        port: int | None = None,
        music_dir: str | None = None,
        roots: list[str] | None = None,
        scan_on_start: bool = True,
    ) -> None:
        self.socket_path = socket_path
        self.host = host
        self.port = port
        self.music_dir = music_dir
        self.roots = roots
        self.scan_on_start = scan_on_start
        self.state = PlayerState()
        self.mpris = MPRISService(self.state, self.transport, self.seek_us, api=self, launch=self.launch_ui)
        self._cmd: mpdclient.MPDClient | None = None
        self._idle: mpdclient.MPDClient | None = None
        # The command connection is shared by D-Bus calls (loop thread) and
        # refresh() (worker thread); one request at a time.
        self._lock = threading.RLock()
        self._bus = None
        self.spawn = spawn_ui
        self.start_unit = start_ui_unit
        self.spawn_exec = spawn_ui_exec
        self.ui_settle_s = UI_SETTLE_S

    def _connect_cmd(self) -> mpdclient.MPDClient:
        if self._cmd is None or self._cmd._sock is None:
            self._cmd = _command_client(self.socket_path, self.host, self.port)
        return self._cmd

    def _with_client(self, fn):
        with self._lock:
            client = self._connect_cmd()
            try:
                return fn(client)
            except mpdclient.MPDError as exc:
                if "ACK" not in str(exc):
                    self._cmd = None  # connection problem: reconnect next time
                raise

    # --- queue / playlist API used by org.capstan.Player -------------------

    def get_queue(self):
        return self._with_client(queueops.get_queue)

    def _gate(self) -> None:
        """Refuse to start playback when the user muted, or when a present
        route is off/none. Read-only: never mutes, unmutes or sets volume."""
        st = audio_status.read()
        if not st.can_play:
            raise queueops.OpError(st.play_block_message or st.message)

    def _stop_stream_for_local_play(self) -> None:
        """Stop an active (playing or paused) optional capstan-stream before local MPD play.

        Clears stream.json and releases the DAC synchronously so MPD never races on ALSA
        and the player / mini-player UI immediately follows local playback.
        """
        try:
            from capstan_player import stream_status
        except Exception:
            return
        st = stream_status.read()
        if not st.active:
            return
        rep = stream_status.send_command("stop", timeout=2.0)
        log.info("local playback: stopped capstan-stream (state=%s) ok=%s", st.state, rep.get("ok"))

    def play_position(self, pos: int):
        self._gate()
        self._stop_stream_for_local_play()
        return self._with_client(lambda c: queueops.play_position(c, pos))

    def remove_position(self, pos: int):
        return self._with_client(lambda c: queueops.remove_position(c, pos))

    def clear_queue(self):
        return self._with_client(lambda c: queueops.clear_queue(c))

    # --- library view API (capstan library DB + MPD stored playlists) -------

    def _music_dir(self) -> str:
        return (self.music_dir or _config.get("CAPSTAN_MUSIC_DIR")
                or queueops.mpd_music_dir())

    def _with_index(self, fn):
        from capstan_library.index import LibraryIndex

        with LibraryIndex(roots=self.roots) as idx:
            return fn(idx)

    def library_albums(self):
        return self._with_index(libraryops.library_albums)

    def library_artists(self):
        return self._with_index(libraryops.library_artists)

    def library_tracks(self):
        return self._with_index(lambda idx: libraryops.library_tracks(idx, self._music_dir()))

    def artist_page(self, name: str):
        from capstan_library.notes import load_album

        return self._with_index(lambda idx: libraryops.artist_page(idx, name, self._music_dir(), load_album))

    def album_page(self, artist: str, title: str):
        return self._with_index(lambda idx: libraryops.album_page(idx, artist, title, self._music_dir()))

    def playlists(self):
        return self._with_index(lambda idx: self._with_client(
            lambda c: libraryops.playlists(c, idx, self._music_dir())))

    def playlist_page(self, name: str):
        return self._with_index(lambda idx: self._with_client(
            lambda c: libraryops.playlist_page(c, idx, name, self._music_dir())))

    def play_album(self, artist: str, title: str, start_file: str = "", shuffle: bool = False):
        self._gate()
        page = self.album_page(artist, title)
        items = page["tracks_list"]
        if start_file:
            start = next((i for i, t in enumerate(items) if start_file in (t["file"], t["path"])), 0)
        else:  # play bar: from the first track this player can play
            start = next((i for i, t in enumerate(items) if t.get("playable")), 0)
        self._stop_stream_for_local_play()
        return self._with_client(lambda c: libraryops.play_list(c, items, start, shuffle))

    def play_playlist(self, name: str, index: int = 0, shuffle: bool = False):
        self._gate()
        items = self.playlist_page(name)["tracks"]
        self._stop_stream_for_local_play()
        return self._with_client(lambda c: libraryops.play_list(c, items, int(index), shuffle))

    def enqueue(self, uri: str, where: str):
        return self._with_client(lambda c: queueops.enqueue(c, uri, where))

    def list_playlists(self):
        return self._with_client(queueops.list_playlists)

    def add_to_playlist(self, name: str, uri: str, create: bool = False):
        return self._with_client(lambda c: queueops.add_to_playlist(c, name, uri, create))

    def is_favorite(self, uri: str):
        return self._with_client(lambda c: queueops.is_favorite(c, uri))

    def toggle_favorite(self, uri: str):
        return self._with_client(lambda c: queueops.toggle_favorite(c, uri))

    def album_tracks(self):
        return self._with_client(queueops.album_tracks)

    def lyrics(self):
        return self._with_client(lambda c: queueops.lyrics_for(c, self.music_dir))

    # --- full-screen UI ---------------------------------------------------------

    def launch_ui(self, view: str) -> None:
        """Start capstan-player-ui unless it already owns its bus name (then it raises itself)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            try:
                self.spawn(view, emit=self._emit_view)
            except TypeError:
                self.spawn(view)
            return
        loop.create_task(self._ensure_ui(view))

    def _emit_view(self, view: str) -> None:
        """Re-emit ViewRequested so a UI that came up after OpenView still shows."""
        try:
            capstan = getattr(getattr(self, "mpris", None), "capstan", None)
            if capstan is not None:
                capstan.ViewRequested(view)
        except Exception as exc:
            log.warning("could not re-emit ViewRequested: %s", exc)

    async def _ensure_ui(self, view: str) -> None:
        if await self._ui_running():
            # OpenView already emitted ViewRequested; the running UI heard it.
            return
        if _env_exec_override():
            await asyncio.to_thread(self.spawn_exec, view)
            return
        started = await asyncio.to_thread(self.start_unit)
        appeared = await self._wait_for_ui(NAME_WAIT_S) if started else False
        if appeared:
            settle = max(0.0, float(getattr(self, "ui_settle_s", UI_SETTLE_S) or 0))
            if settle:
                await asyncio.sleep(settle)
            if await self._ui_running():
                self._emit_view(view)
                return
        await asyncio.to_thread(self.spawn_exec, view)

    async def _wait_for_ui(self, timeout: float = NAME_WAIT_S) -> bool:
        """Wait for org.capstan.PlayerUI without blocking the asyncio loop."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, timeout)
        while True:
            if await self._ui_running():
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.05)

    async def _ui_running(self) -> bool:
        if self._bus is None:
            return False
        try:
            from dbus_next import Message

            reply = await self._bus.call(Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="NameHasOwner",
                signature="s",
                body=[UI_BUS_NAME],
            ))
            return bool(reply.body and reply.body[0])
        except Exception:
            return False

    def transport(self, action: str, source: str | None = None) -> None:
        with self._lock:
            self._transport(action, source=source)

    def _playback_word(self) -> str:
        playback = getattr(self.state, "playback", "Stopped")
        return {"Playing": "play", "Paused": "pause", "Stopped": "stop"}.get(playback, "stop")

    def _log_transport(
        self,
        source: str | None,
        action: str,
        before: str,
        after: str,
        error: str,
        suppressed: str | None = None,
    ) -> None:
        origin = (source or "").strip() or "player"
        line = f"transport: {origin} {action} {before}->{after} error={error!r}"
        if suppressed is not None:
            line += f" suppressed={suppressed!r}"
        log.info(line)

    def _stream_transport(self, key: str, source: str | None) -> bool:
        """While the optional capstan-stream daemon is active (live PID, active stream), transport (screen and
        hardware keys via MPRIS) goes to it instead of MPD, so a key press never starts MPD on the busy DAC.
        Without capstan-stream this is a cheap no-op (one missing-file stat)."""
        try:
            from capstan_player import stream_status
        except Exception:
            return False
        st = stream_status.read()
        if not st.active:
            return False
        playback_fn = getattr(self, "_playback_word", None)
        if not st.is_playing and callable(playback_fn) and playback_fn() == "play":
            return False
        cmd = {
            "toggle": "pause" if st.is_playing else "resume",
            "play": "resume",
            "pause": "pause",
            "next": "next",
            "previous": "prev",
            "prev": "prev",
            "stop": "stop",
        }.get(key)
        if cmd is None:
            return False
        if key == "play" and st.is_playing:
            return True  # already playing: nothing to send
        if cmd == "resume":
            # Same audio gate as MPD playback: never resume a stream while capstan-audio-route blocks play.
            gate = audio_status.read()
            if not gate.can_play:
                log.info("transport: %s %s -> capstan-stream suppressed: %s", (source or "player").strip(), key,
                         gate.play_block_message or gate.message or "")
                return True
        rep = stream_status.send_command(cmd)
        log.info("transport: %s %s -> capstan-stream %s ok=%s", (source or "player").strip(), key, cmd,
                 rep.get("ok"))
        return True

    def _transport(self, action: str, source: str | None = None) -> None:
        act = (action or "").strip()
        client = self._connect_cmd()
        if act.startswith("volume "):
            # Volume and mute belong to capstan-audio-route; the player never sets them.
            log.info("ignored %r: volume is owned by capstan-audio-route", act)
            return
        alias = {
            "prev": "previous",
            "toggle": None,
            "play": "play",
            "pause": "pause",
            "next": "next",
            "previous": "previous",
            "stop": "stop",
        }
        key = act.lower()
        if key not in alias:
            raise mpdclient.MPDError(f"unknown transport action: {action!r}")
        if self._stream_transport(key, source):
            return

        planned = ""
        before, error = self._playback_word(), ""
        send: tuple[str, ...] | None = None

        if key in ("toggle", "play"):
            # Already required for the toggle/play decision; reuse as "before".
            before, error = _status_state_error(client)
            gate = audio_status.read()
            if key == "toggle" and before == "play":
                planned = "pause 1"
                send = ("pause", "1")
            elif before != "play" and not gate.can_play:
                # Starting playback: ask capstan-audio-route's status first (read-only).
                planned = "pause 0" if before == "pause" else "play"
                self._log_transport(
                    source, planned, before, before, error,
                    suppressed=gate.play_block_message or gate.message or "",
                )
                return
            elif before == "pause":
                planned = "pause 0"
                send = ("pause", "0")
            elif before != "play":
                planned = "play"
                send = ("play",)
            else:
                planned = "play"
        elif key == "pause":
            planned = "pause 1"
            send = ("pause", "1")
        elif alias[key] in ("next", "previous"):
            planned = "prev" if alias[key] == "previous" else "next"
            send = (alias[key],)
        else:
            planned = "stop"
            send = (alias[key],)

        if send:
            try:
                client.command(*send)
            except mpdclient.MPDError as exc:
                if planned not in ("next", "prev") or "Not playing" not in str(exc):
                    raise
        if send:
            after, _after_err = _status_state_error(client)
        else:
            after = before
        self._log_transport(source, planned, before, after, error)

    def seek_us(self, position_us: int) -> None:
        # MPD seekcur accepts seconds as a float.
        seconds = max(0.0, position_us / 1_000_000)
        with self._lock:
            self._connect_cmd().command("seekcur", f"{seconds:.3f}")

    def _note_play(self, state: PlayerState | dict[str, Any]) -> None:
        """Count a play at 50% or 4 minutes, once per listen. Never opens ALSA."""
        try:
            from capstan_library.index import LibraryIndex
        except ImportError:
            return
        if isinstance(state, PlayerState):
            path = state.file or ""
            pos = state.live_position_us() / 1_000_000
            dur = state.duration_us / 1_000_000
        else:
            path = state.get("file") or state.get("path") or ""
            pos = float(state.get("position_s") or 0)
            dur = float(state.get("duration_s") or 0)
        prev = getattr(self, "_last_play", {"path": "", "position_s": 0.0, "duration_s": 0.0})
        session = getattr(self, "_play_session", None)
        if session is None:
            self._play_session = session = set()
        try:
            with LibraryIndex(roots=self.roots) as idx:
                if prev.get("path") and prev["path"] != path:
                    idx.maybe_count_play(prev["path"], prev["position_s"], prev["duration_s"], session)
                    session.discard(prev["path"])
                if path:
                    idx.maybe_count_play(path, pos, dur, session)
        except Exception:
            return
        self._last_play = {"path": path, "position_s": pos, "duration_s": dur}

    def refresh(self) -> tuple[list[str], bool]:
        with self._lock:
            client = self._connect_cmd()
            status = client.command_map("status")
            song = client.command_map("currentsong")
        path = song.get("file") or ""
        art = _art_url_for(path, self.music_dir)
        changed = apply_mpd(self.state, status, song, _path_cfg(), art_url=art)
        self._note_play(self.state)
        return changed

    # --- library scans ----------------------------------------------------
    # One scan at a time (self._scan_lock). A scan asked for while one runs
    # (MPD `database` idle event, a pull-to-refresh) is coalesced: the
    # running scan does one more incremental pass at the end. Scans read the
    # music roots only; they write the index, stats.json and the art cache
    # under the user's data/cache dirs (refuse_write guards those paths).

    def _scan_init(self) -> None:
        if not hasattr(self, "_scan_lock"):
            self._scan_lock = threading.Lock()
            self._scan_again = False
            self._scan_state = {"running": False, "done": 0, "total": 0, "changed": 0, "manual": False}
            self._scan_emit_t = 0.0

    def scan_state(self) -> dict[str, Any]:
        self._scan_init()
        return dict(self._scan_state)

    def _emit(self, fn, *args) -> None:
        """Run a D-Bus signal emit on the service loop (scans run in threads)."""
        loop = getattr(self, "_loop", None)
        try:
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(lambda: fn(*args))
            else:
                fn(*args)
        except Exception:
            log.debug("signal emit failed", exc_info=True)

    def _progress(self, done: int, total: int, changed: int) -> None:
        st = self._scan_state
        st.update(done=int(done), total=int(total), changed=int(changed))
        now = time.monotonic()
        final = done >= total
        if final or now - self._scan_emit_t >= SCAN_PROGRESS_MIN_S:
            self._scan_emit_t = now
            self._emit(self.mpris.capstan.ScanProgress, int(done), int(total), True)

    def _scan_once(self) -> dict[str, Any] | None:
        try:
            from capstan_library.index import LibraryIndex
        except ImportError:
            return None
        with LibraryIndex(roots=self.roots) as idx:
            return idx.scan(self.roots, progress=self._progress,
                            publish=lambda _stats: self._emit(self.mpris.capstan.LibraryChanged))

    def rescan(self, manual: bool = False) -> dict[str, Any] | None:
        """Scan now in this thread, unless a scan already runs (then it is
        coalesced and this returns None at once, so the MPD idle loop never
        waits behind a long scan)."""
        self._scan_init()
        if not self._scan_lock.acquire(blocking=False):
            self._scan_again = True
            return None
        result = None
        try:
            self._scan_state.update(running=True, done=0, total=0, changed=0, manual=bool(manual))
            self._emit(self.mpris.capstan.ScanProgress, 0, 0, True)
            while True:
                self._scan_again = False
                result = self._scan_once()
                if result is not None and (result.get("cache_misses") or result.get("removed")
                                           or self._scan_state.get("changed")):
                    self._emit(self.mpris.capstan.LibraryChanged)
                if not self._scan_again:
                    break
        except Exception:
            log.warning("library scan failed", exc_info=True)
        finally:
            st = self._scan_state
            st["running"] = False
            self._scan_lock.release()
            self._emit(self.mpris.capstan.ScanProgress, int(st["total"]), int(st["total"]), False)
        return result

    def start_rescan(self) -> str:
        """Pull-to-refresh: start a background scan. "started", or "busy"
        while one runs (rate limit: a pull during a scan is ignored). Also
        asks MPD (its own `update` command, nothing else) to refresh its
        database so new files are playable; MPD's resulting `database` idle
        event is coalesced into this scan."""
        self._scan_init()
        if self._scan_lock.locked() or self._scan_state.get("running"):
            return "busy"
        try:
            self._with_client(lambda c: c.command("update"))
        except Exception as exc:  # MPD away: the index scan still runs
            log.info("MPD update not sent: %s", exc)
        t = threading.Thread(target=self.rescan, kwargs={"manual": True}, name="capstan-rescan", daemon=True)
        self._scan_thread = t
        t.start()
        return "started"

    async def run(self) -> None:
        from dbus_next.aio import MessageBus

        bus = await MessageBus().connect()
        self._bus = bus
        self._loop = asyncio.get_running_loop()
        await self.mpris.export(bus)

        if self.scan_on_start:
            await asyncio.to_thread(self.rescan)

        # Initial MPRIS snapshot (event-driven thereafter).
        try:
            changed, qchanged = await asyncio.to_thread(self.refresh)
            self.mpris.notify(changed or ["PlaybackStatus", "Metadata", "Volume"], qchanged or True)
        except mpdclient.MPDError as exc:
            print(f"capstan-player: MPD not ready yet: {exc}", file=sys.stderr)

        while True:
            try:
                if self._idle is None or self._idle._sock is None:
                    self._idle = mpdclient.MPDClient(
                        socket_path=self.socket_path,
                        host=self.host,
                        port=self.port,
                        timeout=None,
                    ).connect()
                changed_subs = await asyncio.to_thread(self._idle.idle, *IDLE_SUBSYSTEMS)
            except mpdclient.MPDError as exc:
                print(f"capstan-player: MPD idle lost: {exc}", file=sys.stderr)
                self._idle = None
                self._cmd = None
                await asyncio.sleep(1.0)  # reconnect backoff, not a status poll
                continue

            if any(s in changed_subs for s in ("database", "update")):
                await asyncio.to_thread(self.rescan)
            if "playlist" in changed_subs:
                self.mpris.capstan.QueueChanged()
            if "stored_playlist" in changed_subs:
                self.mpris.capstan.PlaylistsChanged()
            if any(s in changed_subs for s in ("player", "mixer", "playlist")) or not changed_subs:
                try:
                    props, qchanged = await asyncio.to_thread(self.refresh)
                    self.mpris.notify(props, qchanged, seeked="player" in changed_subs and "seek" in "".join(changed_subs))
                    if "player" in changed_subs:
                        # Seeking is reported as `player`; emit Seeked when position jumped
                        # while already playing the same track. notify() already got props.
                        pass
                except mpdclient.MPDError as exc:
                    print(f"capstan-player: MPD refresh failed: {exc}", file=sys.stderr)
                    self._cmd = None


def install_theme_signal() -> None:
    """`capstan-theme set` sends SIGUSR1 to capstan-player.service (THEMES.md).
    The service draws nothing, so it only notes it; without a handler the
    default action would terminate the player."""
    import signal

    def _on_usr1(_sig, _frame) -> None:  # noqa: ANN001
        log.info("theme changed; nothing to redraw in the service")

    try:
        signal.signal(signal.SIGUSR1, _on_usr1)
    except (ValueError, OSError, AttributeError):  # not the main thread / no SIGUSR1
        pass


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="AM2 player service (MPRIS + library index)")
    p.add_argument("--socket", help="MPD Unix socket")
    p.add_argument("--host", help="MPD TCP host")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--root", action="append", dest="roots", help="Library root (repeatable)")
    p.add_argument("--music-dir", help="MPD music_directory, for relative song paths")
    p.add_argument("--no-scan", action="store_true", help="Do not scan on startup")
    args = p.parse_args(argv)
    install_theme_signal()
    runtime = PlayerRuntime(
        socket_path=args.socket or _config.get("CAPSTAN_MPD_SOCKET"),
        host=args.host or _config.get("CAPSTAN_MPD_HOST"),
        port=args.port,
        music_dir=args.music_dir,
        roots=args.roots,
        scan_on_start=not args.no_scan,
    )
    try:
        asyncio.run(runtime.run())
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
