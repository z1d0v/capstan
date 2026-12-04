"""Status bar and capstan-sys helpers: 24h clock, format, timeout, power confirm."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capstan-widgets"))

from capstan_shell import sysctl
from capstan_shell.statusbar import (
    SwipeTracker,
    bar_state_from,
    clock_24h,
    exclusive_zone_px,
    format_when_playing,
    parse_mpd_audio,
    route_kind,
    route_label,
    usb_dac_mode,
    usb_dac_shows_volume,
    volume_on_bar,
)


class ClockTests(unittest.TestCase):
    def test_24_hour(self):
        self.assertEqual(clock_24h(datetime(2026, 11, 14, 23, 42)), "23:42")
        self.assertEqual(clock_24h(datetime(2026, 11, 14, 0, 5)), "00:05")
        self.assertNotIn("PM", clock_24h(datetime(2026, 11, 14, 23, 42)))
        self.assertNotIn("AM", clock_24h(datetime(2026, 11, 14, 9, 1)))


class FormatTests(unittest.TestCase):
    def test_flac_24_192(self):
        self.assertEqual(
            format_when_playing(playing=True, file_format="FLAC", bit_depth=24, sample_rate=192000),
            "FLAC 24/192",
        )

    def test_from_mpd_audio(self):
        self.assertEqual(
            format_when_playing(playing=True, file_format="flac", mpd_audio="192000:24:2"),
            "FLAC 24/192",
        )
        self.assertEqual(parse_mpd_audio("dsd64:2")["dsd"], "DSD64")

    def test_dsd(self):
        self.assertEqual(format_when_playing(playing=True, dsd="DSD64"), "DSD64")
        self.assertEqual(format_when_playing(playing=True, dsd="64"), "DSD64")

    def test_hidden_when_not_playing(self):
        self.assertIsNone(format_when_playing(playing=False, file_format="FLAC", bit_depth=24, sample_rate=192000))
        self.assertIsNone(format_when_playing(playing=False, dsd="DSD64"))

    def test_never_shown_in_the_bar_even_when_playing(self):
        """no quality or format label in the bar (only USB DAC keeps one)."""
        st = bar_state_from(
            playing=True,
            file_format="FLAC",
            bit_depth=24,
            sample_rate=192000,
            audio={"route": "none", "volume": 20},
        )
        self.assertIsNone(st.format)
        self.assertEqual(st.route, "none")
        self.assertIsNone(route_label("none"))


    def test_mid_dot_quality_suffix_is_dropped(self):
        self.assertEqual(
            format_when_playing(playing=True, file_format="DSD64 · 2.8 MHz"),
            "DSD64",
        )
        self.assertEqual(
            format_when_playing(playing=True, dsd="DSD64 · 2.8 MHz"),
            "DSD64",
        )
        self.assertIsNone(format_when_playing(playing=True, file_format=" · "))
        self.assertIsNone(format_when_playing(playing=True, file_format="·"))
        self.assertEqual(
            format_when_playing(playing=True, file_format="FLAC · 24/192", bit_depth=24, sample_rate=192000),
            "FLAC 24/192",
        )


class RouteAndSwipeTests(unittest.TestCase):
    def test_route_kind(self):
        self.assertEqual(route_kind({"route": "se"}), "se")
        self.assertEqual(route_kind({"route": "btl"}), "btl")
        self.assertEqual(route_kind({"route": ""}), "none")
        self.assertEqual(route_label("se"), "3.5 mm")
        self.assertEqual(route_label("btl"), "4.4 mm balanced")
        self.assertEqual(route_kind({"route": "3.5 mm"}), "se")
        self.assertEqual(route_kind({"route": "4.4 mm balanced"}), "btl")

    def test_status_bar_has_no_jack_icon(self):
        from capstan_shell.statusbar import BarState, pack_status_bar, status_bar_slots

        for kind in ("se", "btl", "none"):
            bar = BarState(clock="13:27", format="192k/24", route=kind, volume=47, hold=True, battery=100)
            fmt, route, vol = pack_status_bar(bar, 720)
            self.assertEqual(fmt, "192k/24")
            self.assertIsNone(route)
            names = [s.name for s in status_bar_slots(bar, 720, route, vol)]
            if kind == "none":
                self.assertIsNone(vol)
                self.assertNotIn("volume", names)
                self.assertNotIn("volume_icon", names)
            else:
                self.assertEqual(vol, "47")
                self.assertIn("volume_icon", names)
            self.assertNotIn("jack", names)
            self.assertNotIn("jack_unplugged", names)
            self.assertNotIn("route", names)

    def test_status_bar_shortens_format_then_drops_volume(self):
        from capstan_shell.statusbar import BarState, pack_status_bar

        mid = BarState(clock="13:27", format="192k/24", route="btl", volume=47, hold=True, battery=100, charging=True)
        seen_fmt, seen_vol, seen_route = [], [], set()
        for w in range(720, 199, -10):
            fmt, route, vol = pack_status_bar(mid, w)
            seen_route.add(route)
            if fmt not in seen_fmt:
                seen_fmt.append(fmt)
            if vol not in seen_vol:
                seen_vol.append(vol)
        # Route text is gone from the bar, so packing never emits a label.
        self.assertEqual(seen_route, {None})
        # Tight widths may shorten or drop the format, then drop the volume number.
        self.assertTrue(any(s is None or (s and "..." not in s) for s in seen_fmt))
        for s in seen_fmt:
            self.assertNotIn("...", s or "")
        self.assertIn(None, seen_vol)

    def test_exclusive_zone_on_am2_scale(self):
        # 60 design px, Hyprland scale 1.6 -> 450/720 = 0.625 logical factor
        self.assertEqual(exclusive_zone_px(0.625), 38)
        self.assertEqual(exclusive_zone_px(1.0), 60)

    def test_swipe_down_and_up(self):
        s = SwipeTracker(threshold=36)
        s.start(10, 10)
        s.move(12, 50)
        self.assertEqual(s.end(), "down")
        s.start(10, 80)
        s.move(10, 20)
        self.assertEqual(s.end(), "up")
        s.start(10, 10)
        s.move(10, 12)
        self.assertIsNone(s.end())



class VolumeVisibilityTests(unittest.TestCase):
    def test_volume_hidden_when_unplugged_and_reflows(self):
        from capstan_shell.statusbar import (
            BarState,
            pack_status_bar,
            right_cluster_width,
            status_bar_slots,
        )
        from capstan_ui.style import SPACE_M

        plugged = BarState(
            clock="13:27", format="FLAC 24/192", route="se", volume=47,
            muted=False, hold=True, battery=80,
        )
        unplugged = BarState(
            clock="13:27", format="FLAC 24/192", route="none", volume=0,
            muted=True, hold=True, battery=80,
        )
        self.assertTrue(volume_on_bar(plugged))
        self.assertFalse(volume_on_bar(unplugged))

        # audio.json route "off" / empty, as the OSD sees when unplugged.
        for audio in (
            {"route": "none", "volume": 0, "muted": True},
            {"route": "off", "volume": 0, "muted": True, "active": False},
            {"route": "", "active": False, "volume": 0},
        ):
            st = bar_state_from(audio=audio)
            self.assertEqual(st.route, "none")
            self.assertFalse(volume_on_bar(st))

        fmt, route, vol = pack_status_bar(unplugged, 720)
        self.assertEqual(fmt, "FLAC 24/192")
        self.assertIsNone(vol)
        u_slots = sorted(status_bar_slots(unplugged, 720, route, vol), key=lambda s: s.x)
        names = [s.name for s in u_slots]
        self.assertNotIn("volume", names)
        self.assertNotIn("volume_icon", names)
        self.assertIn("hold", names)
        self.assertIn("battery", names)

        # No leftover gap: hold sits SPACE_M from battery, same as when
        # plugged in. The right cluster shrinks by the volume group.
        hold = next(s for s in u_slots if s.name == "hold")
        batt = next(s for s in u_slots if s.name == "battery")
        self.assertGreaterEqual(batt.x - (hold.x + hold.w) + 0.05, SPACE_M)
        for i in range(len(u_slots) - 1):
            a, b = u_slots[i], u_slots[i + 1]
            self.assertGreaterEqual(b.x - (a.x + a.w) + 0.05, 0, f"gap {a.name}->{b.name}")

        _fmt, p_route, p_vol = pack_status_bar(plugged, 720)
        self.assertEqual(p_vol, "47")
        p_names = [s.name for s in status_bar_slots(plugged, 720, p_route, p_vol)]
        self.assertIn("volume_icon", p_names)
        self.assertIn("volume", p_names)
        self.assertLess(
            right_cluster_width(unplugged, route, vol, 720),
            right_cluster_width(plugged, p_route, p_vol, 720),
        )

    def test_volume_still_shown_when_plugged_in_and_muted(self):
        from capstan_shell.statusbar import BarState, pack_status_bar, status_bar_slots

        for kind in ("se", "btl"):
            bar = BarState(clock="13:27", route=kind, volume=47, muted=True, battery=80)
            self.assertTrue(volume_on_bar(bar))
            _fmt, route, vol = pack_status_bar(bar, 720)
            self.assertEqual(vol, "—")
            names = [s.name for s in status_bar_slots(bar, 720, route, vol)]
            self.assertIn("volume_icon", names)
            self.assertIn("volume", names)

    def test_usb_dac_mode_parses_v0_contract(self):

        self.assertIsNone(usb_dac_mode(None))
        self.assertIsNone(usb_dac_mode({}))
        self.assertIsNone(usb_dac_mode({"usb_dac": {"mode": "off"}}))
        self.assertEqual(usb_dac_mode({"usb_dac": {"mode": "host", "device": "D90"}}), "host")
        self.assertEqual(usb_dac_mode({"route": "usb_gadget", "usb_dac": {"mode": "gadget"}}), "gadget")
        st = bar_state_from(audio={"route": "usb", "usb_dac": {"mode": "host", "hw_volume": True, "device": "D90"}, "volume": 20})
        self.assertEqual(st.usb_dac.mode, "host")
        self.assertTrue(st.usb_dac.hw_volume)
        self.assertTrue(usb_dac_shows_volume(st))
        self.assertTrue(volume_on_bar(st))

    def test_host_fixed_hides_volume_number_but_keeps_usb_tag(self):
        from capstan_shell.statusbar import pack_status_bar, status_bar_slots, usb_tag_on_bar

        st = bar_state_from(audio={
            "route": "usb",
            "volume": 20,
            "usb_dac": {"mode": "host", "hw_volume": False, "device": "D90"},
        })
        self.assertEqual(usb_tag_on_bar(st), "USB")
        self.assertFalse(usb_dac_shows_volume(st))
        self.assertFalse(volume_on_bar(st))
        _fmt, route, vol = pack_status_bar(st, 720)
        self.assertIsNone(vol)
        names = [s.name for s in status_bar_slots(st, 720, route, vol)]
        self.assertIn("usb", names)
        self.assertNotIn("volume", names)
        self.assertNotIn("volume_icon", names)


class SystemParseTests(unittest.TestCase):
    def test_missing_timeout_defaults_to_1m(self):
        st = sysctl.parse_system({"battery_pct": 87, "brightness": 160, "brightness_max": 255})
        self.assertEqual(st["screen_timeout_s"], 60)
        self.assertFalse(st["timeout_present"])
        self.assertEqual(sysctl.timeout_label(st["screen_timeout_s"]), "1m")

    def test_stored_60_is_kept(self):
        st = sysctl.parse_system({"screen_timeout_s": 60})
        self.assertEqual(st["screen_timeout_s"], 60)
        self.assertTrue(st["timeout_present"])
        self.assertEqual(sysctl.timeout_label(60), "1m")

    def test_brightness_floor_and_pct(self):
        self.assertEqual(sysctl.clamp_brightness(0), 13)
        self.assertEqual(sysctl.clamp_brightness(300), 255)
        self.assertEqual(sysctl.brightness_pct(128, 255), 50)
        n = sysctl.brightness_from_pct(50, 255)
        self.assertTrue(13 <= n <= 255)

    def test_power_refused_without_confirm(self):
        calls = []

        def runner(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout='{"ok": true}', stderr="")

        out = sysctl.power("poweroff", confirm=False, runner=runner)
        self.assertFalse(out["ok"])
        self.assertIn("confirm", out["error"])
        self.assertEqual(calls, [])
        out = sysctl.power("poweroff", confirm=True, runner=runner)
        self.assertTrue(out["ok"])
        self.assertEqual(calls[0][:4], ["capstan-sys", "power", "poweroff", "--confirm"])

    def test_gain_cli_only(self):
        calls = []

        def runner(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        out = sysctl.set_gain("high", runner=runner)
        self.assertTrue(out["ok"])
        self.assertEqual(calls, [["capstan-audio-route", "gain", "high"]])
        self.assertFalse(sysctl.set_gain("max", runner=runner)["ok"])


class FakeBarWindow:
    """Stand-in for BarWindow so this test does not need GTK."""

    def __init__(self, scale, logical_w, on_swipe_down, on_redraw=None) -> None:
        self.scale = scale
        self.logical_w = logical_w
        self.on_swipe_down = on_swipe_down
        self.on_redraw = on_redraw
        self.state = None
        self.shown = False

    def set_state(self, state) -> None:
        self.state = state

    def show(self) -> None:
        self.shown = True


class BarStartupTests(unittest.TestCase):
    def test_placeholder_is_clock_only(self):
        from capstan_shell.chrome import placeholder_bar_state

        st = placeholder_bar_state(datetime(2026, 11, 15, 9, 4))
        self.assertEqual(st.clock, "09:04")
        self.assertIsNone(st.format)
        self.assertEqual(st.route, "none")
        self.assertEqual(st.volume, 0)
        self.assertFalse(st.muted)
        self.assertFalse(st.hold)
        self.assertIsNone(st.battery)
        self.assertFalse(st.charging)
        self.assertIsNone(st.wifi)
        self.assertIsNone(st.bluetooth)

    def test_bar_creation_does_not_wait_on_dbus_or_file_reads(self):
        from capstan_shell.chrome import ChromeApp, create_and_show_bar

        hits: list[str] = []

        def forbid(name):
            def _(*_a, **_k):
                hits.append(name)
                raise AssertionError(f"{name} must not run while the bar is being created")

            return _

        patches = [
            patch("capstan_shell.chrome.load_audio", forbid("load_audio")),
            patch("capstan_shell.chrome.read_hold", forbid("read_hold")),
            patch("capstan_shell.chrome.load_event", forbid("load_event")),
            patch("capstan_shell.chrome.read_look", forbid("read_look")),
            patch("capstan_shell.chrome.apply_theme_reload", forbid("apply_theme_reload")),
            patch("capstan_shell.chrome.audio_path", forbid("audio_path")),
            patch("capstan_shell.chrome.event_path", forbid("event_path")),
            patch("capstan_shell.sysctl.load_system", forbid("load_system")),
            patch("capstan_shell.sysctl.load_radio", forbid("load_radio")),
            patch("capstan_widgets.sound.load", forbid("sound.load")),
            patch("capstan_ui.theme.register_fonts", forbid("register_fonts")),
            patch("capstan_ui.theme.watch", forbid("theme.watch")),
            patch("capstan_widgets.app.MprisWatcher", forbid("MprisWatcher")),
        ]
        for p in patches:
            p.start()
        try:
            app = ChromeApp()
            bar = create_and_show_bar(
                1.0, 450, app.open_shade, window_cls=FakeBarWindow
            )
        finally:
            for p in patches:
                p.stop()

        self.assertEqual(hits, [])
        self.assertTrue(bar.shown)
        self.assertIsNone(bar.state.format)
        self.assertIsNone(bar.state.battery)
        self.assertFalse(bar.state.hold)
        self.assertRegex(bar.state.clock, r"^\d{2}:\d{2}$")
        self.assertIsNone(app.look)
        self.assertEqual(app.system, {})
        self.assertEqual(app.sound, {})
        self.assertIsNone(app.bar)
        self.assertIsNone(app.osd)
        self.assertIsNone(app._mpris)


if __name__ == "__main__":
    unittest.main()
