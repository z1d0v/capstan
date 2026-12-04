#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-audio-route direct libasound ctypes mixer control + amixer fallback. Box only."""
from __future__ import annotations

import ctypes
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_audio_route_alsa", str(PKG / "capstan-audio-route"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class _FakeAlsaLib:
    """In-memory fake of libasound's snd_ctl_* C API using opaque integer handles."""

    def __init__(self, controls, fail_once_on_read=False):
        # controls: name -> {"type": int, "count": int, "items": [...], "values": [...]}
        self.controls = controls
        self.fail_once_on_read = fail_once_on_read
        self.opens = []
        self.closes = 0
        self._next_id = 100
        self._objs = {}  # handle int -> dict

    def _alloc(self, kind):
        self._next_id += 1
        self._objs[self._next_id] = {"kind": kind}
        return self._next_id

    def _ptr(self, p):
        return p.value if isinstance(p, ctypes.c_void_p) else int(p)

    def snd_ctl_open(self, out_ptr, dev, mode):
        dev_s = dev.decode() if isinstance(dev, bytes) else str(dev)
        self.opens.append(dev_s)
        h = self._alloc("ctl")
        out_ptr._obj.value = h
        return 0

    def snd_ctl_close(self, h):
        self.closes += 1
        self._objs.pop(self._ptr(h), None)
        return 0

    def snd_ctl_elem_id_malloc(self, out_ptr):
        out_ptr._obj.value = self._alloc("id")
        return 0

    def snd_ctl_elem_id_free(self, h):
        self._objs.pop(self._ptr(h), None)

    def snd_ctl_elem_id_set_interface(self, h, iface):
        self._objs[self._ptr(h)]["iface"] = iface

    def snd_ctl_elem_id_set_name(self, h, name):
        self._objs[self._ptr(h)]["name"] = name.decode()

    def snd_ctl_elem_info_malloc(self, out_ptr):
        out_ptr._obj.value = self._alloc("info")
        return 0

    def snd_ctl_elem_info_free(self, h):
        self._objs.pop(self._ptr(h), None)

    def snd_ctl_elem_info_set_id(self, h, eid):
        self._objs[self._ptr(h)]["name"] = self._objs[self._ptr(eid)]["name"]

    def snd_ctl_elem_info(self, ctl, info):
        name = self._objs[self._ptr(info)]["name"]
        if name not in self.controls:
            return -2
        return 0

    def snd_ctl_elem_info_get_type(self, info):
        return self.controls[self._objs[self._ptr(info)]["name"]]["type"]

    def snd_ctl_elem_info_get_count(self, info):
        return self.controls[self._objs[self._ptr(info)]["name"]].get("count", 1)

    def _rng(self, info):
        return self.controls[self._objs[self._ptr(info)]["name"]].get("range", (0, 1))

    def snd_ctl_elem_info_get_min(self, info):
        return self._rng(info)[0]

    def snd_ctl_elem_info_get_max(self, info):
        return self._rng(info)[1]

    snd_ctl_elem_info_get_min64 = snd_ctl_elem_info_get_min
    snd_ctl_elem_info_get_max64 = snd_ctl_elem_info_get_max

    def snd_ctl_elem_info_get_items(self, info):
        return len(self.controls[self._objs[self._ptr(info)]["name"]].get("items", ()))

    def snd_ctl_elem_info_set_item(self, info, idx):
        self._objs[self._ptr(info)]["item"] = idx

    def snd_ctl_elem_info_get_item_name(self, info):
        o = self._objs[self._ptr(info)]
        return self.controls[o["name"]]["items"][o["item"]].encode()

    def snd_ctl_elem_value_malloc(self, out_ptr):
        out_ptr._obj.value = self._alloc("val")
        return 0

    def snd_ctl_elem_value_free(self, h):
        self._objs.pop(self._ptr(h), None)

    def snd_ctl_elem_value_set_id(self, val, eid):
        o = self._objs[self._ptr(val)]
        o["name"] = self._objs[self._ptr(eid)]["name"]
        o["values"] = {}

    def snd_ctl_elem_read(self, ctl, val):
        if self.fail_once_on_read:
            self.fail_once_on_read = False
            return -19  # ENODEV
        o = self._objs[self._ptr(val)]
        c = self.controls.get(o["name"])
        if c is None:
            return -2
        o["values"] = dict(enumerate(c["values"]))
        return 0

    def snd_ctl_elem_write(self, ctl, val):
        o = self._objs[self._ptr(val)]
        c = self.controls.get(o["name"])
        if c is None:
            return -2
        count = c.get("count", 1)
        c["values"] = [o["values"][i] for i in range(count)]
        return 0

    def snd_ctl_elem_value_get_boolean(self, val, i):
        return int(self._objs[self._ptr(val)]["values"][i])

    def snd_ctl_elem_value_set_boolean(self, val, i, v):
        self._objs[self._ptr(val)]["values"][i] = int(bool(v))

    def snd_ctl_elem_value_get_integer(self, val, i):
        return int(self._objs[self._ptr(val)]["values"][i])

    def snd_ctl_elem_value_set_integer(self, val, i, v):
        self._objs[self._ptr(val)]["values"][i] = int(v)

    def snd_ctl_elem_value_get_integer64(self, val, i):
        return int(self._objs[self._ptr(val)]["values"][i])

    def snd_ctl_elem_value_set_integer64(self, val, i, v):
        self._objs[self._ptr(val)]["values"][i] = int(v)

    def snd_ctl_elem_value_get_enumerated(self, val, i):
        return int(self._objs[self._ptr(val)]["values"][i])

    def snd_ctl_elem_value_set_enumerated(self, val, i, v):
        self._objs[self._ptr(val)]["values"][i] = int(v)

    def snd_strerror(self, rc):
        return f"err {rc}".encode()


