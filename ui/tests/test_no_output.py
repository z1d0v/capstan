"""No-output route: off/none display fallback, play gate, and shared helper."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from capstan_player import audio_status
from capstan_player.service import PlayerRuntime
from capstan_ui.audio_route import (
    effective_playing,
    route_field_is_off,
    route_is_off,
)
from capstan_shell.statusbar import bar_state_from, volume_on_bar
from capstan_widgets.draw import play_button_glyph
from capstan_widgets.data import NowPlaying

from testsupport.libctl import FakeClient


class RouteHelperTests(unittest.TestCase):
    def test_route_is_off_accepts_off_and_none(self):
        for raw in ("off", "OFF", " none ", "None"):
            self.assertTrue(route_is_off(raw), raw)
        for raw in ("se", "btl", "usb", "usb_gadget", "", None, "host"):
            self.assertFalse(route_is_off(raw), raw)

    def test_missing_route_field_is_not_off(self):
        self.assertFalse(route_field_is_off(None))
        self.assertFalse(route_field_is_off({}))
        self.assertFalse(route_field_is_off({"active": False}))
        self.assertFalse(route_field_is_off({"route": ""}))
        self.assertFalse(route_field_is_off({"route": None}))
        self.assertTrue(route_field_is_off({"route": "off"}))
        self.assertTrue(route_field_is_off({"route": "none"}))
        self.assertFalse(route_field_is_off({"route": "usb"}))
        self.assertFalse(route_field_is_off({"route": "usb_gadget"}))
        self.assertFalse(route_field_is_off({"route": "se"}))

    def test_effective_playing(self):
        self.assertTrue(effective_playing(status="Playing"))
        self.assertTrue(
            effective_playing(status="Playing", route="off", route_present=True)
        )
        self.assertTrue(
            effective_playing(playing=True, route="none", route_present=True)
        )
        self.assertTrue(
            effective_playing(status="Playing", route="usb", route_present=True)
        )
        self.assertTrue(effective_playing(status="Playing", route_present=False))
        self.assertFalse(effective_playing(status="Paused", route="off", route_present=True))


class AudioStatusNoOutputTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "audio.json"
        self._old = os.environ.get("CAPSTAN_AUDIO_STATUS")
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(self.path)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("CAPSTAN_AUDIO_STATUS", None)
        else:
            os.environ["CAPSTAN_AUDIO_STATUS"] = self._old
        self.td.cleanup()

    def write(self, **kw):
        self.path.write_text(json.dumps(kw))

    def test_missing_route_still_allows_play(self):
        self.assertTrue(audio_status.read().can_play)  # missing file
        self.write(active=False, user_mute=False)
        st = audio_status.read()
        self.assertIsNone(st.route)
        self.assertFalse(st.no_output)
        self.assertTrue(st.can_play)
        self.assertEqual(st.play_block_message, "")
        self.assertEqual(st.message, "")

    def test_off_and_none_allow_play_without_warning(self):
        for route in ("off", "none", "OFF"):
            self.write(active=False, user_mute=False, route=route)
            st = audio_status.read()
            self.assertFalse(st.no_output, route)
            self.assertTrue(st.idle, route)
            self.assertTrue(st.can_play, route)
            self.assertEqual(st.play_block_message, "")
            self.assertEqual(st.message, "")
            self.assertEqual(st.status_line, "No output")
            self.assertTrue(st.shows_playing("Playing", True))

    def test_idle_sink_field_is_ignored(self):
        self.write(active=False, route="off", idle_sink=True, muted=True)
        self.assertTrue(audio_status.read().can_play)

    def test_live_routes_allow_play(self):
        for route in ("se", "btl", "usb", "usb_gadget"):
            self.write(active=True, user_mute=False, route=route)
            st = audio_status.read()
            self.assertFalse(st.no_output, route)
            self.assertTrue(st.can_play, route)
            self.assertTrue(st.shows_playing("Playing"))

    def test_mute_still_wins_and_keeps_message(self):
        self.write(active=True, user_mute=True, route="off")
        st = audio_status.read()
        self.assertFalse(st.can_play)
        self.assertEqual(st.message, "muted")
        self.assertEqual(st.play_block_message, "muted")


class TransportNoOutputTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.path = Path(self.td.name) / "audio.json"
        self._old = os.environ.get("CAPSTAN_AUDIO_STATUS")
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(self.path)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("CAPSTAN_AUDIO_STATUS", None)
        else:
            os.environ["CAPSTAN_AUDIO_STATUS"] = self._old
        self.td.cleanup()

    def write(self, **kw):
        self.path.write_text(json.dumps(kw))

    def test_play_and_toggle_reach_mpd_when_route_is_off(self):
        rt = PlayerRuntime(scan_on_start=False)
        c = FakeClient()
        c.command_map = lambda *a: {"state": "pause"}  # type: ignore[attr-defined]
        rt._connect_cmd = lambda: c  # type: ignore[method-assign]
        self.write(active=False, route="off")
        rt.transport("play")
        self.assertIn("pause", [p[0] for p in c.sent])
        c.sent.clear()
        self.write(active=False, route="none")
        rt.transport("toggle")
        self.assertTrue([p[0] for p in c.sent])

    def test_missing_route_still_starts_play(self):
        rt = PlayerRuntime(scan_on_start=False)
        c = FakeClient()
        c.command_map = lambda *a: {"state": "stop"}  # type: ignore[attr-defined]
        rt._connect_cmd = lambda: c  # type: ignore[attr-defined]
        self.write(active=False, user_mute=False)
        rt.transport("play")
        self.assertIn("play", [p[0] for p in c.sent])


class DisplayAndBarTests(unittest.TestCase):
    def test_play_button_glyph_shows_pause_when_playing_with_no_output(self):
        np = NowPlaying(playing=True, status="Playing", title="So Warm")
        self.assertEqual(play_button_glyph(np), "pause")
        off = audio_status.parse({"route": "off"})
        self.assertEqual(play_button_glyph(np, off), "pause")
        usb = audio_status.parse({"route": "usb"})
        self.assertEqual(play_button_glyph(np, usb), "pause")
        missing = audio_status.parse({"active": False})
        self.assertEqual(play_button_glyph(np, missing), "pause")

    def test_volume_hidden_for_raw_off_and_none(self):
        for audio in ({"route": "off", "volume": 0, "muted": True}, {"route": "none", "volume": 0}):
            bar = bar_state_from(audio=audio, playing=False)
            self.assertEqual(bar.route, "none")
            self.assertFalse(volume_on_bar(bar), audio)


class UsbHelpLeadTests(unittest.TestCase):
    def test_leads_split(self):
        from capstan_settings import model as M

        lead, rest = M.usb_help_lead(M.USB_DATA_DETAIL)
        self.assertEqual(lead, "USB data:")
        self.assertEqual(rest, " a computer link for SSH and logs")
        lead, rest = M.usb_help_lead(M.USB_DAC_DETAIL)
        self.assertEqual(lead, "USB DAC:")
        self.assertEqual(rest, " the player plays the computer's audio")
        self.assertFalse(M.USB_DATA_DETAIL.endswith("."))
        self.assertFalse(M.USB_DAC_DETAIL.endswith("."))
        self.assertNotIn("When off", M.USB_DATA_DETAIL)
        self.assertEqual(M.usb_help_lead("plain")[0], "")
        self.assertEqual(M.usb_footer_text({}), "")
        self.assertNotIn("Turns off when you unplug the cable.", M.USB_DATA_DETAIL)
        self.assertFalse(hasattr(M, "USB_UNPLUG_DETAIL"))


class UsbWarningMarkTests(unittest.TestCase):
    def test_mark_warned_roundtrip(self):
        from capstan_shell.usb_warning import already_warned, mark_warned, should_warn
        from capstan_ui.usb_dac import UsbDac

        td = tempfile.TemporaryDirectory()
        path = Path(td.name) / "usb.json"
        dac = UsbDac(mode="host", hw_volume=False, device="Test DAC")
        self.assertTrue(should_warn(dac, path))
        mark_warned(dac.device, path)
        self.assertTrue(already_warned(dac.device, path))
        self.assertFalse(should_warn(dac, path))
        td.cleanup()


if __name__ == "__main__":
    unittest.main()
