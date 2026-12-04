#!/usr/bin/env python3
"""OpenView on org.capstan.Player, the CLI, and ViewRequested."""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-player"))

from capstan_player.mpris import (  # noqa: E402
    CAPSTAN_IFACE,
    MPRISService,
    OBJECT_PATH,
    OPEN_VIEW_OK,
    OPEN_VIEWS,
    handle_open_view,
)
from capstan_player.openview import (  # noqa: E402
    OpenViewUnavailable,
    fallback_command,
    run_open_view,
)


class OpenViewUnitTests(unittest.TestCase):
    def test_eq_is_built_and_logs(self):
        emitted = []
        with self.assertLogs("capstan-player", level="INFO") as cm:
            status = handle_open_view("EQ", emit=emitted.append)
        self.assertEqual(status, OPEN_VIEW_OK)
        self.assertEqual(emitted, ["eq"])
        self.assertTrue(any("OpenView requested: eq" in line for line in cm.output))

    def test_unknown_view_does_not_emit(self):
        emitted = []
        with self.assertLogs("capstan-player", level="INFO"):
            status = handle_open_view("settings", emit=emitted.append)
        self.assertEqual(status, "unknown view")
        self.assertEqual(emitted, [])

    def test_each_supported_view(self):
        for view in OPEN_VIEWS:
            emitted, launched = [], []
            status = handle_open_view(view, emit=emitted.append, launch=launched.append)
            self.assertEqual(emitted, [view])
            # player, library and eq are all built: each returns ok and starts/raises the UI.
            self.assertEqual(status, OPEN_VIEW_OK)
            self.assertEqual(launched, [view])

    def test_player_launch_error_is_reported_not_raised(self):
        def boom(_v):
            raise OSError("no capstan-player-ui")

        with self.assertLogs("capstan-player", level="INFO"):
            status = handle_open_view("player", emit=lambda v: None, launch=boom)
        self.assertTrue(status.startswith("error:"), status)


class OpenViewCliTests(unittest.TestCase):
    def test_prints_status_when_service_answers(self):
        code = run_open_view("library", call=lambda v: f"ok:{v}")
        self.assertEqual(code, 0)

    def test_unknown_view_is_an_error(self):
        code = run_open_view("settings", call=lambda v: "nope")
        self.assertEqual(code, 2)

    def test_falls_back_to_exec_when_service_is_down(self):
        def boom(_view):
            raise OpenViewUnavailable("not on the bus")

        executed = []
        old = os.environ.get("CAPSTAN_OPEN_VIEW_EXEC")
        os.environ["CAPSTAN_OPEN_VIEW_EXEC"] = "/tmp/capstan-player-ui-stub"
        try:
            self.assertEqual(fallback_command("eq"), ["/tmp/capstan-player-ui-stub", "eq"])
            code = run_open_view("eq", call=boom, execute=lambda path, argv: executed.append((path, list(argv))))
        finally:
            if old is None:
                os.environ.pop("CAPSTAN_OPEN_VIEW_EXEC", None)
            else:
                os.environ["CAPSTAN_OPEN_VIEW_EXEC"] = old
        self.assertEqual(code, 0)
        self.assertEqual(executed, [("/tmp/capstan-player-ui-stub", ["/tmp/capstan-player-ui-stub", "eq"])])

    def test_no_fallback_exits_nonzero(self):
        def boom(_view):
            raise OpenViewUnavailable("not on the bus")

        old = os.environ.get("CAPSTAN_OPEN_VIEW_EXEC")
        os.environ.pop("CAPSTAN_OPEN_VIEW_EXEC", None)
        try:
            self.assertIsNone(fallback_command("player"))
            code = run_open_view("player", call=boom)
        finally:
            if old is not None:
                os.environ["CAPSTAN_OPEN_VIEW_EXEC"] = old
        self.assertEqual(code, 1)


def _have_session_bus() -> bool:
    return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))


