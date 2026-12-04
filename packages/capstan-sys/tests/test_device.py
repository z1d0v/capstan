#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan_device (device.json, device-tree detection) and capstan-sys's `device` verb and AM2-only gate.
Fake /proc/device-tree directories with mocked compatible/model strings; box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import capstan_device as cdev  # noqa: E402
import capstan_dsp as cd  # noqa: E402

CAPSTAN_SYS = HERE / "capstan-sys"
loader = importlib.machinery.SourceFileLoader("capstan_sys_device", str(CAPSTAN_SYS))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

AM2_JSON = REPO / "devices/am2/capstan-device-am2/device.json"
# What the AM2's own device tree says (Sony's imx8mp-icx1298-*.dts: NXP's EVK compatible, model ICX1298).
AM2_DT = (b"fsl,imx8mp-evk\0fsl,imx8mp\0", b"ICX1298\0")
NXP_EVK_DT = (b"fsl,imx8mp-evk\0fsl,imx8mp\0", b"NXP i.MX8MPlus EVK board\0")
PHONE_DT = (b"motorola,example\0qcom,example-soc\0", b"Motorola example phone\0")
SIGNATURE_LIKE = {"schema": 1, "id": "example-phone", "model": "Example", "vendor": "Example",
                  "dt_compatible": ["motorola,example"], "dt_model": "Motorola"}


class Fake(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.t = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def dt(self, pair, name="dt"):
        d = self.t / name
        d.mkdir()
        (d / "compatible").write_bytes(pair[0])
        (d / "model").write_bytes(pair[1])
        return str(d)

    def desc_file(self, obj, name="device.json"):
        p = self.t / name
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj))
        return str(p)


class TestDescription(Fake):
    def test_builtin_equals_shipped_am2_json(self):
        self.assertEqual(json.loads(AM2_JSON.read_text()), cdev.AM2)

    def test_missing_broken_or_other_schema_falls_back_to_am2(self):
        self.assertEqual(cdev.load(str(self.t / "nope.json")), cdev.AM2)
        self.assertEqual(cdev.load(self.desc_file("{not json")), cdev.AM2)
        self.assertEqual(cdev.load(self.desc_file({"schema": 2, "id": "x"})), cdev.AM2)
        self.assertEqual(cdev.load(self.desc_file({"schema": 1})), cdev.AM2)

    def test_other_device_loads_as_is_and_values_fall_back(self):
        d = cdev.load(self.desc_file(dict(SIGNATURE_LIKE, backlight={"device": "panel0", "floor_pct": 2})))
        self.assertEqual(d["id"], "example-phone")
        self.assertEqual(cdev.value(d, "backlight", "device"), "panel0")
        self.assertEqual(cdev.value(d, "backlight", "floor_pct"), 2)
        self.assertEqual(cdev.value(d, "backlight", "max"), 255)           # AM2 fallback
        self.assertEqual(cdev.output(d, "btl", "jack_control"), "jack status btl")

    def test_am2_values_capstan_sys_uses(self):
        a = cdev.AM2
        self.assertEqual(cdev.value(a, "battery", "care_mode_path"), "/sys/bus/i2c/devices/3-006b/care_mode")
        self.assertEqual(cdev.input_names(a), ("30370000.snvs:snvs-powerkey", "gpio-keys", "cyttsp5_mt", "cyttsp5"))
        self.assertEqual([o["id"] for o in a["outputs"]], ["se", "btl"])
        self.assertEqual([k["code"] for k in a["keys"]], [116, 115, 114, 164, 163, 165])


