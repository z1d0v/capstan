"""audio.json Bluetooth volume target: OSD, status bar (quick settings) and the
player's read-only audio status. Older files without the keys keep wired values."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_player import audio_status
from capstan_shell import osd
from capstan_shell.osd import audio_changes, parse_audio, panel_size, view_from_audio, view_volume, VOL_HUD_H
from capstan_shell.statusbar import BarState, bar_state_from, pack_status_bar, volume_on_bar

WIRED = dict(route="se", volume=40, user_volume=40, volume_cap=100, user_mute=False, active=True)
BT = dict(WIRED, volume_target="bluetooth", bt_volume=75, bt_volume_raw=80, bt_muted=False,
          bt_device="AA:BB:CC:DD:EE:FF", bt_name="WH-1000XM5")


class OsdBtTests(unittest.TestCase):
    def test_old_file_is_wired(self):
        s = parse_audio(WIRED)
        self.assertFalse(s.bt_active)
        self.assertEqual((s.display_volume, s.display_muted, s.bt_label), (40, False, ""))
        v = view_volume(s)
        self.assertEqual((v.volume, v.volume_cap, v.bt), (40, 100, ""))
        self.assertEqual(panel_size(v)[1], VOL_HUD_H)

    def test_bt_target_shows_bt_values(self):
        s = parse_audio(BT)
        self.assertTrue(s.bt_active)
        v = view_volume(s)
        self.assertEqual((v.volume, v.volume_cap, v.bt), (75, 120, "WH-1000XM5"))
        self.assertGreater(panel_size(v)[1], VOL_HUD_H)
        self.assertEqual(parse_audio(dict(BT, bt_name=""))  .bt_label, "BT")

    def test_null_bt_volume_falls_back_to_wired(self):
        s = parse_audio(dict(BT, bt_volume=None))
        self.assertFalse(s.bt_active)
        self.assertEqual((s.display_volume, s.bt_label), (40, ""))
        self.assertFalse(parse_audio(dict(BT, bt_volume="x")).bt_active)
        self.assertEqual(parse_audio(dict(BT, bt_volume=500)).display_volume, 120)

    def test_target_wired_ignores_bt_keys(self):
        s = parse_audio(dict(BT, volume_target="wired"))
        self.assertEqual(s.display_volume, 40)

    def test_bt_mute_and_changes(self):
        a, b = parse_audio(BT), parse_audio(dict(BT, bt_muted=True))
        self.assertEqual(audio_changes(a, b), frozenset({"mute"}))
        v = view_from_audio(a, b)
        self.assertEqual((v.kind, v.bt), ("muted", "WH-1000XM5"))
        # wired user_mute while BT is the target is not heard: no OSD
        self.assertEqual(audio_changes(a, parse_audio(dict(BT, user_mute=True))), frozenset())
        # bt level change shows the volume view with the BT value
        v = view_from_audio(a, parse_audio(dict(BT, bt_volume=80)))
        self.assertEqual((v.kind, v.volume), ("volume", 80))
        # wired volume moving underneath is silent
        self.assertEqual(audio_changes(a, parse_audio(dict(BT, volume=10, user_volume=10))), frozenset())

    def test_switching_target_shows_osd(self):
        self.assertIn("volume", audio_changes(parse_audio(WIRED), parse_audio(BT)))
        self.assertIn("volume", audio_changes(parse_audio(BT), parse_audio(WIRED)))

    def test_bt_hud_draws(self):
        import cairo
        look = osd.read_look()
        for view in (view_volume(parse_audio(BT)), view_volume(parse_audio(WIRED))):
            w, h = panel_size(view)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))
            osd.draw_osd(cairo.Context(surf), view, w, h, look=look)
            px, py, pw, ph = osd.volume_pill_rect(w, h)
            self.assertLessEqual(py + ph + osd.VOL_STACK_GAP + 10, h)

    def test_wired_hud_rect_unchanged(self):
        self.assertEqual(osd.volume_pill_rect()[1], float(osd.VOL_HUD_PAD))


class StatusBarBtTests(unittest.TestCase):
    def test_bar_flag_and_visibility(self):
        bar = bar_state_from(audio={"route": "none", "volume": 63, "muted": False, "volume_target": "bluetooth"})
        self.assertTrue(bar.volume_bt)
        self.assertTrue(volume_on_bar(bar))      # shown even with no cable
        self.assertEqual(pack_status_bar(bar)[2], "63")
        self.assertEqual(pack_status_bar(BarState(route="none", volume=63))[2], None)

    def test_old_audio_dict(self):
        bar = bar_state_from(audio={"route": "se", "volume": 40})
        self.assertFalse(bar.volume_bt)
        self.assertTrue(volume_on_bar(bar))

    def test_muted_bt_dash(self):
        bar = bar_state_from(audio={"route": "none", "volume": 63, "muted": True, "volume_target": "bluetooth"})
        self.assertEqual(pack_status_bar(bar)[2], "—")


class PlayerStatusBtTests(unittest.TestCase):
    def test_bt_values_read_only(self):
        s = audio_status.parse(dict(BT, bt_muted=True))
        self.assertEqual((s.volume, s.user_mute), (75, True))
        self.assertFalse(s.can_play)       # shows the existing muted toast; nothing is changed
        s = audio_status.parse(dict(BT, user_mute=True))
        self.assertEqual((s.volume, s.user_mute), (75, False))

    def test_fallbacks(self):
        self.assertEqual(audio_status.parse(dict(BT, bt_volume=None)).volume, 40)
        self.assertEqual(audio_status.parse(WIRED).volume, 40)
        self.assertEqual(audio_status.parse(dict(WIRED, user_mute=True)).user_mute, True)

    def test_player_never_sends_volume_commands(self):
        import re
        src = (ROOT / "capstan-player" / "capstan_player" / "audio_status.py").read_text()
        self.assertIsNone(re.search(r"\b(unmute|set_volume|setvol)\b", src))


if __name__ == "__main__":
    unittest.main()


class RawAudioToBarTests(unittest.TestCase):
    def test_raw_audio_json_uses_bt_level(self):
        bar = bar_state_from(audio=BT)
        self.assertEqual((bar.volume, bar.muted, bar.volume_bt), (75, False, True))
        bar = bar_state_from(audio=dict(BT, bt_muted=True))
        self.assertTrue(bar.muted)

    def test_null_bt_level_keeps_wired_number(self):
        bar = bar_state_from(audio=dict(BT, bt_volume=None))
        self.assertEqual(bar.volume, 40)

    def test_null_level_not_flagged(self):
        self.assertFalse(bar_state_from(audio=dict(BT, bt_volume=None)).volume_bt)


# --- capstan-audio 0.1.0-9: route "bluetooth" at the top level, jack under "wired" ---------------------
import json
import os
import tempfile

from capstan_shell import btstate
from capstan_shell.statusbar import route_kind, route_label, status_bar_slots

ROUTE_BT = dict(
    route="bluetooth", active=True, volume=63, volume_cap=120, muted=False, user_mute=False,
    user_volume=40,
    wired={"route": "se", "active": True, "volume": 40, "volume_cap": 100, "muted": False,
           "user_mute": False, "analog_playback_mute": False},
    # the earlier keys may still be present and must not be added on top
    volume_target="bluetooth", bt_volume=63, bt_volume_raw=67, bt_muted=False, bt_name="WH-1000XM5",
)


class _CodecEnv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "bluetooth.json"
        self._old = os.environ.get("CAPSTAN_BLUETOOTH_STATUS")
        os.environ["CAPSTAN_BLUETOOTH_STATUS"] = str(self.path)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("CAPSTAN_BLUETOOTH_STATUS", None)
        else:
            os.environ["CAPSTAN_BLUETOOTH_STATUS"] = self._old
        self.tmp.cleanup()

    def write(self, **kw):
        self.path.write_text(json.dumps(dict(connected=True, codec="LDAC", name="WH-1000XM5", **kw)))


class BtStateTests(_CodecEnv):
    def test_labels(self):
        self.assertEqual(btstate.codec_label("aptX-HD"), "aptX HD")
        for raw in (None, "", "none", "unknown"):
            self.assertEqual(btstate.codec_label(raw), "")
        self.assertEqual(btstate.parse_codec({"connected": False, "codec": "LDAC"}), "")

    def test_load(self):
        self.assertEqual(btstate.load_codec(), "")     # missing file
        self.write()
        self.assertEqual(btstate.load_codec(), "LDAC")
        self.path.write_text("not json")
        self.assertEqual(btstate.load_codec(), "")


class RouteBluetoothOsdTests(_CodecEnv):
    def test_top_level_values_used_directly(self):
        s = parse_audio(ROUTE_BT)
        self.assertTrue(s.bt_route and s.bt_active)
        self.assertEqual((s.display_volume, s.display_muted, s.display_cap), (63, False, 120))
        # no double counting: a conflicting legacy bt_volume does not win
        self.assertEqual(parse_audio(dict(ROUTE_BT, bt_volume=99)).display_volume, 63)
        self.assertEqual(parse_audio(dict(ROUTE_BT, user_mute=True)).display_muted, True)
        self.assertEqual(s.wired_route, "se")
        self.assertEqual(s.user_volume, 40)           # stays the jack's

    def test_without_legacy_keys_and_null_volume(self):
        d = {k: v for k, v in ROUTE_BT.items() if not k.startswith("bt_") and k != "volume_target"}
        self.assertEqual(parse_audio(d).display_volume, 63)
        self.assertEqual(parse_audio(dict(d, volume=None, user_volume=40)).display_volume, 40)
        self.assertEqual(parse_audio(dict(ROUTE_BT, volume=None)).display_volume, 63)   # earlier bt_volume

    def test_unchanged_without_bluetooth(self):
        s = parse_audio(WIRED)
        self.assertIsNone(s.wired)
        self.assertEqual(s.wired_route, "se")
        self.assertFalse(s.bt_route)

    def test_changes_and_views(self):
        self.write()
        a = parse_audio(ROUTE_BT)
        b = parse_audio(dict(ROUTE_BT, volume=70, bt_volume=70))
        v = view_from_audio(a, b)
        self.assertEqual((v.kind, v.volume, v.bt, v.codec), ("volume", 70, "WH-1000XM5", "LDAC"))
        # jack volume moving under "wired" is silent
        w = dict(ROUTE_BT["wired"], volume=10)
        self.assertEqual(audio_changes(a, parse_audio(dict(ROUTE_BT, wired=w))), frozenset())
        # bluetooth mute
        v = view_from_audio(a, parse_audio(dict(ROUTE_BT, user_mute=True, muted=True)))
        self.assertEqual(v.kind, "muted")

    def test_route_card_has_codec_and_icon(self):
        self.write()
        v = view_from_audio(parse_audio(WIRED), parse_audio(ROUTE_BT))
        self.assertEqual((v.kind, v.label, v.icon_name), ("bluetooth", "Bluetooth LDAC", "bluetooth"))
        self.path.unlink()
        v = view_from_audio(parse_audio(WIRED), parse_audio(ROUTE_BT))
        self.assertEqual((v.label, v.codec), ("Bluetooth", ""))
        # back to the jack
        v = view_from_audio(parse_audio(ROUTE_BT), parse_audio(WIRED))
        self.assertEqual(v.kind, "headphones")

    def test_jack_plug_while_bluetooth(self):
        a = parse_audio(ROUTE_BT)
        plugged = dict(ROUTE_BT, wired=dict(ROUTE_BT["wired"], route="btl"))
        self.assertIn("jack", audio_changes(a, parse_audio(plugged)))
        self.assertEqual(view_from_audio(a, parse_audio(plugged)).kind, "balanced")
        unplugged = dict(ROUTE_BT, wired=dict(ROUTE_BT["wired"], route="none", active=False))
        # the 3.5 mm cable comes out while Bluetooth plays: the same unplug card as wired
        v = view_from_audio(a, parse_audio(unplugged))
        self.assertEqual((v.kind, v.label), ("unplugged", "unplugged"))
        # nothing was in to begin with: nothing to report
        self.assertIsNone(view_from_audio(parse_audio(unplugged), parse_audio(unplugged)))

    def test_hud_tag_uses_short_codec(self):
        import cairo
        for codec, expect_band in (("LDAC", True), ("aptX HD", True), ("", True)):
            v = view_volume(parse_audio(ROUTE_BT), codec=codec)
            w, h = panel_size(v)
            self.assertEqual(h, VOL_HUD_H + osd.VOL_BT_BAND)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))
            osd.draw_osd(cairo.Context(surf), v, w, h, look=osd.read_look())


class RouteBluetoothBarTests(_CodecEnv):
    def test_route_kind_and_label(self):
        self.assertEqual(route_kind({"route": "bluetooth"}), "bluetooth")
        self.assertEqual(route_label("bluetooth"), "Bluetooth")
        self.assertEqual(route_label("bluetooth", "aptX HD"), "Bluetooth aptX HD")

    def test_bar_from_route_bluetooth(self):
        bar = bar_state_from(audio=dict(ROUTE_BT, bt_codec="LDAC"))
        self.assertEqual((bar.route, bar.volume, bar.muted, bar.volume_bt, bar.bt_codec),
                         ("bluetooth", 63, False, True, "LDAC"))
        self.assertTrue(volume_on_bar(bar))
        names = [s.name for s in status_bar_slots(bar, 720, None, pack_status_bar(bar)[2])]
        self.assertIn("codec", names)
        self.assertIn("volume_icon", names)

    def test_unknown_codec_shows_icon_only(self):
        bar = bar_state_from(audio=ROUTE_BT)
        names = [s.name for s in status_bar_slots(bar, 720, None, pack_status_bar(bar)[2])]
        self.assertNotIn("codec", names)
        self.assertEqual(bar.bt_codec, "")

    def test_muted_bluetooth(self):
        bar = bar_state_from(audio=dict(ROUTE_BT, muted=True, user_mute=True))
        self.assertTrue(bar.muted)

    def test_wired_unchanged(self):
        bar = bar_state_from(audio={"route": "se", "volume": 40, "bt_codec": "LDAC"})
        self.assertEqual((bar.volume_bt, bar.bt_codec), (False, ""))


class RouteBluetoothPlayerTests(unittest.TestCase):
    def test_top_level_is_used(self):
        s = audio_status.parse(ROUTE_BT)
        self.assertEqual((s.volume, s.user_mute, s.route, s.no_output), (63, False, "bluetooth", False))
        self.assertTrue(s.can_play)
        s = audio_status.parse(dict(ROUTE_BT, user_mute=True, muted=True, bt_muted=False))
        self.assertEqual((s.user_mute, s.can_play), (True, False))     # top level wins over bt_muted
        self.assertEqual(audio_status.parse(dict(ROUTE_BT, bt_volume=99)).volume, 63)

    def test_old_files_still_read(self):
        self.assertEqual(audio_status.parse(WIRED).volume, 40)

    def test_live_route(self):
        from capstan_ui.audio_route import LIVE_ROUTES, route_is_off
        self.assertIn("bluetooth", LIVE_ROUTES)
        self.assertFalse(route_is_off("bluetooth"))
