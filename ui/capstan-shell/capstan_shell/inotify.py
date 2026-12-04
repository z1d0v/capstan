"""Minimal inotify watcher (ctypes) for the shell's file watches.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import struct
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .osdmodel import RETRY_MS

IN_ATTRIB = 0x00000004


IN_CLOSE_WRITE = 0x00000008


IN_MOVED_TO = 0x00000080


IN_CREATE = 0x00000100


IN_DELETE = 0x00000200


IN_DELETE_SELF = 0x00000400


IN_MOVE_SELF = 0x00000800


IN_NONBLOCK = 0x00000800


IN_CLOEXEC = 0x00080000


IN_Q_OVERFLOW = 0x00004000


IN_ISDIR = 0x40000000


_EVENT_HDR = struct.Struct("iIII")  # wd, mask, cookie, len


def parse_inotify_buffer(buf: bytes) -> list[tuple[int, int, str]]:
    """[(wd, mask, name), ...] from a raw inotify read()."""
    out: list[tuple[int, int, str]] = []
    off = 0
    while off + _EVENT_HDR.size <= len(buf):
        wd, mask, _cookie, length = _EVENT_HDR.unpack_from(buf, off)
        off += _EVENT_HDR.size
        name = ""
        if length:
            raw = buf[off:off + length]
            off += length
            name = raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
        out.append((wd, mask, name))
    return out


class InotifyWatcher:
    """Watch directories for IN_MOVED_TO / IN_CLOSE_WRITE (and optional ATTRIB).

    If a target directory is missing, watch its parent until it appears, or
    retry every 5 s.
    """

    INTEREST = IN_CLOSE_WRITE | IN_MOVED_TO | IN_ATTRIB
    DIR_INTEREST = IN_CREATE | IN_MOVED_TO | IN_DELETE | IN_DELETE_SELF | IN_MOVE_SELF

    def __init__(self, handlers: Mapping[str, Callable[[], None]]) -> None:
        # basename -> callback. Several files may share a directory.
        self.handlers = {str(k): v for k, v in handlers.items()}
        self._dirs = {Path(name).parent if "/" in str(name) else Path(".") for name in self.handlers}
        # Allow absolute paths as keys.
        self._abs: dict[str, Callable[[], None]] = {}
        self._watch_dirs: list[Path] = []
        self._names: dict[str, Callable[[], None]] = {}
        for key, cb in self.handlers.items():
            p = Path(key)
            if p.is_absolute() or "/" in key:
                self._abs[p.name] = cb
                self._watch_dirs.append(p.parent)
                self._names[p.name] = cb
            else:
                self._names[key] = cb
        self._fd = -1
        self._wds: dict[int, Path] = {}
        self._paths: dict[Path, int] = {}
        self._src_id = 0
        self._retry_id = 0
        self._libc: Any = None
        self._glib: Any = None

    def start(self, GLib: Any, directories: Iterable[Path] | None = None) -> None:
        self._glib = GLib
        if directories is not None:
            self._watch_dirs = list(directories)
        self._open()
        self._arm()

    def stop(self) -> None:
        self._drop_sources()
        if self._fd >= 0:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = -1
        self._wds.clear()
        self._paths.clear()

    def _drop_sources(self) -> None:
        if self._glib is None:
            return
        if self._src_id:
            try:
                self._glib.source_remove(self._src_id)
            except Exception:
                pass
            self._src_id = 0
        if self._retry_id:
            try:
                self._glib.source_remove(self._retry_id)
            except Exception:
                pass
            self._retry_id = 0

    def _open(self) -> None:
        if self._fd >= 0:
            return
        lib = self._libc_fn()
        fd = lib.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if fd < 0:
            return
        self._fd = fd

    def _libc_fn(self) -> Any:
        if self._libc is None:
            try:  # the soname first: find_library("c") runs ldconfig in a subprocess
                lib = ctypes.CDLL("libc.so.6", use_errno=True)
            except OSError:
                lib = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
            lib.inotify_init1.argtypes = [ctypes.c_int]
            lib.inotify_init1.restype = ctypes.c_int
            lib.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            lib.inotify_add_watch.restype = ctypes.c_int
            lib.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.inotify_rm_watch.restype = ctypes.c_int
            self._libc = lib
        return self._libc

    def _add_watch(self, path: Path, mask: int) -> int:
        if self._fd < 0:
            return -1
        path = path.resolve() if path.exists() else path
        if path in self._paths:
            return self._paths[path]
        wd = self._libc_fn().inotify_add_watch(self._fd, str(path).encode(), mask)
        if wd < 0:
            return -1
        self._wds[wd] = path
        self._paths[path] = wd
        return wd

    def _rm_watch(self, path: Path) -> None:
        wd = self._paths.pop(path, None)
        if wd is None or self._fd < 0:
            return
        self._wds.pop(wd, None)
        try:
            self._libc_fn().inotify_rm_watch(self._fd, wd)
        except Exception:
            pass

    def _arm(self) -> None:
        if self._fd < 0:
            self._open()
        if self._fd < 0:
            self._schedule_retry()
            return
        attached = False
        for d in list(self._watch_dirs):
            if d.is_dir():
                if self._add_watch(d, self.INTEREST | self.DIR_INTEREST) >= 0:
                    attached = True
            elif d.parent.is_dir():
                if self._add_watch(d.parent, self.DIR_INTEREST) >= 0:
                    attached = True
        if self._fd >= 0 and not self._src_id and self._glib is not None:
            self._src_id = self._glib.io_add_watch(self._fd, self._glib.IO_IN, self._on_io)
        if not attached:
            self._schedule_retry()

    def _schedule_retry(self) -> None:
        if self._retry_id or self._glib is None:
            return
        self._retry_id = self._glib.timeout_add(RETRY_MS, self._retry)

    def _retry(self) -> bool:
        self._retry_id = 0
        self._arm()
        return False

    def _on_io(self, _fd: int, _cond: int) -> bool:
        try:
            buf = os.read(self._fd, 4096)
        except (BlockingIOError, OSError):
            return True
        if not buf:
            return True
        wait = {d.name for d in self._watch_dirs if not d.is_dir()}
        for wd, mask, name in parse_inotify_buffer(buf):
            if mask & IN_Q_OVERFLOW:
                for cb in self._names.values():
                    cb()
                continue
            watched = self._wds.get(wd)
            if mask & (IN_DELETE_SELF | IN_MOVE_SELF) and watched is not None:
                self._rm_watch(watched)
                self._schedule_retry()
                continue
            if name in wait and mask & (IN_CREATE | IN_MOVED_TO | IN_ISDIR):
                self._arm()
                continue
            if mask & self.INTEREST:
                cb = self._names.get(name)
                if cb is not None:
                    cb()
        return True
