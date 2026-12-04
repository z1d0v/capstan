#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for CXD3778GF hardware L/R channel balance control in capstan-audio-route."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
_loader = importlib.machinery.SourceFileLoader("capstan_audio_balance", str(PKG / "capstan-audio-route"))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
ar = importlib.util.module_from_spec(_spec)
_loader.exec_module(ar)


class HardwareBalanceTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self._saved = {}
        self.mixer = {
            "master volume": 20,
            "analog playback mute": False,
            "output device": "headphone",
            "headphone amp": "smaster-se",
            "headphone smaster se gain mode": "normal",
            "headphone smaster btl gain mode": "normal",
            "l balance volume": 0,
            "r balance volume": 0,
            ar.JACK_SE_CONTROL: "3pin",
            ar.JACK_BTL_CONTROL: "none",
        }
        self.writes = []

        def fake_cget(name):
            return self.mixer.get(name)

        def fake_cset(name, val):
            self.writes.append((name, val))
            self.mixer[name] = val

        for attr, val in (
            ("STATE_DIR", self._t.name),
            ("RUN_DIR", self._t.name),
            ("VOL_FILE", os.path.join(self._t.name, "volume")),
            ("MUTE_FILE", os.path.join(self._t.name, "muted")),
            ("GAIN_FILE", os.path.join(self._t.name, "gain")),
            ("BALANCE_FILE", os.path.join(self._t.name, "balance")),
            ("STATUS_FILE", os.path.join(self._t.name, "audio.json")),
            ("cget", fake_cget),
            ("cset", fake_cset),
            ("notify_dsd_policy", lambda: None),
        ):
            self._saved[attr] = getattr(ar, attr)
            setattr(ar, attr, val)

    def tearDown(self):
        for attr, val in self._saved.items():
            setattr(ar, attr, val)

    def test_balance_attenuation_polarity_and_clamping(self):
        self.assertEqual(ar.balance_attenuations(0), (0, 0))
        # Negative = shift Left -> attenuate Right channel
        self.assertEqual(ar.balance_attenuations(-4), (0, 4))
        # Positive = shift Right -> attenuate Left channel
        self.assertEqual(ar.balance_attenuations(6), (6, 0))
        # Clamped to CXD3778GF S-Master range (-56..+56)
        self.assertEqual(ar.balance_attenuations(-999), (0, 56))
        self.assertEqual(ar.balance_attenuations(999), (56, 0))

    def test_set_step_persist_and_apply_restore(self):
        r = ar.Router()
        self.assertEqual(r.balance, 0)

        # No live route yet: persist only (registers stay at 0 until apply, like set_gain).
        st = ar.handle_cmd(r, {"cmd": "balance", "op": "left", "n": 4})
        self.assertTrue(st["ok"])
        self.assertEqual(st["balance"], -4)
        self.assertEqual(st["balance_db"], -2.0)
        self.assertEqual(self.mixer["l balance volume"], 0)
        self.assertEqual(self.mixer["r balance volume"], 0)
        self.assertEqual(r.balance, -4)

        st = ar.handle_cmd(r, {"cmd": "balance", "op": "right", "n": 10})
        self.assertEqual(st["balance"], 6)
        self.assertEqual(st["balance_db"], 3.0)
        self.assertEqual(self.mixer["l balance volume"], 0)
        self.assertEqual(self.mixer["r balance volume"], 0)

        # Reloading in a fresh Router restores persisted balance on apply()
        self.mixer["l balance volume"] = 0
        self.mixer["r balance volume"] = 0
        r2 = ar.Router()
        self.assertEqual(r2.balance, 6)
        r2.apply("boot")
        self.assertEqual(self.mixer["l balance volume"], 6)
        self.assertEqual(self.mixer["r balance volume"], 0)

        st = ar.handle_cmd(r2, {"cmd": "balance", "op": "center"})
        self.assertEqual(st["balance"], 0)
        self.assertEqual(st["balance_db"], 0.0)
        self.assertEqual(self.mixer["l balance volume"], 0)
        self.assertEqual(self.mixer["r balance volume"], 0)


    def test_live_balance_change_is_mute_safe(self):
        """Live register writes are wrapped in analog mute + std timed mute, like set_gain."""
        r = ar.Router()
        r.apply("boot")
        self.assertTrue(r.active)
        self.assertEqual(r.route, "se")
        self.writes.clear()

        st = ar.handle_cmd(r, {"cmd": "balance", "op": "set", "value": -8})
        self.assertTrue(st["ok"])
        self.assertEqual(st["balance"], -8)
        self.assertEqual(self.mixer["l balance volume"], 0)
        self.assertEqual(self.mixer["r balance volume"], 8)
        self.assertEqual(self.mixer["analog playback mute"], "off")
        self.assertEqual(self.mixer["master volume"], r.user_volume)
        self.assertEqual(
            self.writes,
            [
                ("analog playback mute", "on"),
                ("master volume", 0),
                ("l balance volume", 0),
                ("r balance volume", 8),
                ("std timed mute", ar.TIMED_MUTE_MS),
                ("master volume", r.user_volume),
                ("analog playback mute", "off"),
            ],
        )

        # User-muted: write the registers but do not unmute.
        r.user_mute = True
        self.writes.clear()
        st = ar.handle_cmd(r, {"cmd": "balance", "op": "center"})
        self.assertTrue(st["ok"])
        self.assertEqual(st["balance"], 0)
        self.assertEqual(
            self.writes,
            [
                ("analog playback mute", "on"),
                ("master volume", 0),
                ("l balance volume", 0),
                ("r balance volume", 0),
                ("master volume", 0),
            ],
        )
        self.assertEqual(self.mixer["analog playback mute"], "on")

    def test_parse_argv(self):
        self.assertEqual(ar.parse_argv(["balance", "get"]), ("get", {"cmd": "balance", "op": "get"}))
        self.assertEqual(ar.parse_argv(["balance", "center"]), ("client", {"cmd": "balance", "op": "center"}))
        self.assertEqual(ar.parse_argv(["balance", "left"]), ("client", {"cmd": "balance", "op": "left", "n": 1}))
        self.assertEqual(ar.parse_argv(["balance", "right", "3"]),
                         ("client", {"cmd": "balance", "op": "right", "n": 3}))
        self.assertEqual(ar.parse_argv(["balance", "set", "-8"]),
                         ("client", {"cmd": "balance", "op": "set", "value": -8}))
        with self.assertRaises(ValueError):
            ar.parse_argv(["balance", "bogus"])


if __name__ == "__main__":
    unittest.main()
