"""Minimal sd_notify(3): READY=1 for a Type=notify unit (startup 2026-11-23).

No libsystemd binding: one AF_UNIX datagram to $NOTIFY_SOCKET ("@" = abstract
namespace). Without $NOTIFY_SOCKET (a Type=simple unit, a shell, the tests)
it does nothing. READY=1 is sent at most once per process.
"""
from __future__ import annotations

import os

_SENT = False


def notify(message: str) -> bool:
    addr = os.environ.get("NOTIFY_SOCKET") or ""
    if not addr or addr[0] not in ("/", "@"):
        return False
    import socket

    target = "\0" + addr[1:] if addr[0] == "@" else addr
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC) as s:
            s.connect(target)
            s.sendall(message.encode("utf-8", "replace"))
        return True
    except OSError:
        return False


def ready(status: str = "") -> bool:
    """READY=1 (plus STATUS=) once; True when this call sent it."""
    global _SENT
    if _SENT:
        return False
    _SENT = True
    msg = "READY=1"
    if status:
        msg += "\nSTATUS=" + status.replace("\n", " ")
    return notify(msg)


def reset_for_tests() -> None:
    global _SENT
    _SENT = False
