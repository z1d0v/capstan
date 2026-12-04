"""CLI and D-Bus client for org.capstan.Player.OpenView.

`capstan-player-open <player|library|eq>` calls OpenView on the running
service. If the service is not on the bus, it execs CAPSTAN_OPEN_VIEW_EXEC
(or capstan-player-ui, if that binary is on PATH) with the view name.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
from typing import Callable, Sequence

from .mpris import (
    CAPSTAN_IFACE,
    BUS_NAME,
    OBJECT_PATH,
    OPEN_VIEWS,
)
from capstan_ui import config as _config


class OpenViewUnavailable(Exception):
    """The capstan-player D-Bus name is not on the session bus."""


def normalize_view(view: str) -> str:
    return (view or "").strip().lower()


def fallback_command(view: str) -> list[str] | None:
    """Command to exec when the MPRIS service is not running."""
    name = normalize_view(view)
    raw = _config.get("CAPSTAN_OPEN_VIEW_EXEC")
    if raw:
        return raw.split() + [name]
    path = shutil.which("capstan-player-ui")
    if path:
        return [path, name]
    return None


async def call_open_view(view: str, bus_name: str | None = None, timeout: float = 2.0) -> str:
    """Call OpenView on the running service. Raises OpenViewUnavailable if missing."""
    from dbus_next.aio import MessageBus

    name = normalize_view(view)
    dest = bus_name or _config.get("CAPSTAN_MPRIS_BUS_NAME") or BUS_NAME
    try:
        bus = await asyncio.wait_for(MessageBus().connect(), timeout=timeout)
    except Exception as exc:
        raise OpenViewUnavailable(str(exc)) from exc
    try:
        intro = await asyncio.wait_for(bus.introspect(dest, OBJECT_PATH), timeout=timeout)
        obj = bus.get_proxy_object(dest, OBJECT_PATH, intro)
        capstan = obj.get_interface(CAPSTAN_IFACE)
        status = await asyncio.wait_for(capstan.call_open_view(name), timeout=timeout)
        return str(status)
    except OpenViewUnavailable:
        raise
    except Exception as exc:
        raise OpenViewUnavailable(str(exc)) from exc
    finally:
        try:
            bus.disconnect()
        except Exception:
            pass


def call_open_view_sync(view: str, bus_name: str | None = None, timeout: float = 2.0) -> str:
    return asyncio.run(call_open_view(view, bus_name=bus_name, timeout=timeout))


def run_open_view(
    view: str,
    *,
    call: Callable[[str], str] | None = None,
    execute: Callable[[str, Sequence[str]], None] | None = None,
) -> int:
    name = normalize_view(view)
    if name not in OPEN_VIEWS:
        print(f"capstan-player-open: unknown view {view!r} (use player, library, eq, or search)", file=sys.stderr)
        return 2
    try:
        status = (call or call_open_view_sync)(name)
        print(status)
        return 0
    except OpenViewUnavailable as exc:
        cmd = fallback_command(name)
        if cmd:
            (execute or os.execvp)(cmd[0], list(cmd))
            return 0
        print(f"capstan-player-open: player service is not running ({exc})", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="capstan-player-open",
        description="Open a full-screen Capstan player view (player, library, eq, or search).",
    )
    p.add_argument("view", help="player, library, eq, or search")
    args = p.parse_args(argv)
    return run_open_view(args.view)


if __name__ == "__main__":
    sys.exit(main())