@unittest.skipUnless(_have_session_bus(), "needs a D-Bus session (dbus-run-session)")
class OpenViewBusTests(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.get("CAPSTAN_MPRIS_BUS_NAME")
        self.bus_name = "org.mpris.MediaPlayer2.capstanopenview"
        os.environ["CAPSTAN_MPRIS_BUS_NAME"] = self.bus_name

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("CAPSTAN_MPRIS_BUS_NAME", None)
        else:
            os.environ["CAPSTAN_MPRIS_BUS_NAME"] = self._prev

    def test_open_view_emits_view_requested(self):
        async def scenario():
            from dbus_next.aio import MessageBus

            from capstan_player.openview import call_open_view

            launched = []
            svc = MPRISService(launch=launched.append)
            bus = await MessageBus().connect()
            await svc.export(bus)

            client = await MessageBus().connect()
            intro = await client.introspect(self.bus_name, OBJECT_PATH)
            obj = client.get_proxy_object(self.bus_name, OBJECT_PATH, intro)
            capstan = obj.get_interface(CAPSTAN_IFACE)

            seen = []

            def on_requested(view):
                seen.append(view)

            capstan.on_view_requested(on_requested)

            with self.assertLogs("capstan-player", level="INFO") as cm:
                status = await capstan.call_open_view("player")
            self.assertEqual(status, OPEN_VIEW_OK)
            self.assertEqual(launched, ["player"])
            await asyncio.sleep(0.05)
            self.assertEqual(seen, ["player"])
            self.assertTrue(any("OpenView requested: player" in line for line in cm.output))

            via_helper = await call_open_view("library", bus_name=self.bus_name)
            self.assertEqual(via_helper, OPEN_VIEW_OK)
            await asyncio.sleep(0.05)
            self.assertEqual(seen, ["player", "library"])

            unknown = await capstan.call_open_view("settings")
            self.assertEqual(unknown, "unknown view")
            await asyncio.sleep(0.05)
            self.assertEqual(seen, ["player", "library"])

            client.disconnect()
            bus.disconnect()

        asyncio.run(scenario())


class EnsureUiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_UI_EXEC", "AM2_UI_EXEC")}
        for k in self._old:
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _runtime(self):
        from capstan_player.service import PlayerRuntime
        from unittest import mock

        rt = PlayerRuntime.__new__(PlayerRuntime)
        rt._bus = object()
        rt.mpris = mock.MagicMock()
        rt.ui_settle_s = 0
        rt.spawn_exec = mock.Mock()
        rt.start_unit = mock.Mock(return_value=True)
        return rt

    async def test_already_running_does_not_start_or_spawn(self):
        from unittest import mock

        rt = self._runtime()
        rt._ui_running = mock.AsyncMock(return_value=True)
        await rt._ensure_ui("player")
        rt.start_unit.assert_not_called()
        rt.spawn_exec.assert_not_called()
        rt.mpris.capstan.ViewRequested.assert_not_called()

    async def test_starts_unit_waits_and_reemits(self):
        from unittest import mock

        rt = self._runtime()
        # first _ensure_ui check; _wait_for_ui; post-settle check
        rt._ui_running = mock.AsyncMock(side_effect=[False, True, True])
        await rt._ensure_ui("library")
        rt.start_unit.assert_called_once()
        rt.spawn_exec.assert_not_called()
        rt.mpris.capstan.ViewRequested.assert_called_once_with("library")

    async def test_spawns_when_name_never_appears(self):
        from unittest import mock

        rt = self._runtime()
        rt._ui_running = mock.AsyncMock(return_value=False)
        rt._wait_for_ui = mock.AsyncMock(return_value=False)
        await rt._ensure_ui("eq")
        rt.start_unit.assert_called_once()
        rt.spawn_exec.assert_called_once()
        self.assertEqual(rt.spawn_exec.call_args[0][0], "eq")
        rt.mpris.capstan.ViewRequested.assert_not_called()

    async def test_spawns_when_unit_start_fails(self):
        from unittest import mock

        rt = self._runtime()
        rt._ui_running = mock.AsyncMock(return_value=False)
        rt.start_unit = mock.Mock(return_value=False)
        rt._wait_for_ui = mock.AsyncMock()
        await rt._ensure_ui("player")
        rt._wait_for_ui.assert_not_called()
        rt.spawn_exec.assert_called_once()
        self.assertEqual(rt.spawn_exec.call_args[0][0], "player")

    async def test_wait_for_ui_polls_until_owned(self):
        from unittest import mock

        rt = self._runtime()
        n = {"i": 0}

        async def running() -> bool:
            n["i"] += 1
            return n["i"] >= 3

        rt._ui_running = running
        with mock.patch("asyncio.sleep", mock.AsyncMock()) as slp:
            self.assertTrue(await rt._wait_for_ui(6.0))
        self.assertGreaterEqual(n["i"], 3)
        self.assertTrue(slp.await_count >= 1)




if __name__ == "__main__":
    unittest.main()