def _sample_controls():
    return {
        "master volume": {"type": m._SND_CTL_ELEM_TYPE_INTEGER, "count": 1, "values": [20], "range": (0, 120)},
        "analog playback mute": {"type": m._SND_CTL_ELEM_TYPE_BOOLEAN, "count": 1, "values": [1]},
        "headphone amp": {
            "type": m._SND_CTL_ELEM_TYPE_ENUMERATED,
            "count": 1,
            "items": ["normal", "smaster-se", "smaster-btl"],
            "values": [1],
        },
        "stereo test": {"type": m._SND_CTL_ELEM_TYPE_INTEGER, "count": 2, "values": [10, 10], "range": (0, 100)},
        "big counter": {"type": m._SND_CTL_ELEM_TYPE_INTEGER64, "count": 1, "values": [5], "range": (-1000, 1000)},
    }


class TestAlsaCtl(unittest.TestCase):
    def setUp(self):
        m._close_alsa_ctl()
        m._ALSA_CTL_DISABLED = False
        self.addCleanup(m._close_alsa_ctl)

    def test_get_and_set_all_types_without_amixer(self):
        fake = _FakeAlsaLib(_sample_controls())
        ctl = m._AlsaCtl("imxaudiocxd3778", lib=fake)
        self.addCleanup(ctl.close)
        self.assertEqual(ctl.cget("master volume"), 20)
        self.assertIs(ctl.cget("analog playback mute"), True)
        self.assertEqual(ctl.cget("headphone amp"), "smaster-se")
        self.assertEqual(fake.opens, ["hw:CARD=imxaudiocxd3778"])

        ctl.cset("master volume", 45)
        ctl.cset("analog playback mute", "off")
        ctl.cset("headphone amp", "smaster-btl")
        ctl.cset("stereo test", 77)
        self.assertEqual(ctl.cget("master volume"), 45)
        self.assertIs(ctl.cget("analog playback mute"), False)
        self.assertEqual(ctl.cget("headphone amp"), "smaster-btl")
        self.assertEqual(fake.controls["stereo test"]["values"], [77, 77])
        # Single open reused across all calls, zero leaked elem allocations
        self.assertEqual(len(fake.opens), 1)
        self.assertEqual(len(fake._objs), 1)  # only the open ctl handle

    def test_integer_writes_are_clamped_like_amixer(self):
        fake = _FakeAlsaLib(_sample_controls())
        ctl = m._AlsaCtl("imxaudiocxd3778", lib=fake)
        self.addCleanup(ctl.close)
        ctl.cset("master volume", 500)
        self.assertEqual(fake.controls["master volume"]["values"], [120])
        ctl.cset("master volume", -7)
        self.assertEqual(fake.controls["master volume"]["values"], [0])
        ctl.cset("stereo test", 101)
        self.assertEqual(fake.controls["stereo test"]["values"], [100, 100])
        ctl.cset("big counter", 5000)
        self.assertEqual(fake.controls["big counter"]["values"], [1000])
        ctl.cset("master volume", 120)       # in range: untouched
        self.assertEqual(ctl.cget("master volume"), 120)

    def test_unparseable_value_falls_back_to_amixer(self):
        fake = _FakeAlsaLib(_sample_controls())
        ctl = m._AlsaCtl("imxaudiocxd3778", lib=fake)
        self.addCleanup(ctl.close)
        calls = []
        with mock.patch.object(m, "_get_alsa_ctl", return_value=ctl), \
             mock.patch.object(m, "amixer", side_effect=lambda *a, quiet=False: calls.append((a, quiet)) or ""):
            m.cset("master volume", "50%")           # int() fails: ValueError
            m.cset("headphone amp", "no-such-item")  # unknown enum item: ValueError
            m.cset("master volume", None)            # TypeError
        self.assertEqual([c[0] for c in calls], [
            ("cset", "name=master volume", "50%"),
            ("cset", "name=headphone amp", "no-such-item"),
            ("cset", "name=master volume", "None"),
        ])
        self.assertEqual(fake.controls["master volume"]["values"], [20])   # libasound wrote nothing

    def test_numeric_card_opens_hw_index(self):
        fake = _FakeAlsaLib(_sample_controls())
        ctl = m._AlsaCtl("1", lib=fake)
        self.addCleanup(ctl.close)
        self.assertEqual(ctl.cget("master volume"), 20)
        self.assertEqual(fake.opens, ["hw:1"])

    def test_transient_error_reopens_once(self):
        fake = _FakeAlsaLib(_sample_controls(), fail_once_on_read=True)
        ctl = m._AlsaCtl("imxaudiocxd3778", lib=fake)
        self.addCleanup(ctl.close)
        self.assertEqual(ctl.cget("master volume"), 20)
        self.assertEqual(len(fake.opens), 2)
        self.assertEqual(fake.closes, 1)

    def test_cget_and_cset_fallback_to_amixer_on_error(self):
        fake = _FakeAlsaLib({})  # no controls -> libasound raises OSError
        ctl = m._AlsaCtl("imxaudiocxd3778", lib=fake)
        self.addCleanup(ctl.close)
        amixer_calls = []

        def fake_amixer(*args, quiet=False):
            amixer_calls.append((args, quiet))
            if args[0] == "cget":
                return "; type=INTEGER,access=rw,values=1\n: values=33\n"
            return ""

        with mock.patch.object(m, "_get_alsa_ctl", return_value=ctl), \
             mock.patch.object(m, "amixer", side_effect=fake_amixer):
            self.assertEqual(m.cget("master volume"), 33)
            m.cset("master volume", 40)
        self.assertEqual(amixer_calls[0][0], ("cget", "name=master volume"))
        self.assertEqual(amixer_calls[1][0], ("cset", "name=master volume", "40"))

    def test_amixer_only_env_disables_libasound(self):
        with mock.patch.dict(m.os.environ, {"CAPSTAN_AUDIO_AMIXER_ONLY": "1"}):
            self.assertIsNone(m._get_alsa_ctl())

    def test_real_libasound_binds_cleanly_if_present(self):
        try:
            lib = ctypes.CDLL("libasound.so.2")
        except OSError:
            self.skipTest("libasound.so.2 not installed on this host")
        ctl = m._AlsaCtl("nonexistent_capstan_test_card", lib=lib)
        self.addCleanup(ctl.close)
        with self.assertRaises(OSError):
            ctl.cget("master volume")


if __name__ == "__main__":
    unittest.main()
