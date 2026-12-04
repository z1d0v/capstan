"""A tiny MPD protocol server for tests. Unix socket, idle-capable, no audio."""
from __future__ import annotations

import socket
import threading
import time
from pathlib import Path


class FakeMPD:
    def __init__(self, socket_path: str) -> None:
        self.socket_path = socket_path
        self.status = {
            "state": "play",
            "volume": "80",
            "elapsed": "151.0",
            "duration": "252.0",
            "audio": "96000:24:2",
            "time": "151:252",
        }
        self.song = {
            "file": "/tmp/does-not-need-to-exist/So Warm.flac",
            "title": "So Warm",
            "artist": "Mirel Davanzo",
            "album": "Kiln of Blue",
            "duration": "252.0",
            "format": "96000:24:2",
        }
        # Play queue and stored playlists (only used by the queue API tests).
        self.queue: list[dict[str, str]] = []
        self.library: list[dict[str, str]] = []
        self.playlists: dict[str, list[str]] = {}
        self.comments: dict[str, dict[str, str]] = {}
        self._next_id = 1
        self._lock = threading.Lock()
        self._idle_events: list[threading.Event] = []
        self._pending: list[str] = []
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.commands: list[str] = []
        self.connection_count = 0
        self._drops_remaining = 0
        self.drop_after_greeting = 0
        self.hang_next = 0
        self._live: list[socket.socket] = []

    def start(self) -> "FakeMPD":
        path = Path(self.socket_path)
        if path.exists():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.socket_path)
        srv.listen(8)
        srv.settimeout(0.2)
        self._server = srv
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept, name="fake-mpd", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.notify()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
        try:
            Path(self.socket_path).unlink()
        except OSError:
            pass

    def notify(self, *subsystems: str) -> None:
        with self._lock:
            if subsystems:
                for s in subsystems:
                    if s not in self._pending:
                        self._pending.append(s)
            events = list(self._idle_events)
        for ev in events:
            ev.set()

    def set_state(self, **kwargs: str) -> None:
        with self._lock:
            self.status.update(kwargs)
        self.notify("player")

    def set_song(self, **kwargs: str) -> None:
        with self._lock:
            self.song.update(kwargs)
        self.notify("player")

    def drop_next_commands(self, n: int = 1) -> None:
        """Close the client after reading the next n commands, with no reply."""
        with self._lock:
            self._drops_remaining = n

    def drop_next_greetings(self, n: int = 1) -> None:
        """Close n new connections immediately after the OK MPD greeting."""
        with self._lock:
            self.drop_after_greeting = n

    def hang_next_commands(self, n: int = 1) -> None:
        """Read the next n commands but never reply, so the client times out."""
        with self._lock:
            self.hang_next = n

    def close_clients(self) -> None:
        """Drop every accepted client socket (for idle-reconnect tests)."""
        with self._lock:
            live = list(self._live)
            events = list(self._idle_events)
            self._idle_events.clear()
        for ev in events:
            ev.set()
        for conn in live:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def _accept(self) -> None:
        assert self._server is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn: socket.socket) -> None:
        with self._lock:
            self.connection_count += 1
            self._live.append(conn)
        fp = conn.makefile("rwb")
        try:
            fp.write(b"OK MPD 0.23.15\n")
            fp.flush()
            with self._lock:
                drop_greet = self.drop_after_greeting > 0
                if drop_greet:
                    self.drop_after_greeting -= 1
            if drop_greet:
                return
            while not self._stop.is_set():
                raw = fp.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    continue
                with self._lock:
                    self.commands.append(line)
                    drop = self._drops_remaining > 0
                    if drop:
                        self._drops_remaining -= 1
                    hang = (not drop) and self.hang_next > 0
                    if hang:
                        self.hang_next -= 1
                if drop:
                    break
                if hang:
                    while not self._stop.is_set():
                        time.sleep(0.05)
                    break
                parts = _split_cmd(line)
                cmd = parts[0].lower() if parts else ""
                if cmd == "idle":
                    wanted = [p.lower() for p in parts[1:]] or None
                    reply = self._wait_idle(wanted, fp, conn)
                    fp.write(reply)
                    fp.flush()
                elif cmd == "noidle":
                    fp.write(b"OK\n")
                    fp.flush()
                elif cmd == "status":
                    fp.write(self._kv(self.status) + b"OK\n")
                    fp.flush()
                elif cmd == "currentsong":
                    fp.write(self._kv(self.song) + b"OK\n")
                    fp.flush()
                elif cmd in {"playlistinfo", "add", "addid", "listplaylists", "playlistadd",
                             "listplaylist", "playlistdelete", "find", "readcomments",
                             "clear", "listplaylistinfo"} or (
                                 cmd == "play" and len(parts) > 1):
                    fp.write(self._queue_cmd(cmd, parts[1:]))
                    fp.flush()
                elif cmd in {"play", "pause", "next", "previous", "stop", "seekcur", "setvol"}:
                    self._handle_transport(cmd, parts[1:])
                    fp.write(b"OK\n")
                    fp.flush()
                elif cmd == "close":
                    fp.write(b"OK\n")
                    fp.flush()
                    break
                else:
                    fp.write(f"ACK [5@0] {{{cmd}}} unknown command\n".encode())
                    fp.flush()
        except OSError:
            pass
        finally:
            with self._lock:
                if conn in self._live:
                    self._live.remove(conn)
            try:
                conn.close()
            except OSError:
                pass

    def load_queue(self, songs: list[dict[str, str]], current: int | None = 0) -> None:
        with self._lock:
            self.queue = []
            for s in songs:
                self.queue.append(dict(s, Id=str(self._next_id)))
                self._next_id += 1
            self._renumber()
            if current is not None and self.queue:
                self.status["song"] = str(current)
                self.song = dict(self.queue[current])
            else:
                self.status.pop("song", None)

    def _renumber(self) -> None:
        for i, s in enumerate(self.queue):
            s["Pos"] = str(i)

    def _song_for(self, uri: str) -> dict[str, str]:
        for s in self.library + self.queue:
            if s.get("file") == uri:
                return {k: v for k, v in s.items() if k not in ("Pos", "Id")}
        return {"file": uri}

    def _queue_cmd(self, cmd: str, args: list[str]) -> bytes:
        with self._lock:
            if cmd == "playlistinfo":
                body = "".join("".join(f"{k}: {v}\n" for k, v in s.items()) for s in self.queue)
                return (body + "OK\n").encode()
            if cmd == "play":
                pos = int(args[0])
                if pos >= len(self.queue):
                    return b"ACK [2@0] {play} Bad song index\n"
                self.status["song"] = str(pos)
                self.status["state"] = "play"
                self.status["elapsed"] = "0.0"
                self.song = dict(self.queue[pos])
                self._pending.append("player")
                ev = list(self._idle_events)
            elif cmd in ("add", "addid"):
                song = self._song_for(args[0])
                song["Id"] = str(self._next_id)
                self._next_id += 1
                where = len(self.queue)
                if cmd == "addid" and len(args) > 1:
                    if args[1].startswith("+"):
                        if "song" not in self.status:
                            return b"ACK [2@0] {addid} No current song\n"
                        where = int(self.status["song"]) + 1 + int(args[1][1:])
                    else:
                        where = int(args[1])
                self.queue.insert(where, song)
                self._renumber()
                self._pending.append("playlist")
                ev = list(self._idle_events)
                reply = f"Id: {song['Id']}\nOK\n" if cmd == "addid" else "OK\n"
                for e in ev:
                    e.set()
                return reply.encode()
            elif cmd == "listplaylists":
                body = "".join(f"playlist: {n}\nLast-Modified: 2026-11-14T00:00:00Z\n" for n in self.playlists)
                return (body + "OK\n").encode()
            elif cmd == "listplaylist":
                if args[0] not in self.playlists:
                    return b"ACK [50@0] {listplaylist} No such playlist\n"
                body = "".join(f"file: {f}\n" for f in self.playlists[args[0]])
                return (body + "OK\n").encode()
            elif cmd == "listplaylistinfo":
                if args[0] not in self.playlists:
                    return b"ACK [50@0] {listplaylistinfo} No such playlist\n"
                body = "".join("".join(f"{k}: {v}\n" for k, v in self._song_for(f).items())
                               for f in self.playlists[args[0]])
                return (body + "OK\n").encode()
            elif cmd == "clear":
                self.queue = []
                self.status.pop("song", None)
                self.status["state"] = "stop"
                self.song = {}
                self.cleared = getattr(self, "cleared", 0) + 1
                self._pending.append("playlist")
                ev = list(self._idle_events)
            elif cmd == "playlistadd":
                self.playlists.setdefault(args[0], []).append(args[1])
                self._pending.append("stored_playlist")
                ev = list(self._idle_events)
            elif cmd == "playlistdelete":
                pl = self.playlists.get(args[0])
                if pl is None:
                    return b"ACK [50@0] {playlistdelete} No such playlist\n"
                del pl[int(args[1])]
                self._pending.append("stored_playlist")
                ev = list(self._idle_events)
            elif cmd == "find":
                tag, value = args[0].lower(), args[1]
                hits = [s for s in self.library if s.get(tag.capitalize(), s.get(tag, "")) == value]
                body = "".join("".join(f"{k}: {v}\n" for k, v in s.items()) for s in hits)
                return (body + "OK\n").encode()
            elif cmd == "readcomments":
                body = "".join(f"{k}: {v}\n" for k, v in self.comments.get(args[0], {}).items())
                return (body + "OK\n").encode()
            else:
                return b"ACK [5@0] unknown\n"
        for e in ev:
            e.set()
        return b"OK\n"

    def _handle_transport(self, cmd: str, args: list[str]) -> None:
        with self._lock:
            if cmd == "play":
                self.status["state"] = "play"
            elif cmd == "pause":
                if args and args[0] == "0":
                    self.status["state"] = "play"
                else:
                    self.status["state"] = "pause"
            elif cmd == "stop":
                self.status["state"] = "stop"
            elif cmd == "next":
                self.song["title"] = "Freddo Freewheeler"
                self.song["file"] = "/tmp/does-not-need-to-exist/Freddo Freewheeler.flac"
                self.status["elapsed"] = "0.0"
                self.status["state"] = "play"
            elif cmd == "previous":
                self.song["title"] = "So Warm"
                self.song["file"] = "/tmp/does-not-need-to-exist/So Warm.flac"
                self.status["elapsed"] = "0.0"
            elif cmd == "setvol" and args:
                self.status["volume"] = args[0]
            elif cmd == "seekcur" and args:
                self.status["elapsed"] = args[0]
        self.notify("player" if cmd != "setvol" else "mixer")

    def _wait_idle(self, wanted: list[str] | None, fp, conn: socket.socket) -> bytes:
        ev = threading.Event()
        with self._lock:
            already = list(self._pending)
            if already:
                self._pending.clear()
                return self._changed(already, wanted)
            self._idle_events.append(ev)
        # Wait until notified or the client writes noidle (we still just wait
        # on the event; tests call notify()).
        while not self._stop.is_set():
            if ev.wait(timeout=0.1):
                break
        with self._lock:
            if ev in self._idle_events:
                self._idle_events.remove(ev)
            # A dropped client must not consume events meant for the reconnect.
            try:
                conn.getpeername()
                alive = True
            except OSError:
                alive = False
            if not alive:
                return b"OK\n"
            pending = list(self._pending)
            self._pending.clear()
        return self._changed(pending, wanted)

    def _changed(self, pending: list[str], wanted: list[str] | None) -> bytes:
        if wanted:
            pending = [s for s in pending if s in wanted]
        if not pending:
            return b"OK\n"
        body = "".join(f"changed: {s}\n" for s in pending)
        return (body + "OK\n").encode()

    def _kv(self, data: dict[str, str]) -> bytes:
        with self._lock:
            items = list(data.items())
        return "".join(f"{k}: {v}\n" for k, v in items).encode()


def _split_cmd(line: str) -> list[str]:
    out: list[str] = []
    buf = ""
    in_q = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == '"' and not in_q:
            in_q = True
        elif ch == '"' and in_q:
            in_q = False
            out.append(buf)
            buf = ""
        elif ch == "\\" and in_q:
            i += 1
            if i < len(line):
                buf += line[i]
        elif ch == " " and not in_q:
            if buf:
                out.append(buf)
                buf = ""
        else:
            buf += ch
        i += 1
    if buf:
        out.append(buf)
    return out
