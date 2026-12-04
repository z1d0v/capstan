#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys session compositor: argument parsing and the capstan-compositor wrapper. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CAPSTAN_SYS = Path(__file__).resolve().parents[1] / "capstan-sys"
loader = importlib.machinery.SourceFileLoader("capstan_sys_session", str(CAPSTAN_SYS))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class SessionCompositor(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(m.parse_argv(["session", "compositor"])[1]["value"], "status")
        for v in ("status", "sway", "hyprland"):
            kind, req, _ = m.parse_argv(["session", "compositor", v])
            self.assertEqual((kind, req["value"]), ("session", v))
        for bad in (["session"], ["session", "compositor", "weston"], ["session", "x", "sway"],
                    ["session", "compositor", "sway", "now"]):
            with self.assertRaises(ValueError):
                m.parse_argv(bad)

    def test_wrapper(self):
        with tempfile.TemporaryDirectory() as t:
            log = Path(t, "log")
            helper = Path(t, "capstan-compositor")
            helper.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
            helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
            with mock.patch.dict(os.environ, {"CAPSTAN_COMPOSITOR_BIN": str(helper)}):
                self.assertEqual(m.session_compositor("status"), 0)
                with mock.patch.object(m.os, "geteuid", return_value=0):
                    self.assertEqual(m.session_compositor("hyprland"), 0)
                with mock.patch.object(m.os, "geteuid", return_value=1000), \
                        mock.patch.object(m, "try_sudo_self", return_value=0) as sudo:
                    self.assertEqual(m.session_compositor("sway"), 0)
                    sudo.assert_called_once_with(["session", "compositor", "sway"])
            self.assertEqual(log.read_text().splitlines(), ["session get", "session set hyprland"])


if __name__ == "__main__":
    unittest.main()