class TestConstantsUnchanged(unittest.TestCase):
    """Without a device package the module constants are exactly the pre-device.json AM2 values."""

    def test_capstan_sys_constants(self):
        if os.path.exists("/usr/share/capstan/device.json"):
            self.skipTest("a device description is installed on this host")
        self.assertEqual(m.CARE_MODE_PATH, "/sys/bus/i2c/devices/3-006b/care_mode")
        self.assertIs(m.BATTERY_CARE_DEFAULT, True)
        self.assertEqual(m.BATTERY_DIR, "/sys/class/power_supply/battery")
        self.assertEqual(m.CHARGER_DIR, "/sys/class/power_supply/bq25898-charger")
        self.assertEqual(m.BACKLIGHT_DIR, "/sys/class/backlight/pwm_backlight")
        self.assertEqual(m.DRM_DPMS_GLOB, "/sys/class/drm/card*-DSI-1/dpms")
        self.assertEqual(set(m.INPUT_NAMES), {"gpio-keys", "30370000.snvs:snvs-powerkey", "cyttsp5_mt", "cyttsp5"})
        self.assertEqual((m.BACKLIGHT_MAX_DEFAULT, m.BRIGHT_FLOOR_PCT, m.BRIGHT_STEP_PCT), (255, 5, 5))
        self.assertEqual((cd.ALSA_CARD, cd.JACK_BTL_CONTROL), ("imxaudiocxd3778", "jack status btl"))

    def test_brightness_floor_and_step_identical(self):
        s = m.Sys.__new__(m.Sys)
        for mx in (1, 19, 20, 100, 255, 1023, 4095):
            s.backlight, s._max_cache = None, mx
            self.assertEqual(s.brightness_floor(), max(1, int((mx * 5 + 99) // 100)))
            self.assertEqual(s.brightness_step(), max(1, mx // 20))

    def test_jack_btl_uses_card_and_control(self):
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, ": values=btl\n", "")
        d = cd.Dsp(root=tempfile.mkdtemp(), run=run)
        self.assertEqual(d.read_jack_btl(), "btl")
        self.assertEqual(calls, [["amixer", "-c", "imxaudiocxd3778", "cget", "name=jack status btl"]])


class TestDetect(Fake):
    def test_am2_matches(self):
        info = cdev.detect(cdev.AM2, self.dt(AM2_DT))
        self.assertEqual((info["state"], info["id"], info["model"]), ("match", "sony-nw-wm1am2", "NW-WM1AM2"))
        self.assertTrue(cdev.is_am2(info))
        self.assertEqual(info["dt_compatible"], ["fsl,imx8mp-evk", "fsl,imx8mp"])

    def test_plain_imx8mp_evk_is_not_the_am2(self):
        info = cdev.detect(cdev.AM2, self.dt(NXP_EVK_DT))
        self.assertEqual(info["state"], "mismatch")
        self.assertFalse(cdev.is_am2(info))

    def test_phone_is_not_the_am2(self):
        info = cdev.detect(cdev.AM2, self.dt(PHONE_DT))
        self.assertEqual(info["state"], "mismatch")
        msg = cdev.refuse_unless_am2("battery care", info)
        self.assertIn("only for the Sony NW-WM1AM2", msg)
        self.assertIn("Motorola example phone", msg)

    def test_no_device_tree_is_unknown_and_allowed_for_the_am2(self):
        info = cdev.detect(cdev.AM2, str(self.t / "none"))
        self.assertEqual(info["state"], "unknown")
        self.assertIsNone(cdev.refuse_unless_am2("battery care", info))

    def test_other_description_on_its_own_hardware(self):
        info = cdev.detect(SIGNATURE_LIKE, self.dt(PHONE_DT))
        self.assertEqual((info["state"], info["id"]), ("match", "example-phone"))
        self.assertIsNotNone(cdev.refuse_unless_am2("display mode", info))


class TestGate(Fake):
    def gate(self, pair, desc=None):
        root = self.dt(pair) if pair else str(self.t / "none")
        return mock.patch.multiple(cdev, DT_ROOT=root), mock.patch.dict(m.__dict__, {"DEVICE": desc or cdev.AM2})

    AM2_ONLY_REQS = [
        {"cmd": "battery", "op": "care", "value": "on"},
        {"cmd": "battery", "op": "care", "value": "get"},
        {"cmd": "display", "op": "mode", "value": "dim"},
        {"cmd": "dsp", "op": "dsd-native", "value": "btl"},
        {"cmd": "dsp", "op": "dsd-gain", "value": 3},
        {"cmd": "dsp", "op": "dsd-apply"},
    ]

    def test_am2_only_verbs_refused_on_other_hardware(self):
        a, b = self.gate(PHONE_DT)
        with a, b:
            for req in self.AM2_ONLY_REQS:
                st = m.handle_cmd(None, dict(req))       # refused before the Sys object is touched
                self.assertFalse(st["ok"], req)
                self.assertEqual(st["exit"], m.EXIT_NOT_THIS_DEVICE)
                self.assertIn("only for the Sony NW-WM1AM2", st["error"])

    def test_am2_only_verbs_allowed_on_the_am2(self):
        for pair in (AM2_DT, None):
            a, b = self.gate(pair)
            with a, b:
                for req in self.AM2_ONLY_REQS:
                    self.assertIsNone(m.am2_gate(req), (pair, req))

    def test_shared_verbs_never_gated(self):
        a, b = self.gate(PHONE_DT)
        with a, b:
            for req in ({"cmd": "status"}, {"cmd": "brightness", "op": "get"}, {"cmd": "display", "op": "status"},
                        {"cmd": "display", "op": "idle-dim", "value": 30}, {"cmd": "dsp", "op": "eq"},
                        {"cmd": "wifi", "op": "status"}, {"cmd": "power", "action": "reboot"}):
                self.assertIsNone(m.am2_gate(req), req)

    def test_exit_code_5_from_client(self):
        with mock.patch.object(m, "send_socket", return_value={"ok": False, "error": "x", "exit": 5}), \
                mock.patch("sys.stderr"), mock.patch("sys.stdout"):
            self.assertEqual(m.client_or_direct({"cmd": "battery", "op": "care"}), 5)


class TestDeviceVerb(Fake):
    def run_cli(self, *args, dt=None, desc=None):
        env = dict(os.environ, CAPSTAN_DT_ROOT=dt or str(self.t / "none"),
                   CAPSTAN_DEVICE_JSON=desc or str(self.t / "missing.json"))
        return subprocess.run([sys.executable, str(CAPSTAN_SYS), "device", *args], env=env,
                              capture_output=True, text=True)

    def test_text_and_json_on_am2(self):
        r = self.run_cli(dt=self.dt(AM2_DT))
        self.assertEqual((r.returncode, r.stdout), (0, "sony-nw-wm1am2 NW-WM1AM2\n"))
        r = self.run_cli("--json", dt=self.dt(AM2_DT, "dt2"), desc=str(AM2_JSON))
        info = json.loads(r.stdout)
        self.assertEqual((r.returncode, info["state"], info["dt_model"]), (0, "match", "ICX1298"))
        self.assertEqual(info["description"], str(AM2_JSON))

    def test_other_hardware_exits_1(self):
        r = self.run_cli(dt=self.dt(PHONE_DT))
        self.assertEqual(r.returncode, 1)
        self.assertIn("mismatch", r.stdout)
        self.assertIn("Motorola example phone", r.stdout)

    def test_no_device_tree(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 0)
        self.assertIn("unknown", r.stdout)

    def test_bad_args(self):
        self.assertEqual(self.run_cli("--yaml").returncode, 2)

    def test_battery_care_refused_from_cli_on_other_hardware(self):
        env = dict(os.environ, CAPSTAN_DT_ROOT=self.dt(PHONE_DT), CAPSTAN_DEVICE_JSON=str(self.t / "missing.json"))
        with mock.patch.dict(os.environ, env):
            a = mock.patch.multiple(cdev, DT_ROOT=env["CAPSTAN_DT_ROOT"])
            with a, mock.patch.object(m, "send_socket", side_effect=OSError("no daemon")), \
                    mock.patch.object(m.os, "geteuid", return_value=0), \
                    mock.patch.object(m, "RUN_DIR", str(self.t / "run")), \
                    mock.patch.object(m, "STATE_DIR", str(self.t / "state")), \
                    mock.patch.object(m, "Sys", lambda: None), \
                    mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
                rc = m.client_or_direct({"cmd": "battery", "op": "care", "value": "on"})
        self.assertEqual(rc, 5)
        self.assertIn("only for the Sony NW-WM1AM2", "".join(str(c) for c in err.write.call_args_list))


if __name__ == "__main__":
    unittest.main()
