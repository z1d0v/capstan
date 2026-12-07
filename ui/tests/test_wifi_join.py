"""Wi-Fi joining UI, mocked against Hacker's v0 sys.sock contract.

Tests never call the capstan-sys binary. Connect uses a fake AF_UNIX
server; a passphrase is never placed on argv or in logs.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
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
from capstan_settings.wifi_join import error_message, ordered_networks  # noqa: E402
from capstan_shell import sysctl  # noqa: E402
from testsupport.settings import Jobs, state  # noqa: E402
from testsupport.settings import FakeSysServer  # noqa: E402


SCAN = [
    {"ssid": "Home 5G", "bssid": "aa:aa:aa:aa:aa:01", "freq_mhz": 5180,
     "signal_dbm": -48, "security": "sae", "known": True, "connected": True},
    {"ssid": "Home", "bssid": "aa:aa:aa:aa:aa:02", "freq_mhz": 2462,
     "signal_dbm": -55, "security": "psk", "known": True, "connected": False},
    {"ssid": "Cafe", "bssid": "aa:aa:aa:aa:aa:03", "freq_mhz": 2412,
     "signal_dbm": -71, "security": "open", "known": False, "connected": False},
    {"ssid": "Campus", "bssid": "aa:aa:aa:aa:aa:04", "freq_mhz": 5320,
     "signal_dbm": -80, "security": "8021x", "known": False, "connected": False},
]
KNOWN = [
    {"ssid": "Home 5G", "security": "sae", "hidden": False, "autoconnect": True},
    {"ssid": "Home", "security": "psk", "hidden": False, "autoconnect": True},
    {"ssid": "Office", "security": "psk", "hidden": False, "autoconnect": False},
]
WIFI = {
    "enabled": True, "state": "connected", "ssid": "Home 5G",
    "bssid": "aa:aa:aa:aa:aa:01", "signal_dbm": -48, "freq_mhz": 5180,
    "security": "sae", "ip": "192.168.1.42", "error": None, "scan": SCAN,
}


def _join_state(**kw):
    jobs = kw.pop("spawn", None) or Jobs()
    st = state(spawn=jobs, **kw)
    st.wifi_join_available = True
    st.wifi_join_denied = False
    st.apply_radio({"wifi": dict(WIFI), "bluetooth": {"state": "off", "enabled": False}})
    st.wifi_known = [dict(n) for n in KNOWN]
    return st, jobs


class FallbackTests(unittest.TestCase):
    def test_unavailable_keeps_todays_list(self):
        rows = M.wifi_rows({"wifi": {"state": "on", "enabled": True, "scan": [
            {"bssid": "aa", "ssid": "Cafe", "signal_dbm": -71, "secure": False},
        ]}})
        self.assertTrue(any(r.kind == "scan" for r in rows))
        self.assertNotIn("joining a network is not available yet", [r.label for r in rows])
        self.assertFalse(any(r.kind == "wifi-net" for r in rows))
        self.assertFalse(any(r.id == "wifi-other" for r in rows))

    def test_denied_is_non_tappable_with_note(self):
        rows = M.wifi_rows(
            {"wifi": {"state": "on", "enabled": True, "scan": SCAN}},
            join_available=True, join_denied=True,
        )
        self.assertIn("no permission", [r.label for r in rows])
        self.assertTrue(any(r.kind == "scan" for r in rows))
        self.assertFalse(any(r.kind == "wifi-net" for r in rows))
        hits = [rid for rid, _ in L.row_hits(rows)]
        self.assertFalse(any(r.startswith("wifi-") and r != "toggle:wifi" for r in hits if not r.startswith("help:")))


class ListTests(unittest.TestCase):
    def test_order_and_unsupported(self):
        connected, known, others = ordered_networks(WIFI, KNOWN)
        self.assertEqual(connected["ssid"], "Home 5G")
        self.assertEqual([n["ssid"] for n in known], ["Home", "Office"])
        self.assertEqual([n["ssid"] for n in others], ["Cafe", "Campus"])

        rows = M.wifi_rows({"wifi": WIFI}, join_available=True, known=KNOWN)
        labels = [r.label for r in rows if r.kind == "wifi-net"]
        self.assertEqual(labels, ["Home 5G", "Home", "Office", "Cafe", "Campus"])
        top = next(r for r in rows if r.id == "wifi-connected")
        self.assertEqual(top.detail, "connected")
        self.assertTrue(top.chevron)
        campus = next(r for r in rows if r.label == "Campus")
        self.assertTrue(campus.disabled)
        self.assertEqual(campus.detail, "not supported")
        self.assertFalse(campus.chevron)
        self.assertTrue(any(r.id == "wifi-other" and r.kind == "nav" for r in rows))
        hits = [rid for rid, _ in L.row_hits(rows)]
        self.assertIn("wifi-connected", hits)
        self.assertIn("wifi-net:Cafe", hits)
        self.assertNotIn("wifi-net:Campus", hits)

    def test_error_copy(self):
        self.assertEqual(error_message("wrong_passphrase"), "wrong password")
        self.assertEqual(error_message("not_found"), "network not found")
        self.assertEqual(error_message("timeout"), "timed out")
        self.assertEqual(error_message("dhcp_failed"), "could not get an address")
        self.assertEqual(error_message("unsupported"), "not supported")
        self.assertEqual(error_message("busy"), "busy, try again")
        self.assertEqual(error_message("bad_request"), "something went wrong")
        self.assertEqual(error_message("no_permission"), "no permission")


class SocketClientTests(unittest.TestCase):
    def setUp(self):
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.close()

    def _start(self, handler):
        self.server = FakeSysServer(handler)
        return self.server

    def test_connect_sends_psk_on_socket_never_argv(self):
        seen = {}

        def handler(req):
            seen["psk"] = req.get("psk")
            seen["ssid"] = req.get("ssid")
            return {"ok": True, "error": None, "state": "connected", "ssid": req.get("ssid")}

        srv = self._start(handler)
        with mock.patch.dict(os.environ, {"CAPSTAN_SYS_SOCK": srv.path}):
            res = sysctl.wifi_connect("Home", psk="secret-pass", hidden=False)
        self.assertTrue(res.get("ok"))
        self.assertEqual(seen["psk"], "secret-pass")
        self.assertEqual(seen["ssid"], "Home")
        self.assertEqual(srv.requests[0].get("psk"), "***")
        self.assertEqual(srv.psks, ["secret-pass"])

    def test_cli_fallback_never_gets_psk(self):
        called = []

        def runner(cmd, **kw):
            called.append(list(cmd))
            class P:
                returncode = 0
                stdout = '{"ok":true}'
                stderr = ""
                args = cmd
            return P()

        # No socket: connect with psk must not build argv.
        with mock.patch.dict(os.environ, {"CAPSTAN_SYS_SOCK": "/no/such/sys.sock"}, clear=False):
            res = sysctl.wifi_connect("Home", psk="secret-pass", runner=runner)
        self.assertFalse(res.get("ok", True))
        self.assertEqual(called, [])
        self.assertNotIn("secret-pass", json.dumps(res))

    def test_error_codes_from_socket(self):
        def handler(req):
            return {"ok": False, "error": "wrong_passphrase", "state": "failed"}

        srv = self._start(handler)
        with mock.patch.dict(os.environ, {"CAPSTAN_SYS_SOCK": srv.path}):
            res = sysctl.wifi_connect("Home", psk="bad")
        self.assertEqual(res.get("error"), "wrong_passphrase")
        self.assertFalse(res.get("ok", True))

    def test_permission_error(self):
        with mock.patch("socket.socket.connect", side_effect=PermissionError(13, "denied")):
            # Path must appear to exist.
            with tempfile.NamedTemporaryFile() as fh:
                res = sysctl.wifi_request({"cmd": "wifi", "op": "known"}, sock=fh.name, timeout=0.2)
        self.assertEqual(res.get("error"), "no_permission")

    def test_request_over_8k_is_rejected(self):
        huge = "x" * 9000
        res = sysctl.wifi_connect("Home", psk=huge)
        self.assertEqual(res.get("error"), "bad_request")


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.close()
        os.environ.pop("CAPSTAN_SYS_SOCK", None)

    def _ok(self, req):
        op = req.get("op")
        if op == "connect":
            return {"ok": True, "error": None, "state": "connected", "ssid": req.get("ssid"), "ip": "10.0.0.4"}
        if op == "known":
            return {"ok": True, "error": None, "known": list(KNOWN)}
        if op == "forget":
            return {"ok": True, "error": None, "state": "disconnected"}
        if op == "autoconnect":
            return {"ok": True, "error": None, "ssid": req.get("ssid")}
        return {"ok": True, "error": None}

    def test_open_network_joins_without_passphrase(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _join_state()
        st.page = "wireless/wifi"
        cafe = next(r for r in st.rows() if r.label == "Cafe")
        self.assertEqual(st.handle_hit(cafe.id), "redraw")
        self.assertEqual(st.wifi_join_phase, "connecting")
        jobs.run_all()
        self.assertEqual(st.wifi_join_phase, "")
        self.assertEqual((self.server.requests[0].get("op"), self.server.requests[0].get("ssid")),
                         ("connect", "Cafe"))
        self.assertNotIn("psk", self.server.requests[0])
        self.assertEqual(self.server.psks, [])

    def test_secured_network_opens_passphrase_and_clears_secret(self):
        def handler(req):
            if req.get("op") == "connect":
                self.assertEqual(req.get("psk"), "hunter2")
                return {"ok": True, "error": None, "state": "connected", "ssid": "Cafe-Secure"}
            return self._ok(req)

        # Use a psk network that is not known.
        wifi = dict(WIFI)
        wifi["state"] = "disconnected"
        wifi["ssid"] = ""
        wifi["scan"] = [
            {"ssid": "Cafe-Secure", "bssid": "bb", "freq_mhz": 2412,
             "signal_dbm": -60, "security": "psk", "known": False, "connected": False},
        ]
        self.server = FakeSysServer(handler)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _join_state()
        st.apply_radio({"wifi": wifi, "bluetooth": {"state": "off"}})
        st.wifi_known = []
        st.page = "wireless/wifi"
        self.assertEqual(st.handle_hit("wifi-net:Cafe-Secure"), "redraw")
        self.assertEqual(st.page, "wireless/wifi/join")
        self.assertEqual(st.wifi_field, "psk")
        st.wifi_key("h")
        st.wifi_key("u")
        st.wifi_key("n")
        st.wifi_key("t")
        st.wifi_key("e")
        st.wifi_key("r")
        st.wifi_key("2")
        self.assertEqual(st._wifi_psk, "hunter2")
        self.assertNotIn("hunter2", repr(st))
        st.handle_hit("action:wifi-join")
        jobs.run_all()
        self.assertEqual(st._wifi_psk, "")
        self.assertEqual(st.page, "wireless/wifi")
        self.assertEqual(st.wifi_join_phase, "")

    def test_wrong_password_message_and_clear(self):
        def handler(req):
            if req.get("op") == "connect":
                return {"ok": False, "error": "wrong_passphrase", "state": "failed"}
            return self._ok(req)

        self.server = FakeSysServer(handler)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _join_state()
        st.wifi_target = {"ssid": "Home", "security": "psk"}
        st.push("wireless/wifi/join")
        st._wifi_psk = "nope"
        st.handle_hit("action:wifi-join")
        jobs.run_all()
        self.assertEqual(st.wifi_join_error, "wrong_passphrase")
        self.assertIn("wrong password", [r.label for r in st.rows()])
        self.assertEqual(st._wifi_psk, "")

    def test_each_failure_message(self):
        st, _ = _join_state()
        st.wifi_join_available = True
        st.push("wireless/wifi/join")
        st.wifi_target = {"ssid": "Home", "security": "psk"}
        for code, copy in (
            ("not_found", "network not found"),
            ("timeout", "timed out"),
            ("dhcp_failed", "could not get an address"),
            ("unsupported", "not supported"),
            ("busy", "busy, try again"),
            ("bad_request", "something went wrong"),
        ):
            st.wifi_join_phase = "failed"
            st.wifi_join_error = code
            self.assertIn(copy, [r.label for r in st.rows()], code)

    def test_detail_autojoin_and_forget(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _join_state()
        st.page = "wireless/wifi"
        self.assertEqual(st.handle_hit("wifi-connected"), "redraw")
        self.assertEqual(st.page, "wireless/wifi/detail")
        labels = [r.label for r in st.rows()]
        self.assertIn("signal", labels)
        self.assertIn("band", labels)
        self.assertIn("ip", labels)
        self.assertIn("security", labels)
        auto = next(r for r in st.rows() if r.id == "wifi-autojoin")
        self.assertTrue(auto.on)
        self.assertEqual(st.handle_hit("toggle:wifi-autojoin"), "redraw")
        jobs.run_all()
        self.assertEqual(self.server.requests[-1].get("op"), "autoconnect")
        self.assertEqual(self.server.requests[-1].get("on"), False)
        self.assertEqual(st.handle_hit("action:wifi-forget"), "redraw")
        self.assertEqual(st.page, "wireless/wifi/forget")
        self.assertEqual(st.handle_hit("action:wifi-forget"), "redraw")
        jobs.run_all()
        self.assertEqual(st.page, "wireless/wifi")
        self.assertFalse(any(n["ssid"] == "Home 5G" for n in st.wifi_known))

    def test_other_network_is_hidden(self):
        self.server = FakeSysServer(self._ok)
        os.environ["CAPSTAN_SYS_SOCK"] = self.server.path
        st, jobs = _join_state()
        st.page = "wireless/wifi"
        self.assertEqual(st.handle_hit("open:wireless/wifi/other"), "redraw")
        self.assertEqual(st.page, "wireless/wifi/other")
        for ch in "HiddenNet":
            st.wifi_key(ch)
        st.wifi_other_security = "psk"
        st.wifi_focus("psk")
        for ch in "secret":
            st.wifi_key(ch)
        st.handle_hit("action:wifi-join")
        jobs.run_all()
        connect = next(r for r in self.server.requests if r.get("op") == "connect")
        self.assertEqual(connect.get("ssid"), "HiddenNet")
        self.assertTrue(connect.get("hidden"))
        self.assertEqual(self.server.psks[-1], "secret")

    def test_eacces_keeps_list_non_tappable(self):
        st, jobs = _join_state()
        st.wifi_join_available = None
        st.wifi_join_denied = False
        with mock.patch("capstan_shell.sysctl.probe_wifi_connect", return_value="denied"):
            st.probe_wifi_join()
            jobs.run_all()
        self.assertTrue(st.wifi_join_denied)
        rows = st.rows("wireless/wifi")
        self.assertIn("no permission", [r.label for r in rows])
        self.assertTrue(any(r.kind == "scan" for r in rows))

    def test_connect_runs_off_the_main_loop(self):
        st, jobs = _join_state()
        st.wifi_target = {"ssid": "Cafe", "security": "open"}
        st.start_wifi_connect("Cafe", psk=None, hidden=False)
        self.assertEqual(st.wifi_join_phase, "connecting")
        self.assertTrue(jobs.jobs)  # not run synchronously


class PassphraseVisibilityTests(unittest.TestCase):
    def test_password_is_visible_by_default(self):
        from capstan_settings.render import _field_display
        from capstan_settings.model import Row

        st, _ = _join_state()
        self.assertTrue(st.wifi_show_psk)
        st.wifi_target = {"ssid": "Cafe-Secure", "security": "psk", "known": False, "connected": False}
        st.open_wifi_network(st.wifi_target)
        self.assertTrue(st.wifi_show_psk)
        st._wifi_psk = "hunter2"
        row = Row("wifi-psk", "password", kind="field")
        shown, hint, _focused = _field_display(st, row)
        self.assertEqual(shown, "hunter2")
        self.assertEqual(hint, "Password")   # placeholder: sentence case in every theme (0.8.0)
        st.toggle_show_psk()
        self.assertFalse(st.wifi_show_psk)
        shown, _, _ = _field_display(st, row)
        self.assertEqual(shown, "•••••••")
        st.toggle_show_psk()
        self.assertTrue(st.wifi_show_psk)
        self.assertEqual(_field_display(st, row)[0], "hunter2")

    def test_other_network_password_is_visible_by_default(self):
        from capstan_settings.render import _field_display
        from capstan_settings.model import Row

        st, _ = _join_state()
        st.open_other_network()
        self.assertTrue(st.wifi_show_psk)
        st._wifi_psk = "secret"
        shown, _, _ = _field_display(st, Row("wifi-psk", "password", kind="field"))
        self.assertEqual(shown, "secret")

    def test_eye_icon_matches_visibility(self):
        # The drawn glyph: open eye when the password is visible, slashed when hidden.
        from capstan_settings import render as SR

        src = Path(SR.__file__).read_text(encoding="utf-8")
        self.assertIn('icon = "eye" if visible else "eye_off"', src)
        self.assertIn('bt_show_pin', src)
        self.assertIn('wifi_show_psk', src)

    def test_clearing_secrets_restores_visible_default(self):
        st, _ = _join_state()
        st.wifi_show_psk = False
        st._wifi_psk = "x"
        st.clear_wifi_secrets()
        self.assertEqual(st._wifi_psk, "")
        self.assertTrue(st.wifi_show_psk)


class TitleTests(unittest.TestCase):
    def test_title_is_ssid(self):
        from capstan_settings.pages import title_for
        st, _ = _join_state()
        st.wifi_target = {"ssid": "Home 5G"}
        self.assertEqual(title_for("wireless/wifi/join", st), "Home 5G")
        self.assertEqual(title_for("wireless/wifi/detail", st), "Home 5G")
        self.assertEqual(title_for("wireless/wifi/other", st), "other network")

    def test_known_disconnected_detail_has_connect_and_summary_shows_ssid(self):
        with mock.patch("capstan_ui.device.has_radio", return_value=True):
            self.assertEqual(M.wireless_summary({"wifi": WIFI, "bluetooth": {"state": "off"}}), "Home 5G")
            wrow = next(r for r in M.wireless_rows({"wifi": WIFI}) if r.id == "wifi")
            self.assertEqual(wrow.value, "Home 5G")

        srv = FakeSysServer(lambda req: {"ok": True, "error": None, "state": "connected", "ssid": req.get("ssid"), "ip": "192.0.2.5"})
        try:
            with mock.patch.dict(os.environ, {"CAPSTAN_SYS_SOCK": srv.path}):
                st, jobs = _join_state()
                st.page = "wireless/wifi"
                st.handle_hit("wifi-known:Home")
                self.assertEqual(st.page, "wireless/wifi/detail")
                row_ids = [r.id for r in st.rows()]
                self.assertIn("wifi-forget", row_ids)
                self.assertIn("wifi-connect", row_ids)
                st.handle_hit("action:wifi-connect")
                jobs.run_all()
                self.assertEqual(st.page, "wireless/wifi")
                self.assertTrue(any(r.get("op") == "connect" and r.get("ssid") == "Home" for r in srv.requests))
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
