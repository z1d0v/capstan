"""D-Bus names and the helper the shade uses to open the settings app."""
from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .pages import DEFAULT_PAGE, normalize_page
from capstan_ui import config as _config

SETTINGS_BUS = "org.capstan.Settings"
SETTINGS_PATH = "/org/capstan/Settings"
SETTINGS_IFACE = "org.capstan.Settings"
SETTINGS_UNIT = "capstan-settings.service"
SETTINGS_APP_ID = "org.capstan.Settings"

# OpenView may defer its reply until the first frame (up to 3 s plus draw).
OPEN_VIEW_TIMEOUT_MS = 4000
# Wait this long for org.capstan.Settings to appear after starting the unit.
NAME_WAIT_MS = 6000

SETTINGS_INTROSPECTION_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.capstan.Settings">
    <method name="OpenView">
      <arg type="s" name="page" direction="in"/>
    </method>
    <method name="Hide"/>
  </interface>
</node>
"""


def page_name(page: str | None) -> str:
    """Canonical page id: aliases such as appearance become theme."""
    raw = (page or DEFAULT_PAGE).strip().lower() or DEFAULT_PAGE
    return normalize_page(raw) or raw


def settings_binary() -> str | None:
    raw = _config.get("CAPSTAN_SETTINGS_EXEC")
    if raw:
        return raw
    found = shutil.which("capstan-settings")
    if found:
        return found
    here = Path(__file__).resolve().parents[1] / "bin" / "capstan-settings"
    if here.is_file():
        return str(here)
    return None


def _session_open_view(page: str, timeout_ms: int = OPEN_VIEW_TIMEOUT_MS) -> bool:
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            SETTINGS_BUS, SETTINGS_PATH, SETTINGS_IFACE, "OpenView",
            GLib.Variant("(s)", (page,)),
            None, Gio.DBusCallFlags.NONE, timeout_ms, None,
        )
        return True
    except Exception:
        return False


def _name_has_owner_sync() -> bool:
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (SETTINGS_BUS,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        return bool(reply.unpack()[0])
    except Exception:
        return False


def _wait_for_name(timeout_ms: int = NAME_WAIT_MS) -> bool:
    """Poll NameHasOwner. For the CLI / sync path only; the shell uses async."""
    deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
    while True:
        if _name_has_owner_sync():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _start_unit() -> None:
    try:
        subprocess.run(
            ["systemctl", "--user", "start", "--no-block", SETTINGS_UNIT],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        pass


def _start_unit_async() -> None:
    try:
        from gi.repository import Gio

        flags = Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE
        Gio.Subprocess.new(
            ["systemctl", "--user", "start", "--no-block", SETTINGS_UNIT],
            flags,
        )
    except Exception:
        _start_unit()


def _spawn(page: str) -> bool:
    path = settings_binary()
    if not path:
        return False
    try:
        subprocess.Popen([path, page], start_new_session=True)
        return True
    except OSError:
        return False


def open_settings(page: str = DEFAULT_PAGE, timeout_ms: int = OPEN_VIEW_TIMEOUT_MS) -> bool:
    """Show a settings page. Starts the on-demand unit when the name is missing.

    Never uses exec (the caller is the shell process). Returns True if a show
    was requested, even if the window is already visible. The shell should
    prefer open_settings_async so the GTK loop is not blocked.
    """
    name = page_name(page)
    if _session_open_view(name, timeout_ms):
        return True
    _start_unit()
    if _wait_for_name(NAME_WAIT_MS) and _session_open_view(name, timeout_ms):
        return True
    return _spawn(name)


def _has_name_async(on_result: Callable[[bool], None]) -> None:
    try:
        from gi.repository import Gio, GLib

        def on_has(src, res) -> None:  # noqa: ANN001
            try:
                out = src.call_finish(res)
                on_result(bool(out.unpack()[0]))
            except Exception:
                on_result(False)

        def on_bus(_src, res) -> None:  # noqa: ANN001
            try:
                bus = Gio.bus_get_finish(res)
            except Exception:
                on_result(False)
                return
            bus.call(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameHasOwner",
                GLib.Variant("(s)", (SETTINGS_BUS,)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE,
                1500,
                None,
                on_has,
            )

        Gio.bus_get(Gio.BusType.SESSION, None, on_bus)
    except Exception:
        on_result(False)


def _open_view_async(page: str, on_done: Callable[[bool], None], timeout_ms: int = OPEN_VIEW_TIMEOUT_MS) -> None:
    try:
        from gi.repository import Gio, GLib

        def on_call(src, res) -> None:  # noqa: ANN001
            try:
                src.call_finish(res)
                on_done(True)
            except Exception:
                on_done(False)

        def on_bus(_src, res) -> None:  # noqa: ANN001
            try:
                bus = Gio.bus_get_finish(res)
            except Exception:
                on_done(False)
                return
            bus.call(
                SETTINGS_BUS, SETTINGS_PATH, SETTINGS_IFACE, "OpenView",
                GLib.Variant("(s)", (page,)),
                None, Gio.DBusCallFlags.NONE, timeout_ms, None,
                on_call,
            )

        Gio.bus_get(Gio.BusType.SESSION, None, on_bus)
    except Exception:
        on_done(False)


def _watch_name(on_appeared: Callable[[], None]) -> Any:
    from gi.repository import Gio

    def appeared(_connection, _name, _owner) -> None:
        on_appeared()

    return Gio.bus_watch_name(
        Gio.BusType.SESSION,
        SETTINGS_BUS,
        Gio.BusNameWatcherFlags.NONE,
        appeared,
        None,
    )


def _unwatch_name(watch_id: Any) -> None:
    if not watch_id:
        return
    try:
        from gi.repository import Gio

        Gio.bus_unwatch_name(watch_id)
    except Exception:
        pass


def _timeout_add_default(ms: int, cb: Callable[[], bool]) -> Any:
    from gi.repository import GLib

    return GLib.timeout_add(ms, cb)


def _source_remove_default(token: Any) -> None:
    if not token:
        return
    try:
        from gi.repository import GLib

        GLib.source_remove(token)
    except Exception:
        pass


class AsyncSettingsOpen:
    """Non-blocking OpenView: wait for the bus name, then call, spawn last."""

    def __init__(
        self,
        page: str,
        on_done: Callable[[bool], None] | None,
        *,
        name_wait_ms: int = NAME_WAIT_MS,
        has_name: Callable[[Callable[[bool], None]], None],
        start_unit: Callable[[], None],
        watch_name: Callable[[Callable[[], None]], Any],
        unwatch_name: Callable[[Any], None],
        open_view: Callable[[str, Callable[[bool], None]], None],
        spawn: Callable[[str], bool],
        timeout_add: Callable[[int, Callable[[], bool]], Any],
        source_remove: Callable[[Any], None],
    ) -> None:
        self.page = page
        self.on_done = on_done
        self.name_wait_ms = name_wait_ms
        self.has_name = has_name
        self.start_unit = start_unit
        self.watch_name = watch_name
        self.unwatch_name = unwatch_name
        self.open_view = open_view
        self.spawn = spawn
        self.timeout_add = timeout_add
        self.source_remove = source_remove
        self._finished = False
        self._watch_id: Any = None
        self._timeout_id: Any = None

    def start(self) -> None:
        self.has_name(self._on_has_name)

    def _on_has_name(self, owned: bool) -> None:
        if self._finished:
            return
        if owned:
            self._call_open_view()
            return
        self.start_unit()
        try:
            self._watch_id = self.watch_name(self._on_appeared)
        except Exception:
            self._watch_id = None
        self._timeout_id = self.timeout_add(self.name_wait_ms, self._on_timeout)

    def _on_appeared(self) -> None:
        if self._finished:
            return
        self._clear_wait()
        self._call_open_view()

    def _on_timeout(self) -> bool:
        if self._finished:
            return False
        self._clear_wait()
        ok = False
        try:
            ok = bool(self.spawn(self.page))
        except Exception:
            ok = False
        self._finish(ok)
        return False

    def _call_open_view(self) -> None:
        def done(ok: bool, self=self) -> None:
            self._finish(ok)

        try:
            self.open_view(self.page, done)
        except Exception:
            self._finish(False)

    def _clear_wait(self) -> None:
        watch, self._watch_id = self._watch_id, None
        token, self._timeout_id = self._timeout_id, None
        if watch is not None:
            try:
                self.unwatch_name(watch)
            except Exception:
                pass
        if token is not None:
            try:
                self.source_remove(token)
            except Exception:
                pass

    def _finish(self, ok: bool) -> None:
        if self._finished:
            return
        self._finished = True
        self._clear_wait()
        if self.on_done is not None:
            self.on_done(bool(ok))


def open_settings_async(
    page: str = DEFAULT_PAGE,
    on_done: Callable[[bool], None] | None = None,
    *,
    name_wait_ms: int = NAME_WAIT_MS,
    has_name: Callable[[Callable[[bool], None]], None] | None = None,
    start_unit: Callable[[], None] | None = None,
    watch_name: Callable[[Callable[[], None]], Any] | None = None,
    unwatch_name: Callable[[Any], None] | None = None,
    open_view: Callable[[str, Callable[[bool], None]], None] | None = None,
    spawn: Callable[[str], bool] | None = None,
    timeout_add: Callable[[int, Callable[[], bool]], Any] | None = None,
    source_remove: Callable[[Any], None] | None = None,
) -> None:
    """Show a settings page without blocking the caller's main loop.

    on_done(ok) runs on the loop that drives the Gio / timeout hooks.
    If the bus name is missing, the user unit is started and the name is
    watched for about name_wait_ms. A second process is spawned only if
    the name never appears.
    """
    name = page_name(page)
    op = AsyncSettingsOpen(
        name,
        on_done,
        name_wait_ms=name_wait_ms,
        has_name=has_name or _has_name_async,
        start_unit=start_unit or _start_unit_async,
        watch_name=watch_name or _watch_name,
        unwatch_name=unwatch_name or _unwatch_name,
        open_view=open_view or _open_view_async,
        spawn=spawn or _spawn,
        timeout_add=timeout_add or _timeout_add_default,
        source_remove=source_remove or _source_remove_default,
    )
    op.start()
