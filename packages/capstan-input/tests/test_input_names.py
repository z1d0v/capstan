#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-input finds the touchscreen by either evdev name: cyttsp5_mt (Sony's 5.4 driver) or cyttsp5 (upstream,
6.18 kernel), the first listed name winning when both exist; Dev logs the name it actually opened. Fake sysfs."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CAPSTAN_INPUT = Path(__file__).resolve().parents[1] / "capstan-input"
loader = importlib.machinery.SourceFileLoader("capstan_input_names", str(CAPSTAN_INPUT))
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)


class FindEvent(unittest.TestCase):
    def fake(self, names):
        root = tempfile.mkdtemp()
        for i, n in enumerate(names):
            os.makedirs(f"{root}/event{i}/device")
            Path(f"{root}/event{i}/device/name").write_text(n + "\n")
        real_glob = mod.glob.glob
        return mock.patch.object(mod.glob, "glob",
                                 lambda p: real_glob(p.replace("/sys/class/input", root)))

    def test_touch_tuple(self):
        self.assertEqual(mod.DEV_TOUCH, ("cyttsp5_mt", "cyttsp5"))

    def test_upstream_name(self):
        with self.fake(["gpio-keys", "bma4xy_acc", "cyttsp5", "30370000.snvs:snvs-powerkey"]):
            self.assertEqual(mod.find_event(mod.DEV_TOUCH), "/dev/input/event2")
            self.assertEqual(mod.find_event("gpio-keys"), "/dev/input/event0")

    def test_sony_name(self):
        with self.fake(["gpio-keys", "cyttsp5_mt"]):
            self.assertEqual(mod.find_event(mod.DEV_TOUCH), "/dev/input/event1")

    def test_first_name_wins(self):
        with self.fake(["cyttsp5", "cyttsp5_mt"]):
            self.assertEqual(mod.find_event(mod.DEV_TOUCH), "/dev/input/event1")

    def test_missing(self):
        with self.fake(["gpio-keys"]):
            self.assertIsNone(mod.find_event(mod.DEV_TOUCH))
            self.assertIsNone(mod.find_event("30370000.snvs:snvs-powerkey"))

    def test_label(self):
        d = mod.Dev(mod.DEV_TOUCH)
        self.assertEqual(d.label, "cyttsp5_mt|cyttsp5")
        self.assertEqual(mod.Dev("gpio-keys").label, "gpio-keys")


if __name__ == "__main__":
    unittest.main()
