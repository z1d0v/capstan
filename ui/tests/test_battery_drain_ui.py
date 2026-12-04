"""Settings -> Battery drain telemetry section (on-demand capstan-sys battery drain)."""
from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from typing import Any
from unittest import mock

from capstan_settings import model, sources
from capstan_settings.state import SettingsState


class _FakeSysSock:
    def __init__(self, reply: dict[str, Any]):
        self.reply = reply
        self.dir = tempfile.mkdtemp(prefix="capstan-drain-")
        self.path = os.path.join(self.dir, "sys.sock")
        self.requests: list[dict[str, Any]] = []
        self._stop = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.path)
        self._sock.listen(4)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                buf = b""
                while b"\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                if not buf:
                    continue
                self.requests.append(json.loads(buf.split(b"\n", 1)[0].decode("utf-8")))
                conn.sendall((json.dumps(self.reply) + "\n").encode("utf-8"))

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass
        try:
            os.rmdir(self.dir)
        except OSError:
            pass


class BatteryDrainSettingsTests(unittest.TestCase):
    def test_battery_rows_unchanged_without_drain(self):
        sys_data = {"battery_pct": 80, "charging": False, "voltage_mv": 4000}
        rows_plain = model.battery_rows(sys_data)
        rows_empty = model.battery_rows(sys_data, drain={"ok": True, "discharging": {"samples": 0}})
        self.assertEqual([r.id for r in rows_plain], [r.id for r in rows_empty])
        self.assertNotIn("s-drain", [r.id for r in rows_plain])

    def test_battery_rows_renders_drain_section(self):
        sys_data = {"battery_pct": 78, "charging": False, "voltage_mv": 3980}
        drain = {
            "ok": True,
            "samples": 5,
            "discharging": {
                "samples": 5,
                "duration_min": 15.0,
                "avg_ma": 148.4,
                "avg_mw": 590.6,
                "pct_per_hour": 4.95,
                "screen_on_avg_ma": 295.0,
                "screen_off_avg_ma": 98.2,
            },
        }
        rows = model.battery_rows(sys_data, drain=drain)
        by_id = {r.id: r for r in rows}
        self.assertIn("s-drain", by_id)
        self.assertEqual(by_id["drain-avg"].value, "148 mA · 0.59 W")
        self.assertEqual(by_id["drain-rate"].value, "5.0%/h")
        self.assertEqual(by_id["drain-screen-on"].value, "295 mA")
        self.assertEqual(by_id["drain-screen-off"].value, "98 mA")

    def test_sources_read_battery_drain_over_socket_and_state_push(self):
        reply = {
            "ok": True,
            "samples": 2,
            "discharging": {
                "samples": 2,
                "avg_ma": 120.0,
                "avg_mw": 480.0,
                "pct_per_hour": 4.0,
                "screen_on_avg_ma": None,
                "screen_off_avg_ma": 120.0,
            },
        }
        srv = _FakeSysSock(reply)
        self.addCleanup(srv.close)

        got = sources.read_battery_drain(sock=srv.path)
        self.assertEqual(got["discharging"]["avg_ma"], 120.0)
        self.assertEqual(srv.requests, [{"cmd": "battery", "op": "drain", "reset": False}])

        # Missing socket returns {} cleanly without spawning anything
        self.assertEqual(sources.read_battery_drain(sock=os.path.join(srv.dir, "missing.sock")), {})

        # Pushing "battery" renders drain rows from cached battery_drain
        st = SettingsState(spawn=lambda fn: fn())
        st.apply_system({"battery_pct": 75, "charging": False})
        st.apply_battery_drain(reply)
        ids = [r.id for r in st.rows("battery")]
        self.assertIn("drain-avg", ids)
        self.assertIn("drain-screen-off", ids)
        self.assertNotIn("drain-screen-on", ids)

    def test_drain_is_read_on_entering_battery_by_push_or_deep_link_only(self):
        calls = []
        reply = {"ok": True, "samples": 1, "discharging": {"samples": 1, "avg_ma": 100.0}}

        def fake_read(**kw):
            calls.append(kw)
            return reply

        with mock.patch.object(sources, "read_battery_drain", fake_read):
            st = SettingsState(spawn=lambda fn: fn())
            st.push("display")
            st.open_view("sound")
            self.assertEqual(calls, [])
            st.push("battery")
            self.assertEqual(len(calls), 1)
            self.assertIn("drain-avg", [r.id for r in st.rows("battery")])
            st2 = SettingsState(spawn=lambda fn: fn())
            self.assertTrue(st2.open_view("battery"))        # deep link / resume: not through push()
            self.assertEqual(len(calls), 2)
            self.assertIn("drain-avg", [r.id for r in st2.rows("battery")])


if __name__ == "__main__":
    unittest.main()
