#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Verify the opt-in DSD Remastering MPD pipe output and unplug-pause routing."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("capstan_audio_remaster", str(PKG / "capstan-audio-route"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
ar = importlib.util.module_from_spec(_spec)
_loader.exec_module(ar)


class RemasterOutputTests(unittest.TestCase):
    def test_remaster_is_routed_for_unplug_pause(self):
        self.assertIn("remaster", ar.ROUTED_MPD_OUTPUTS)

    def test_mpd_outputs_conf_ships_disabled_remaster_pipe(self):
        text = (PKG / "mpd-outputs.conf").read_text(encoding="utf-8")
        self.assertIn('name        "remaster"', text)
        self.assertIn('command     "/usr/bin/capstan-remaster"', text)
        remaster_block = text.split('name        "remaster"', 1)[1]
        self.assertIn('enabled     "no"', remaster_block)


if __name__ == "__main__":
    unittest.main()
