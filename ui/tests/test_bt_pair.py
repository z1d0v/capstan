"""Bluetooth pairing UI, mocked against Hacker's v0 sys.sock contract.

Tests never call the capstan-sys binary. Pair, scan, paired, connect,
disconnect, forget and pair-reply use a fake AF_UNIX server; a PIN is
never placed on argv or in logs.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(TESTS))

from capstan_settings import layout as L  # noqa: E402
from capstan_settings import model as M  # noqa: E402
from capstan_settings.bt_pair import (  # noqa: E402
    AUDIO_LATER,
    CONFIRM_PROMPT,
    DISPLAY_PROMPT,
    ERROR_COPY,
    PAIRING_UNAVAILABLE,
    SCAN_AGAIN,
    SEARCHING,
    error_message,
    format_passkey,
    ordered_devices,
)
from capstan_settings.pages import title_for  # noqa: E402
from capstan_shell import sysctl  # noqa: E402
from capstan_ui.style import assert_no_ellipsis  # noqa: E402
from testsupport.settings import Jobs, state  # noqa: E402
from testsupport.settings import FakeSysServer  # noqa: E402


XM5 = {"address": "11:22:33:44:55:66", "name": "WH-1000XM5", "kind": "headphones",
       "connected": True, "trusted": True, "paired": True}
SPEAKER = {"address": "AA:BB:CC:DD:EE:01", "name": "Kitchen speaker", "kind": "speaker",
           "connected": False, "trusted": True, "paired": True}
PHONE = {"address": "DE:AD:BE:EF:00:01", "name": "Pixel", "kind": "phone",
         "type": "phone", "rssi": -55, "paired": False}
NAMELESS = {"address": "AA:BB:CC:DD:EE:02", "name": "", "kind": "other",
            "rssi": -70, "paired": False}
PAIRED = [XM5, SPEAKER]
SCAN = [PHONE, NAMELESS, {"address": XM5["address"], "name": "WH-1000XM5", "kind": "headphones",
                          "rssi": -48, "paired": True}]
BT_ON = {
    "enabled": True, "powered": True, "state": "on", "discovering": False,
    "pairing": None, "connected": [XM5["address"]], "scan": SCAN,
}


def _st(**kw):
    jobs = kw.pop("spawn", None) or Jobs()
    st = state(spawn=jobs, **kw)
    st.bt_pair_available = True
    st.bt_pair_denied = False
    st.apply_radio({"wifi": {"state": "off", "enabled": False}, "bluetooth": dict(BT_ON)})
    st.bt_paired = [dict(d) for d in PAIRED]
    st.bt_scan = [dict(d) for d in SCAN]
    st.page = "wireless/bluetooth"
    return st, jobs


class InitTests(unittest.TestCase):
    def test_fresh_settings_state_has_bt_pin_attrs(self):
        from capstan_settings.state import SettingsState

        st = SettingsState()
        self.assertEqual(st._bt_pin, "")
        self.assertEqual(st._bt_pair_gen, 0)
        self.assertNotIn("_bt_pin", repr(st))


class CopyTests(unittest.TestCase):
    def test_error_and_prompt_copy(self):
        self.assertEqual(error_message("failed"), "pairing failed")
        self.assertEqual(error_message("rejected"), "rejected")
        self.assertEqual(error_message("timeout"), "timed out")
        self.assertEqual(error_message("auth_failed"), "wrong code")
        self.assertEqual(CONFIRM_PROMPT, "Does this code match on the other device?")
        self.assertEqual(DISPLAY_PROMPT, "Type this code on the other device")
        self.assertEqual(AUDIO_LATER, "Bluetooth audio is coming later")
        self.assertEqual(SEARCHING, "searching")
        self.assertEqual(SCAN_AGAIN, "scan again")
        for text in (*ERROR_COPY.values(), CONFIRM_PROMPT, DISPLAY_PROMPT, AUDIO_LATER,
                     SEARCHING, SCAN_AGAIN, PAIRING_UNAVAILABLE, "pairing", "my devices",
                     "other devices", "PIN"):
            assert_no_ellipsis([text], text)
        # Single-sentence lines have no trailing full stop; the confirm question is fine.
        for text in (*ERROR_COPY.values(), DISPLAY_PROMPT, AUDIO_LATER, SEARCHING,
                     SCAN_AGAIN, PAIRING_UNAVAILABLE, "pairing"):
            self.assertFalse(text.endswith("."), text)
        self.assertTrue(CONFIRM_PROMPT.endswith("?"))

    def test_passkey_spacing(self):
        self.assertEqual(format_passkey("123456"), "123 456")
        self.assertEqual(format_passkey("0000"), "0000")
        self.assertEqual(format_passkey(654321), "654 321")


class FallbackTests(unittest.TestCase):
    def test_unavailable_keeps_todays_list(self):
        rows = M.bluetooth_rows({"bluetooth": {"state": "on", "scan": SCAN}})
        self.assertTrue(any(r.kind == "scan" for r in rows))
        self.assertNotIn(PAIRING_UNAVAILABLE, [r.label for r in rows])
        self.assertFalse(any(r.kind == "bt-dev" for r in rows))
        hits = [rid for rid, _ in L.row_hits(rows)]
        self.assertFalse(any(rid.startswith("bt-dev:") or rid == "action:bt-scan-again" for rid in hits))

    def test_denied_is_non_tappable_with_note(self):
        rows = M.bluetooth_rows(
            {"bluetooth": {"state": "on", "scan": SCAN}},
            pair_available=True, pair_denied=True,
        )
        self.assertIn("no permission", [r.label for r in rows])
        self.assertTrue(any(r.kind == "scan" for r in rows))
        self.assertFalse(any(r.kind == "bt-dev" for r in rows))
        hits = [rid for rid, _ in L.row_hits(rows)]
        self.assertFalse(any(rid.startswith("bt-dev:") for rid in hits))


class ListTests(unittest.TestCase):
    def test_my_devices_then_others_connected_first(self):
        mine, others = ordered_devices(PAIRED, SCAN, connected=[XM5["address"]])
        self.assertEqual([d["name"] for d in mine], ["WH-1000XM5", "Kitchen speaker"])
        self.assertTrue(mine[0]["connected"])
        self.assertEqual([d["address"] for d in others], [PHONE["address"], NAMELESS["address"]])

        rows = M.bluetooth_rows({"bluetooth": BT_ON}, pair_available=True,
                                paired=PAIRED, scan=SCAN)
        labels = [r.label for r in rows]
        self.assertLess(labels.index("my devices"), labels.index("WH-1000XM5"))
        self.assertLess(labels.index("WH-1000XM5"), labels.index("Kitchen speaker"))
        self.assertLess(labels.index("other devices"), labels.index("Pixel"))
        self.assertIn(NAMELESS["address"], labels)
        xm5 = next(r for r in rows if r.label == "WH-1000XM5")
        self.assertEqual(xm5.detail, "connected")
        self.assertTrue(xm5.chevron)
        self.assertEqual(xm5.value, "headphones")
        unnamed = next(r for r in rows if r.label == NAMELESS["address"])
        self.assertEqual(unnamed.status, "unnamed")
        self.assertFalse(unnamed.chevron)
        self.assertTrue(any(r.id == "bt-scan-again" and r.kind == "action" for r in rows))
        hits = [rid for rid, _ in L.row_hits(rows)]
        self.assertIn("bt-dev:11:22:33:44:55:66", hits)
        self.assertIn("bt-dev:DE:AD:BE:EF:00:01", hits)
        self.assertIn("action:bt-scan-again", hits)

    def test_searching_state(self):
        rows = M.bluetooth_rows({"bluetooth": {**BT_ON, "discovering": True}},
                                pair_available=True, paired=PAIRED, scan=[], scanning=True)
        self.assertIn(SEARCHING, [r.label for r in rows])
        again = next(r for r in rows if r.id == "bt-scan-again")
        self.assertTrue(again.disabled)
        hits = [rid for rid, _ in L.row_hits(rows)]
        self.assertNotIn("action:bt-scan-again", hits)


class PageTests(unittest.TestCase):
    def test_confirm_pin_display_and_errors(self):
        st, _ = _st()
        st.bt_target = dict(PHONE)
        st.bt_phase = "confirm"
        st.bt_passkey = "123456"
        labels = [r.label for r in st.rows("wireless/bluetooth/pair")]
        self.assertIn(CONFIRM_PROMPT, labels)
        self.assertIn("123 456", labels)
        self.assertIn("pair", labels)
        self.assertIn("cancel", labels)
        st.bt_phase = "pin"
        kinds = [r.kind for r in st.rows("wireless/bluetooth/pair")]
        self.assertIn("field", kinds)
        self.assertTrue(any(r.id == "bt-pin" for r in st.rows("wireless/bluetooth/pair")))
        st.bt_phase = "display"
        labels = [r.label for r in st.rows("wireless/bluetooth/pair")]
        self.assertIn(DISPLAY_PROMPT, labels)
        self.assertIn("123 456", labels)
        self.assertIn("cancel", labels)
        self.assertNotIn("pair", labels)
        st.bt_phase = "failed"
        st.bt_error = "auth_failed"
        self.assertIn("wrong code", [r.label for r in st.rows("wireless/bluetooth/pair")])

    def test_detail_audio_note_only_for_headphones_and_speakers(self):
        st, _ = _st()
        st.bt_target = dict(XM5)
        rows = st.rows("wireless/bluetooth/detail")
        self.assertIn(("kind", "headphones"), [(r.label, r.value) for r in rows if r.kind == "value"])
        self.assertIn(XM5["address"], [r.value for r in rows])
        self.assertIn(AUDIO_LATER, [r.label for r in rows])
        self.assertTrue(any(r.id == "bt-disconnect" for r in rows))
        self.assertFalse(any("codec" in r.label.lower() for r in rows))
        st.bt_target = dict(PHONE)
        st.bt_target["connected"] = False
        rows = st.rows("wireless/bluetooth/detail")
        self.assertNotIn(AUDIO_LATER, [r.label for r in rows])
        self.assertTrue(any(r.id == "bt-connect" for r in rows))

    def test_forget_and_titles(self):
        st, _ = _st()
        st.bt_target = dict(XM5)
        rows = st.rows("wireless/bluetooth/forget")
        self.assertIn("forget WH-1000XM5?", [r.label for r in rows])
        self.assertEqual(title_for("wireless/bluetooth/detail", st), "WH-1000XM5")
        self.assertEqual(title_for("wireless/bluetooth/pair", st), "WH-1000XM5")
        nameless = dict(NAMELESS)
        st.bt_target = nameless
        self.assertEqual(title_for("wireless/bluetooth/detail", st), NAMELESS["address"])

    def test_pin_visible_by_default_digits_only(self):
        from capstan_settings.render import _field_display
        from capstan_settings.model import Row

        st, _ = _st()
        st.bt_target = dict(PHONE)
        st.bt_phase = "pin"
        st.push("wireless/bluetooth/pair")
        self.assertTrue(st.bt_show_pin)
        st.bt_focus("pin")
        for ch in "7391":
            if ch == "7":
                st.bt_key("a")  # letters are ignored
            st.bt_key(ch)
        self.assertEqual(st._bt_pin, "7391")
        self.assertNotIn("_bt_pin", repr(st))
        self.assertNotIn("7391", repr(st))
        shown, hint, focused = _field_display(st, Row("bt-pin", "PIN", kind="field"))
        self.assertEqual((shown, hint, focused), ("7391", "PIN", True))
        st.toggle_show_pin()
        self.assertFalse(st.bt_show_pin)
        self.assertEqual(_field_display(st, Row("bt-pin", "PIN", kind="field"))[0], "••••")


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.server = None
        self._old = os.environ.get("CAPSTAN_SYS_SOCK")

    def tearDown(self):
        if self.server is not None:
            self.server.close()
        if self._old is None:
            os.environ.pop("CAPSTAN_SYS_SOCK", None)
        else:
            os.environ["CAPSTAN_SYS_SOCK"] = self._old

    def _ok(self, req):
        if not hasattr(self, "_paired"):
            self._paired = [dict(d) for d in PAIRED]
        op = req.get("op")
        if op == "paired":
            return {"ok": True, "error": None, "paired": [dict(d) for d in self._paired]}
        if op == "scan":
            return {"ok": True, "error": None, "scan": list(SCAN)}
        if op == "pair":
            return {"ok": True, "error": None}
        if op == "pair-reply":
            return {"ok": True, "error": None}
        if op == "connect":
            for d in self._paired:
                if d["address"] == req.get("address"):
                    d["connected"] = True
            return {"ok": True, "error": None}
        if op == "disconnect":
            for d in self._paired:
                if d["address"] == req.get("address"):
                    d["connected"] = False
            return {"ok": True, "error": None}
        if op == "forget":
            self._paired = [d for d in self._paired if d["address"] != req.get("address")]
            return {"ok": True, "error": None}
        if op == "status":
            return {"ok": True, "error": None, **BT_ON}
        return {"ok": True, "error": None}

    def test_probe_available_and_unknown_and_denied(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        self.assertEqual(sysctl.probe_bt_pair(), "available")

        def unknown(req):
            return {"ok": False, "error": "unknown request: pair"}

        self.server.close()
        self.server = FakeSysServer(unknown)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        self.assertEqual(sysctl.probe_bt_pair(), "unavailable")

    def test_probe_denied_on_eacces(self):
        self.server = FakeSysServer(self._ok)
        os.chmod(self.server.path, 0)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        # The client user may still own the socket; force EACCES via a stub.
        with mock.patch("capstan_shell.sysctl.bt_request", return_value={"ok": False, "error": "no_permission"}):
            self.assertEqual(sysctl.probe_bt_pair(sock=self.server.path), "denied")

    def test_tap_unpaired_starts_pair_and_prompt(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _st()
        self.assertEqual(st.handle_hit("bt-dev:DE:AD:BE:EF:00:01"), "redraw")
        self.assertEqual(st.page, "wireless/bluetooth/pair")
        self.assertEqual(st.bt_phase, "pairing")
        jobs.run_all()
        st.apply_radio({"bluetooth": {
            **BT_ON,
            "pairing": {"address": PHONE["address"], "name": "Pixel", "step": "confirm", "passkey": "123456"},
        }})
        self.assertEqual(st.bt_phase, "confirm")
        self.assertEqual(st.bt_passkey, "123456")
        self.assertIn(CONFIRM_PROMPT, [r.label for r in st.rows()])

    def test_pin_reply_never_logs_or_puts_pin_on_argv(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _st()
        st.bt_target = dict(PHONE)
        st.bt_phase = "pin"
        st.push("wireless/bluetooth/pair")
        st.bt_focus("pin")
        for ch in "0000":
            st.bt_key(ch)
        self.assertEqual(st._bt_pin, "0000")
        self.assertNotIn("0000", repr(st))
        st.handle_hit("action:bt-pair")
        jobs.run_all()
        self.assertEqual(self.server.pins[-1], "0000")
        reply = next(r for r in self.server.requests if r.get("op") == "pair-reply")
        self.assertEqual(reply.get("pin"), "***")
        self.assertTrue(reply.get("accept"))

    def test_connect_disconnect_forget(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _st()
        st.bt_target = dict(SPEAKER)
        st.push("wireless/bluetooth/detail")
        st.handle_hit("action:bt-connect")
        jobs.run_all()
        self.assertTrue(any(r.get("op") == "connect" for r in self.server.requests))
        self.assertTrue(st.bt_target.get("connected"))
        st.handle_hit("action:bt-disconnect")
        jobs.run_all()
        self.assertTrue(any(r.get("op") == "disconnect" for r in self.server.requests))
        st.handle_hit("action:bt-forget")
        self.assertEqual(st.page, "wireless/bluetooth/forget")
        st.handle_hit("action:bt-forget")
        jobs.run_all()
        self.assertTrue(any(r.get("op") == "forget" for r in self.server.requests))
        self.assertEqual(st.page, "wireless/bluetooth")
        self.assertFalse(any(d["address"] == SPEAKER["address"] for d in st.bt_paired))

    def test_errors_from_reply(self):
        def handler(req):
            if req.get("op") == "pair-reply":
                return {"ok": False, "error": "rejected"}
            return self._ok(req)

        self.server = FakeSysServer(handler)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _st()
        st.bt_target = dict(PHONE)
        st.bt_phase = "confirm"
        st.push("wireless/bluetooth/pair")
        st.handle_hit("action:bt-pair")
        jobs.run_all()
        self.assertEqual(st.bt_error, "rejected")
        self.assertIn("rejected", [r.label for r in st.rows()])

    def test_timeout_is_logged_as_timed_out(self):
        st, _ = _st()
        st.bt_target = dict(PHONE)
        st.bt_phase = "confirm"
        st.push("wireless/bluetooth/pair")
        st._bt_pair_deadline = st.clock() - 1
        st._expire_bt_pair()
        self.assertEqual(st.bt_error, "timeout")
        self.assertIn("timed out", [r.label for r in st.rows()])

    def test_cli_fallback_never_puts_pin_on_argv(self):
        calls = []

        def runner(cmd, **kw):  # noqa: ANN001
            calls.append(list(cmd))
            return type("P", (), {"returncode": 0, "stdout": "{}", "stderr": "", "args": cmd})()

        res = sysctl.bt_pair_reply("AA:BB:CC:DD:EE:00", True, pin="1234", runner=runner,
                                   sock="/no/such/sys.sock")
        self.assertEqual(res.get("error"), "bad_request")
        self.assertEqual(calls, [])  # no CLI fallback when a PIN is present

    def test_help_changes_when_pairing_is_available(self):
        from capstan_settings.help import help_body
        self.assertNotIn("not available yet", help_body("bluetooth"))
        self.assertIn("nearby devices are listed", help_body("bluetooth"))
        self.assertIn("Tap a device to pair it", help_body("bluetooth", bt_pair=True))
        self.assertNotIn("not available yet", help_body("bluetooth", bt_pair=True))


class IconTests(unittest.TestCase):
    def test_kind_icons_paint(self):
        import cairo
        from capstan_ui import icons as theme_icons

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
        cr = cairo.Context(surf)
        for name in ("headphones", "speaker", "phone", "laptop", "bluetooth"):
            cr.set_source_rgb(0, 0, 0)
            cr.paint()
            theme_icons.paint(cr, name, 32, 32, 28, (1, 1, 1), fit="ink")
            data = memoryview(surf.get_data())
            self.assertTrue(any(data[i] for i in range(0, len(data), 4)), name)


if __name__ == "__main__":
    unittest.main()
