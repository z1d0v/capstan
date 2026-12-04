"""device.json: AM2 fallback, invalid files, and a non-AM2 description."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from capstan_ui import device, style
from capstan_ui.device import AM2, FALLBACK_ID
from capstan_settings import model as M
from capstan_settings import sources
from capstan_shell.osd import hold_path as osd_hold_path
from capstan_shell.statusbar import bar_state_from, route_label
from testsupport.paths import capstan_repo  # noqa: E402

REPO_AM2 = capstan_repo() / "devices/am2/capstan-device-am2/device.json"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
MOTOROLA = FIXTURES / "device-motorola.json"


def _restore_am2() -> None:
    os.environ.pop("CAPSTAN_DEVICE_JSON", None)
    device.reset()
    style.apply_device_display()


class DeviceFileTests(unittest.TestCase):
    def tearDown(self):
        _restore_am2()

    def _use(self, path: Path | None) -> None:
        if path is None:
            os.environ.pop("CAPSTAN_DEVICE_JSON", None)
        else:
            os.environ["CAPSTAN_DEVICE_JSON"] = str(path)
        device.reset()
        style.apply_device_display()

    def test_missing_file_falls_back_to_am2(self):
        self._use(Path("/tmp/capstan-device-missing-no-such-file.json"))
        desc = device.load()
        self.assertEqual(desc["id"], FALLBACK_ID)
        self.assertEqual(desc["model"], "NW-WM1AM2")
        self.assertEqual(desc["vendor"], "Sony")
        self.assertEqual(device.display_width(), 720)
        self.assertEqual(device.display_height(), 1280)
        self.assertEqual(style.SCREEN_W, 720)
        self.assertEqual(style.SCREEN_H, 1280)
        self.assertTrue(device.is_am2())
        self.assertTrue(device.show_battery_care())
        self.assertTrue(device.has_radio("wifi"))
        self.assertTrue(device.has_radio("bluetooth"))
        self.assertTrue(device.has_output("se"))
        self.assertTrue(device.has_output("btl"))
        self.assertEqual(device.output_label("se"), "3.5 mm")
        self.assertEqual(device.output_label("btl"), "4.4 mm balanced")
        self.assertEqual(device.hold_path(), "/sys/bus/platform/devices/hold_switch/state")
        self.assertEqual(
            [k["id"] for k in device.keys()],
            ["power", "volume_up", "volume_down", "play_pause", "next", "previous"],
        )
        self.assertEqual(route_label("se"), "3.5 mm")
        self.assertEqual(route_label("btl"), "4.4 mm balanced")

    def test_invalid_json_falls_back_to_am2(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        bad = Path(td.name) / "device.json"
        bad.write_text("{not json", encoding="utf-8")
        self._use(bad)
        desc = device.load()
        self.assertEqual(desc["id"], FALLBACK_ID)
        self.assertEqual(device.model(), "NW-WM1AM2")
        self.assertEqual(style.SCREEN_W, 720)

    def test_wrong_schema_falls_back_to_am2(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "device.json"
        p.write_text(json.dumps({"schema": 2, "id": "other", "model": "Nope"}), encoding="utf-8")
        self._use(p)
        self.assertEqual(device.load()["id"], FALLBACK_ID)

    def test_empty_object_falls_back_to_am2(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "device.json"
        p.write_text("[]", encoding="utf-8")
        self._use(p)
        self.assertEqual(device.load()["id"], FALLBACK_ID)

    def test_builtin_am2_matches_repo_file_when_present(self):
        if not REPO_AM2.is_file():
            self.skipTest("capstan-repo AM2 device.json is not on this machine")
        repo = json.loads(REPO_AM2.read_text(encoding="utf-8"))
        self.assertEqual(repo["schema"], AM2["schema"])
        self.assertEqual(repo["id"], AM2["id"])
        self.assertEqual(repo["model"], AM2["model"])
        self.assertEqual(repo["vendor"], AM2["vendor"])
        self.assertEqual(repo["display"]["width"], AM2["display"]["width"])
        self.assertEqual(repo["display"]["height"], AM2["display"]["height"])
        self.assertEqual([o["id"] for o in repo["outputs"]], [o["id"] for o in AM2["outputs"]])
        self.assertEqual([o["label"] for o in repo["outputs"]], [o["label"] for o in AM2["outputs"]])
        self.assertEqual(set(repo["radios"]), set(AM2["radios"]))
        self.assertEqual(
            [s["path"] for s in repo["switches"] if s["id"] == "hold"],
            [s["path"] for s in AM2["switches"] if s["id"] == "hold"],
        )
        # Loading the official file must look like the built-in fallback.
        self._use(REPO_AM2)
        loaded = device.load()
        self.assertEqual(loaded["id"], FALLBACK_ID)
        self.assertEqual(device.output_label("btl"), "4.4 mm balanced")
        self.assertEqual(style.SCREEN_W, 720)

    def test_cached_until_reset(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "device.json"
        p.write_text(json.dumps({"schema": 1, "id": "first", "model": "First"}), encoding="utf-8")
        self._use(p)
        self.assertEqual(device.load()["id"], "first")
        p.write_text(json.dumps({"schema": 1, "id": "second", "model": "Second"}), encoding="utf-8")
        self.assertEqual(device.load()["id"], "first")
        device.reset()
        self.assertEqual(device.load()["id"], "second")


class MotorolaDeviceTests(unittest.TestCase):
    def setUp(self):
        os.environ["CAPSTAN_DEVICE_JSON"] = str(MOTOROLA)
        device.reset()
        style.apply_device_display()

    def tearDown(self):
        _restore_am2()

    def test_identity_and_display(self):
        self.assertEqual(device.device_id(), "motorola-demo")
        self.assertFalse(device.is_am2())
        self.assertEqual(device.vendor(), "Motorola")
        self.assertEqual(device.model(), "Demo Phone")
        self.assertEqual(device.display_width(), 480)
        self.assertEqual(device.display_height(), 960)
        self.assertEqual(style.SCREEN_W, 480)
        self.assertEqual(style.SCREEN_H, 960)

    def test_hides_btl_and_bluetooth_and_care_and_hold(self):
        self.assertTrue(device.has_output("se"))
        self.assertFalse(device.has_output("btl"))
        self.assertEqual(device.output_label("se"), "3.5 mm")
        self.assertIsNone(device.output_label("btl"))
        self.assertIsNone(route_label("btl"))
        self.assertTrue(device.has_radio("wifi"))
        self.assertFalse(device.has_radio("bluetooth"))
        self.assertFalse(device.show_battery_care())
        self.assertIsNone(device.hold_path())
        # osd hold path must not fall back to the AM2 sysfs node
        self.assertNotEqual(str(osd_hold_path()), "/sys/bus/platform/devices/hold_switch/state")
        self.assertFalse(device.has_key("play_pause"))
        self.assertTrue(device.has_key("power"))
        self.assertEqual(device.key_help_names(), ["power", "volume up", "volume down"])

    def test_settings_rows_hide_absent_features(self):
        sys = {"battery_pct": 80, "battery_care": True, "charge_full_uah": 1000, "charge_uah": 800}
        rows = M.battery_rows(sys)
        self.assertNotIn("battery-care", [r.id for r in rows])
        radio = {"wifi": {"state": "on"}, "bluetooth": {"state": "on"}}
        wireless = M.wireless_rows(radio)
        self.assertEqual([r.id for r in wireless], ["wifi"])
        self.assertEqual(M.bluetooth_rows(radio), [])
        self.assertIn("wi-fi", M.wireless_summary(radio))
        self.assertNotIn("bluetooth", M.wireless_summary(radio))
        hub = M.hub_rows(sys, radio=radio, about={"capstan": "0.1.0"})
        self.assertIn("wireless", [r.id for r in hub])
        # A device with no radios hides the hub row.
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "device.json"
        data = json.loads(MOTOROLA.read_text())
        data["radios"] = {}
        p.write_text(json.dumps(data), encoding="utf-8")
        os.environ["CAPSTAN_DEVICE_JSON"] = str(p)
        device.reset()
        hub = M.hub_rows(sys, radio=radio, about={"capstan": "0.1.0"})
        self.assertNotIn("wireless", [r.id for r in hub])

    def test_statusbar_omits_unlisted_radio(self):
        bar = bar_state_from(
            audio={"route": "se", "volume": 20},
            radio={"wifi": {"state": "connected"}, "bluetooth": {"state": "connected"}},
        )
        self.assertEqual(bar.wifi, "connected")
        self.assertIsNone(bar.bluetooth)


class AboutIdentityTests(unittest.TestCase):
    def tearDown(self):
        _restore_am2()

    def test_about_uses_device_json_when_sys_is_unavailable(self):
        def runner(cmd, **kw):  # noqa: ANN001
            return subprocess.CompletedProcess(cmd, 1, "", "no")

        ident = sources.device_identity(runner)
        self.assertEqual(ident["model"], "NW-WM1AM2")
        self.assertEqual(ident["vendor"], "Sony")
        about = sources.read_about(runner)
        self.assertEqual(about["model"], "NW-WM1AM2")
        self.assertEqual(about["vendor"], "Sony")

    def test_about_prefers_mocked_sys_device(self):
        def runner(cmd, **kw):  # noqa: ANN001
            if cmd[:3] == ["capstan-sys", "device", "--json"]:
                body = json.dumps({"id": "sony-nw-wm1am2", "vendor": "Sony", "model": "NW-WM1AM2", "state": "unknown"})
                return subprocess.CompletedProcess(cmd, 0, body, "")
            return subprocess.CompletedProcess(cmd, 0, "capstan-ui 0.1.0-11\n", "")

        ident = sources.device_identity(runner)
        self.assertEqual(ident["model"], "NW-WM1AM2")
        about = sources.read_about(runner)
        self.assertEqual(about["model"], "NW-WM1AM2")
        self.assertEqual(about["vendor"], "Sony")

    def test_about_rows_include_vendor_when_present(self):
        rows = M.about_rows({"vendor": "Motorola", "model": "Demo Phone"})
        self.assertEqual([r.id for r in rows if r.id in {"vendor", "model"}], ["vendor", "model"])
        # Sony is implied by the model line, so no vendor row.
        rows = M.about_rows({"vendor": "Sony", "model": "NW-WM1AM2"})
        self.assertEqual([r.id for r in rows if r.id in {"vendor", "model"}], ["model"])
        # Existing call sites that only pass model stay as they were.
        rows = M.about_rows({"model": "NW-WM1AM2"})
        self.assertEqual([r.id for r in rows if r.id in {"vendor", "model"}], ["model"])
