"""Status-bar Wi-Fi / Bluetooth icons, typography, and packing."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capstan_shell.statusbar import (
    BAR_H,
    BAR_PAD,
    BarState,
    bar_font,
    bar_state_from,
    bluetooth_icon_name,
    draw_status_bar,
    pack_status_bar,
    radio_from_json,
    status_bar_slots,
    wifi_icon_name,
)
from capstan_ui.style import SCREEN_W, SPACE_S
from capstan_ui.text import text_width


def _bar(**kw) -> BarState:
    base = {"clock": "13:27", "format": "FLAC 24/192", "route": "se", "volume": 47, "hold": True, "battery": 80}
    base.update(kw)
    return BarState(**base)


class RadioJsonTests(unittest.TestCase):
    def test_off_and_missing_are_hidden(self):
        self.assertEqual(radio_from_json(None), (None, None, None))
        self.assertEqual(radio_from_json({}), (None, None, None))
        self.assertEqual(
            radio_from_json({"wifi": {"state": "off"}, "bluetooth": {"state": "off"}}),
            (None, None, None),
        )

    def test_wifi_on_and_connected_without_signal_is_full(self):
        self.assertEqual(radio_from_json({"wifi": {"state": "on"}}), ("on", None, None))
        self.assertEqual(radio_from_json({"wifi": {"state": "partial"}}), ("on", None, None))
        wifi, signal, _bt = radio_from_json({"wifi": {"state": "connected"}})
        self.assertEqual(wifi, "connected")
        self.assertIsNone(signal)
        self.assertEqual(wifi_icon_name(BarState(wifi="connected", wifi_signal=None)), "wifi_3")

    def test_wifi_signal_0_to_3_and_dbm(self):
        for raw, want in ((0, 0), (1, 1), (2, 2), (3, 3), (4, 3)):
            wifi, signal, _ = radio_from_json({"wifi": {"state": "connected", "signal": raw}})
            self.assertEqual((wifi, signal), ("connected", want), raw)
        wifi, signal, _ = radio_from_json({"wifi": {"state": "connected", "signal_dbm": -48}})
        self.assertEqual((wifi, signal), ("connected", 3))
        wifi, signal, _ = radio_from_json({"wifi": {"state": "connected", "signal_dbm": -52}})
        self.assertEqual((wifi, signal), ("connected", 2))
        wifi, signal, _ = radio_from_json({"wifi": {"state": "connected", "rssi": -68}})
        self.assertEqual((wifi, signal), ("connected", 1))
        self.assertEqual(wifi_icon_name(BarState(wifi="connected", wifi_signal=0)), "wifi_0")
        self.assertEqual(wifi_icon_name(BarState(wifi="on")), "wifi_on")

    def test_bluetooth_connected_only_when_exposed(self):
        self.assertEqual(radio_from_json({"bluetooth": {"state": "on"}})[2], "on")
        self.assertEqual(radio_from_json({"bluetooth": {"state": "ready"}})[2], "on")
        self.assertEqual(radio_from_json({"bluetooth": {"state": "partial"}})[2], "on")
        self.assertEqual(radio_from_json({"bluetooth": {"state": "connected"}})[2], "connected")
        self.assertEqual(radio_from_json({"bluetooth": {"state": "on", "connected": True}})[2], "connected")
        self.assertEqual(radio_from_json({"bluetooth": {"state": "on", "connected_count": 1}})[2], "connected")
        self.assertEqual(
            radio_from_json({"bluetooth": {"state": "on", "devices": [{"name": "buds", "connected": True}]}})[2],
            "connected",
        )
        # A device list without a connected flag is not enough (not in §9).
        self.assertEqual(
            radio_from_json({"bluetooth": {"state": "on", "devices": [{"address": "aa:bb"}]}})[2],
            "on",
        )
        self.assertEqual(bluetooth_icon_name(BarState(bluetooth="on")), "bluetooth_on")
        self.assertEqual(bluetooth_icon_name(BarState(bluetooth="connected")), "bluetooth_connected")

    def test_scan_entries_are_not_treated_as_a_link(self):
        raw = {
            "wifi": {"state": "on", "scan": [{"ssid": "Home", "signal_dbm": -40}]},
            "bluetooth": {"state": "on", "scan": [{"address": "aa", "rssi": -50}]},
        }
        self.assertEqual(radio_from_json(raw), ("on", None, "on"))

    def test_load_radio_reads_file_only(self):
        from capstan_shell import sysctl

        self.assertEqual(sysctl.load_radio("/no/such/radio.json"), {"wifi": {}, "bluetooth": {}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "radio.json"
            path.write_text(json.dumps({
                "wifi": {"state": "connected", "signal": 2},
                "bluetooth": {"state": "on"},
            }), encoding="utf-8")
            with patch.object(sysctl, "sys_request", side_effect=AssertionError("no capstan-sys")):
                data = sysctl.load_radio(path)
        self.assertEqual(data["wifi"]["state"], "connected")
        st = bar_state_from(radio=data)
        self.assertEqual(st.wifi, "connected")
        self.assertEqual(st.wifi_signal, 2)
        self.assertEqual(st.bluetooth, "on")


class RadioLayoutTests(unittest.TestCase):
    def test_order_is_wifi_bluetooth_battery_and_hidden_when_off(self):
        off = _bar()
        _fmt, route, vol = pack_status_bar(off, 720)
        names = [s.name for s in status_bar_slots(off, 720, route, vol)]
        self.assertNotIn("wifi", names)
        self.assertNotIn("bluetooth", names)
        self.assertNotIn("jack", names)

        on = _bar(wifi="connected", wifi_signal=2, bluetooth="connected")
        _fmt, route, vol = pack_status_bar(on, 720)
        slots = sorted(status_bar_slots(on, 720, route, vol), key=lambda s: s.x)
        names = [s.name for s in slots]
        self.assertLess(names.index("wifi"), names.index("bluetooth"))
        self.assertLess(names.index("bluetooth"), names.index("battery"))
        self.assertTrue(names.index("volume_icon") < names.index("hold") < names.index("wifi"))

        # SPACE_S between the two radios, SPACE_M to battery.
        wifi = next(s for s in slots if s.name == "wifi")
        bt = next(s for s in slots if s.name == "bluetooth")
        batt = next(s for s in slots if s.name == "battery")
        self.assertGreaterEqual(bt.x - (wifi.x + wifi.w) + 0.05, SPACE_S)
        from capstan_ui.style import SPACE_M
        self.assertGreaterEqual(batt.x - (bt.x + bt.w) + 0.05, SPACE_M)

    def test_all_status_bar_text_uses_one_size_and_one_baseline(self):
        from capstan_ui.typography import T
        self.assertEqual(bar_font(), int(T.body))
        bar = _bar(wifi="connected", wifi_signal=3, bluetooth="on")
        sizes: list[int] = []
        ys: list[float] = []
        from capstan_shell import statusbar as SB

        real = SB._show

        def probe(cr, x, y, text, size, color, bold=False):
            sizes.append(int(size))
            ys.append(float(y))
            return real(cr, x, y, text, size, color, bold=bold)

        import cairo
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(SCREEN_W), int(BAR_H))
        with patch.object(SB, "_show", side_effect=probe):
            draw_status_bar(cairo.Context(surf), bar)
        self.assertGreaterEqual(len(sizes), 3)  # clock, format, volume, battery %
        self.assertEqual(set(sizes), {bar_font()})
        self.assertEqual(len({round(y, 3) for y in ys}), 1)

        # Icons share one vertical centre line.
        _fmt, route, vol = pack_status_bar(bar, SCREEN_W)
        icons = [s for s in status_bar_slots(bar, SCREEN_W, route, vol) if s.kind == "icon"]
        self.assertTrue(icons)
        # Slot y is not stored; draw uses BAR_H/2 for every icon. The test
        # above already locked text. Check reserved slots do not overlap.
        ordered = sorted(status_bar_slots(bar, SCREEN_W, route, vol), key=lambda s: s.x)
        for i in range(len(ordered) - 1):
            a, b = ordered[i], ordered[i + 1]
            self.assertGreaterEqual(b.x - (a.x + a.w) + 0.05, SPACE_S, f"{a.name}->{b.name}")

    def test_longest_format_does_not_collide_with_radios(self):
        bar = _bar(
            format="FLAC 32/384 extra words that cannot possibly fit on one bar",
            wifi="connected",
            wifi_signal=3,
            bluetooth="connected",
            charging=True,
        )
        fmt, route, vol = pack_status_bar(bar, 720)
        self.assertNotIn("...", fmt or "")
        slots = status_bar_slots(bar, 720, route, vol)
        used = float(BAR_PAD) + text_width(bar.clock, bar_font())
        if fmt:
            from capstan_ui.style import SPACE_M
            used += SPACE_M + text_width(fmt, bar_font())
        left_of_cluster = min(s.x for s in slots)
        self.assertGreaterEqual(left_of_cluster - used, SPACE_S)

        # At 720 the shorter FLAC 24/192 label still fits beside both radios.
        short = _bar(wifi="connected", wifi_signal=3, bluetooth="connected")
        fmt, route, vol = pack_status_bar(short, 720)
        self.assertEqual(fmt, "FLAC 24/192")
        self.assertEqual(vol, "47")


if __name__ == "__main__":
    unittest.main()
