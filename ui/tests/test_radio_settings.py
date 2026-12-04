"""Wi-Fi and Bluetooth settings pages.

Wireless is visible by default. CAPSTAN_RADIO_SETTINGS=0 hides the pages.
Every capstan-sys verb is injected through sys_runner; tests never call
the binary or the socket.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(TESTS))

from capstan_settings import model as M  # noqa: E402
from capstan_settings import sources  # noqa: E402
from capstan_settings.pages import (  # noqa: E402
    HUB,
    PAGES,
    RADIO_FLAG_ENV,
    normalize_page,
    radio_settings_enabled,
    resolve_link,
    stack_for,
)
from capstan_shell import sysctl  # noqa: E402

from testsupport.settings import Jobs, state  # noqa: E402


WIFI_SCAN = [
    {"bssid": "aa:aa:aa:aa:aa:01", "ssid": "Home 5G", "freq_mhz": 5180, "signal_dbm": -48.0, "secure": True},
    {"bssid": "aa:aa:aa:aa:aa:02", "ssid": "Home", "freq_mhz": 2462, "signal_dbm": -55.0, "secure": True},
    {"bssid": "aa:aa:aa:aa:aa:03", "ssid": "Cafe", "freq_mhz": 2412, "signal_dbm": -71.0, "secure": False},
    {"bssid": "aa:aa:aa:aa:aa:04", "ssid": "", "freq_mhz": 5320, "signal_dbm": -80.0, "secure": True},
]
BT_SCAN = [
    {"address": "11:22:33:44:55:66", "type": "BR/EDR", "rssi": -45, "name": "WH-1000XM5"},
    {"address": "AA:BB:CC:DD:EE:01", "type": "LE Public", "rssi": -62, "name": "LE watch"},
    {"address": "AA:BB:CC:DD:EE:02", "type": "LE Random", "rssi": -88, "name": ""},
]


def _flag(on: bool):
    return mock.patch.dict(os.environ, {RADIO_FLAG_ENV: "1" if on else "0"}, clear=False)


class FlagTests(unittest.TestCase):
    def test_visible_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(RADIO_FLAG_ENV, None)
            self.assertTrue(radio_settings_enabled())
            self.assertEqual(resolve_link("wifi"), ("wireless/wifi", None))
            self.assertEqual(resolve_link("wi-fi"), ("wireless/wifi", None))
            self.assertEqual(resolve_link("bluetooth"), ("wireless/bluetooth", None))
            self.assertEqual(resolve_link("bt"), ("wireless/bluetooth", None))
            self.assertEqual(resolve_link("wireless/wifi/country"), ("wireless/wifi/country", None))
            self.assertIsNone(normalize_page("radio"))
            self.assertEqual(
                stack_for("wireless/wifi"), [HUB, "wireless", "wireless/wifi"]
            )
            self.assertEqual(
                stack_for("wireless/wifi/country"),
                [HUB, "wireless", "wireless/wifi", "wireless/wifi/country"],
            )
            ids = [r.id for r in M.hub_rows({}, dsp={}, theme_name=None, storage={}, about={})]
            self.assertEqual(
                ids, ["sound", "wireless", "display", "theme", "home", "battery", "storage", "gap", "about"]
            )
        self.assertEqual(
            PAGES,
("hub", "display", "display/timeout", "home",
             "wireless", "wireless/wifi", "wireless/wifi/country",
             "wireless/wifi/join", "wireless/wifi/detail", "wireless/wifi/other", "wireless/wifi/forget",
             "wireless/bluetooth", "wireless/bluetooth/pair", "wireless/bluetooth/detail", "wireless/bluetooth/forget",
             "usb",
             "theme", "theme/options", "theme/wallpaper", "battery", "storage", "about", "about/licences",
             "streaming", "streaming/tidal/sign-in", "streaming/tidal/quality", "streaming/tidal/sign-out",
             "streaming/qobuz/sign-in", "streaming/qobuz/quality", "streaming/qobuz/sign-out"),
        )

    def test_flag_off_hides_pages_and_hub_row(self):
        with _flag(False):
            self.assertFalse(radio_settings_enabled())
            self.assertIsNone(resolve_link("wifi"))
            self.assertIsNone(resolve_link("wireless"))
            self.assertIsNone(resolve_link("wireless/wifi/country"))
            self.assertIsNone(normalize_page("bluetooth"))
            self.assertIsNone(normalize_page("radio"))
            self.assertEqual(
                [r.id for r in M.hub_rows({}, dsp={}, theme_name=None, storage={}, about={})],
                ["sound", "display", "theme", "home", "battery", "storage", "gap", "about"],
            )


class FormatTests(unittest.TestCase):
    def test_signal_and_labels(self):
        self.assertEqual(M.signal_bars(-48), 4)
        self.assertEqual(M.signal_bars(-55), 3)
        self.assertEqual(M.signal_bars(-70), 2)
        self.assertEqual(M.signal_bars(-80), 1)
        self.assertEqual(M.signal_bars(-90), 0)
        self.assertEqual(M.signal_bars(None), 0)
        self.assertEqual(M.network_label(""), "hidden network")
        self.assertEqual(M.network_label("Home 5G"), "Home 5G")
        self.assertEqual(M.device_label("", "AA:BB:CC:DD:EE:02"), "AA:BB:CC:DD:EE:02")
        self.assertEqual(M.device_label("WH-1000XM5", "11:22:33:44:55:66"), "WH-1000XM5")

    def test_wireless_summary(self):
        self.assertEqual(M.wireless_summary({}), "off")
        self.assertEqual(M.wireless_summary({"wifi": {"state": "on"}, "bluetooth": {"state": "off"}}), "wi-fi")
        self.assertEqual(M.wireless_summary({"wifi": {"state": "connected"}}), "connected")
        self.assertEqual(
            M.wireless_summary({"wifi": {"state": "connected"}, "bluetooth": {"state": "on"}}),
            "wi-fi, bluetooth",
        )
        self.assertEqual(M.wireless_summary({"bluetooth": {"state": "on"}}), "bluetooth")


class RowTests(unittest.TestCase):
    def ids(self, rows):
        return [r.id for r in rows]

    def test_wifi_off_and_on(self):
        off = M.wifi_rows({"wifi": {"state": "off", "enabled": False}})
        self.assertEqual(off[0].kind, "toggle")
        self.assertFalse(off[0].on)
        self.assertIn("turn wi-fi on to see networks", [r.label for r in off])
        self.assertFalse(any(r.kind == "scan" for r in off))

        on = M.wifi_rows({"wifi": {"state": "on", "enabled": True, "scan": WIFI_SCAN}})
        self.assertTrue(on[0].on)
        labels = [r.label for r in on if r.kind == "scan"]
        self.assertEqual(labels, ["Home 5G", "Home", "Cafe", "hidden network"])
        self.assertTrue(next(r for r in on if r.label == "Home 5G").on)  # secure
        self.assertFalse(next(r for r in on if r.label == "Cafe").on)
        self.assertEqual(next(r for r in on if r.label == "Home 5G").pct, 4)
        self.assertNotIn("joining a network is not available yet", [r.label for r in on])

        connected = M.wifi_rows({"wifi": {"state": "connected", "enabled": True, "scan": []}})
        self.assertTrue(any(r.id == "wifi-connected" and r.selected for r in connected))
        scanning = M.wifi_rows({"wifi": {"state": "on", "scan": []}}, scanning=True)
        self.assertIn("scanning", [r.label for r in scanning])

    def test_bluetooth_off_and_on(self):
        off = M.bluetooth_rows({"bluetooth": {"state": "off"}})
        self.assertFalse(off[0].on)
        self.assertIn("turn bluetooth on to see devices", [r.label for r in off])
        on = M.bluetooth_rows({"bluetooth": {"state": "on", "scan": BT_SCAN}})
        self.assertTrue(on[0].on)
        labels = [r.label for r in on if r.kind == "scan"]
        self.assertEqual(labels, ["WH-1000XM5", "LE watch", "AA:BB:CC:DD:EE:02"])
        self.assertNotIn("pairing is not available yet", [r.label for r in on])

    def test_scan_and_note_rows_have_no_hits(self):
        from capstan_settings import layout as L
        rows = M.wifi_rows({"wifi": {"state": "on", "enabled": True, "scan": WIFI_SCAN}})
        hits = [h for h, _ in L.row_hits(rows)]
        self.assertTrue(any(h == "toggle:wifi" or h.startswith("help:wifi") for h in hits))
        self.assertFalse(any("net:" in h or "join" in h or h.startswith("open:") for h in hits))


class SourceTests(unittest.TestCase):
    def test_read_radio_file_and_missing(self):
        self.assertEqual(sources.read_radio("/no/such/radio.json"), {"wifi": {}, "bluetooth": {}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "radio.json"
            path.write_text(json.dumps({
                "wifi": {"state": "off", "enabled": False},
                "bluetooth": {"state": "on", "enabled": True, "adapter": "hci0"},
            }))
            data = sources.read_radio(path)
            self.assertEqual(data["wifi"]["state"], "off")
            self.assertEqual(data["bluetooth"]["adapter"], "hci0")


class SysctlMockTests(unittest.TestCase):
    def test_set_and_scan_go_through_the_runner_only(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "state": "on", "enabled": True}), "")

        with mock.patch.object(sysctl, "_send_json_line", side_effect=AssertionError("socket used")):
            with mock.patch("subprocess.run", side_effect=AssertionError("subprocess.run used")):
                out = sysctl.set_radio("wifi", True, runner=runner)
                self.assertTrue(out["ok"])
                out = sysctl.scan_radio("bluetooth", runner=runner)
                self.assertTrue(out["ok"])
        self.assertEqual(calls, [
            ["capstan-sys", "wifi", "on"],
            ["capstan-sys", "bluetooth", "scan"],
        ])

    def test_unknown_request_still_rejected(self):
        def runner(cmd, **kw):  # noqa: ANN001
            raise AssertionError("runner should not run for an unknown cmd")
        res = sysctl.sys_request({"cmd": "nope"}, runner=runner)
        self.assertFalse(res["ok"])


class StateTests(unittest.TestCase):
    def test_open_view_stays_hidden_without_the_flag(self):
        with _flag(False):
            st = state()
            self.assertFalse(st.open_view("wifi"))
            self.assertFalse(st.open_view("wireless"))
            self.assertNotIn("wireless", [r.id for r in st.rows("hub")])

    def test_toggle_is_optimistic_and_uses_the_runner(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd, 0,
                json.dumps({"ok": True, "radio": "wifi", "enabled": True, "state": "on", "scan": []}),
                "",
            )

        jobs = Jobs()
        with _flag(True):
            st = state(spawn=jobs, sys_runner=runner)
            st.writes.spawn = jobs
            st.radio = {"wifi": {"state": "off", "enabled": False}, "bluetooth": {"state": "off"}}
            self.assertTrue(st.open_view("wireless/wifi"))
            self.assertEqual(st.page, "wireless/wifi")
            self.assertFalse(next(r for r in st.rows() if r.id == "wifi").on)
            self.assertEqual(st.handle_hit("toggle:wifi"), "redraw")
            self.assertEqual(calls, [])  # tap itself never calls capstan-sys
            self.assertTrue(next(r for r in st.rows() if r.id == "wifi").on)
            self.assertEqual(next(r for r in st.rows() if r.kind == "note").label, "turning on")
            jobs.run_all()
            self.assertEqual(calls, [
                ["capstan-sys", "wifi", "country"],
                ["capstan-sys", "wifi", "on"],
                ["capstan-sys", "wifi", "scan"],
            ])
            self.assertEqual((st.radio["wifi"]["state"], st.radio["wifi"]["enabled"]), ("on", True))

    def test_toggle_failure_rolls_back_without_a_scan(self):
        def runner(cmd, **kw):  # noqa: ANN001
            return subprocess.CompletedProcess(cmd, 1, json.dumps({"ok": False, "error": "busy"}), "")

        jobs = Jobs()
        with _flag(True):
            st = state(spawn=jobs, sys_runner=runner)
            st.writes.spawn = jobs
            st.radio = {"wifi": {"state": "off", "enabled": False}, "bluetooth": {}}
            st.open_view("wifi")
            st.handle_hit("toggle:wifi")
            jobs.run_all()
            self.assertFalse(next(r for r in st.rows() if r.id == "wifi").on)
            self.assertEqual(st.note, "could not change wi-fi")
            self.assertFalse(st.scanning.get("wifi"))

    def test_no_scan_when_the_radio_is_off(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "{}", "")

        jobs = Jobs()
        with _flag(True):
            st = state(spawn=jobs, sys_runner=runner)
            st.radio = {"wifi": {"state": "off"}, "bluetooth": {"state": "off"}}
            st.open_view("wireless/wifi")
            st.open_view("wireless/bluetooth")
            jobs.run_all()
            # Opening Wi-Fi still reads the country; it must not start a scan.
            self.assertEqual(calls, [["capstan-sys", "wifi", "country"]])

class CountryTests(unittest.TestCase):
    def ids(self, rows):
        return [r.id for r in rows]

    def test_country_row_only_when_the_field_is_present(self):
        missing = M.wifi_rows({"wifi": {"state": "off", "enabled": False}})
        self.assertNotIn("country", self.ids(missing))
        off = M.wifi_rows({"wifi": {"state": "off", "enabled": False, "country": "00"}})
        row = next(r for r in off if r.id == "country")
        self.assertEqual(row.kind, "nav")
        self.assertEqual(row.value, "world")
        self.assertEqual(row.target, "wireless/wifi/country")
        self.assertFalse(row.selected)
        pt = M.wifi_rows({"wifi": {"state": "on", "country": "PT", "scan": []}})
        row = next(r for r in pt if r.id == "country")
        self.assertEqual(row.value, "Portugal")
        self.assertTrue(row.selected)

    def test_country_list_marks_current_and_never_marks_auto(self):
        world = M.country_rows({"wifi": {"country": "00"}}, suggested_country="PT")
        labels = {r.id: r.label for r in world}
        self.assertEqual(labels["country:auto"], "auto  ·  Portugal")
        self.assertFalse(next(r for r in world if r.id == "country:auto").selected)
        self.assertTrue(next(r for r in world if r.id == "country:00").selected)
        self.assertFalse(next(r for r in world if r.id == "country:PT").selected)
        self.assertIn("s-countries", self.ids(world))
        self.assertGreater(len(world), 10)

        pt = M.country_rows({"wifi": {"country": "PT"}}, suggested_country="PT")
        self.assertFalse(next(r for r in pt if r.id == "country:auto").selected)
        self.assertFalse(next(r for r in pt if r.id == "country:00").selected)
        self.assertTrue(next(r for r in pt if r.id == "country:PT").selected)

    def test_scan_stays_non_tappable_when_country_is_present(self):
        from capstan_settings import layout as L
        rows = M.wifi_rows({"wifi": {"state": "on", "enabled": True, "country": "00", "scan": WIFI_SCAN}})
        hits = [h for h, _ in L.row_hits(rows)]
        self.assertIn("open:wireless/wifi/country", hits)
        self.assertFalse(any("net:" in h or "join" in h for h in hits))
        countries = M.country_rows({"wifi": {"country": "00"}}, suggested_country="PT")
        self.assertIn("country:PT", [r.id for r in countries])
        chits = [h for h, _ in L.row_hits(countries)]
        # Only on-screen rows get hits; Portugal is further down the list.
        self.assertIn("choice:country:auto", chits)
        self.assertIn("choice:country:00", chits)


class CountrySysctlTests(unittest.TestCase):
    def test_read_and_set_go_through_the_runner_only(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd, 0,
                json.dumps({"ok": True, "country": "00", "suggested_country": "DE",
                            "timezone": "Europe/Berlin"}),
                "",
            )

        with mock.patch.object(sysctl, "_send_json_line", side_effect=AssertionError("socket used")):
            with mock.patch("subprocess.run", side_effect=AssertionError("subprocess.run used")):
                out = sysctl.wifi_country(runner=runner)
                self.assertEqual(out["suggested_country"], "DE")
                out = sysctl.set_wifi_country("DE", runner=runner)
                self.assertTrue(out["ok"])
                sysctl.set_wifi_country("auto", runner=runner)
                sysctl.set_wifi_country("00", runner=runner)
        self.assertEqual(calls, [
            ["capstan-sys", "wifi", "country"],
            ["capstan-sys", "wifi", "country", "DE"],
            ["capstan-sys", "wifi", "country", "auto"],
            ["capstan-sys", "wifi", "country", "00"],
        ])


class CountryStateTests(unittest.TestCase):
    def test_set_country_is_optimistic_and_uses_the_runner(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            value = cmd[-1] if len(cmd) > 3 else "00"
            if value == "auto":
                value = "DE"
            body = {"ok": True, "country": value, "suggested_country": "DE",
                    "timezone": "Europe/Berlin"}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(body), "")

        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=runner)
        st.writes.spawn = jobs
        st.radio = {"wifi": {"state": "on", "enabled": True, "country": "00", "scan": []}}
        st.country_info = {"suggested_country": "DE", "timezone": "Europe/Berlin"}
        self.assertTrue(st.open_view("wireless/wifi/country"))
        self.assertEqual(st.page, "wireless/wifi/country")
        self.assertEqual(st.handle_hit("choice:country:DE"), "redraw")
        self.assertEqual(st.radio["wifi"]["country"], "DE")
        jobs.run_all()
        self.assertIn(["capstan-sys", "wifi", "country", "DE"], calls)
        self.assertEqual(st.radio["wifi"]["country"], "DE")

    def test_auto_uses_the_suggested_country(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            value = "DE" if cmd[-1] == "auto" else cmd[-1]
            return subprocess.CompletedProcess(
                cmd, 0,
                json.dumps({"ok": True, "country": value, "suggested_country": "DE",
                            "timezone": "Europe/Berlin"}),
                "",
            )

        jobs = Jobs()
        st = state(spawn=jobs, sys_runner=runner)
        st.writes.spawn = jobs
        st.radio = {"wifi": {"state": "on", "country": "00"}}
        st.country_info = {"suggested_country": "DE"}
        st.open_view("wireless/wifi/country")
        st.handle_hit("choice:country:auto")
        self.assertEqual(st.radio["wifi"]["country"], "DE")
        jobs.run_all()
        self.assertIn(["capstan-sys", "wifi", "country", "auto"], calls)
        self.assertEqual(st.radio["wifi"]["country"], "DE")



if __name__ == "__main__":
    unittest.main()
