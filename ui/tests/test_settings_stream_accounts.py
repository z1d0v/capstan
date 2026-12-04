"""Streaming accounts (capstan-stream >= 0.8.0-4): Signed in as, TIDAL device-code
sign-in with its countdown, sign out with a confirm step, quality per service, and
an older daemon keeping the 0.8.0-2 page.

A fake daemon on a temporary UNIX socket plays every login state; nothing reaches
a real capstan-stream, the network or the device. No test reads ~/.config.
"""
from __future__ import annotations

import builtins
import contextlib
import hashlib
import io
import json
import logging
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sibling in ("capstan-settings", "capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player"):
    sys.path.insert(0, str(ROOT / sibling))
sys.path.insert(0, str(ROOT / "tests"))

from capstan_settings import layout as L  # noqa: E402
from capstan_settings import stream as S  # noqa: E402
from capstan_settings.pages import resolve_link  # noqa: E402
from capstan_settings.state_stream import SIGN_IN_PAGE  # noqa: E402
from test_settings_streaming import FakeDaemon  # noqa: E402
from testsupport.settings import state  # noqa: E402

CODE = "KQXWT"
NAME = "listener@example.com"
# Test-only credentials (no real account): "password" is the classic MD5 test vector.
EMAIL = "listener@example.com"
PASSWORD = "password"
PASSWORD_MD5 = hashlib.md5(PASSWORD.encode()).hexdigest()
BROWSER = ("tidal: this app config signs in through a browser redirect, which the device cannot show; "
           "sign in with `capstan-stream tidal login`, or use a device-code app config")


def _out() -> dict:
    return {"signed_in": False, "offline": False, "error": None, "display_name": None, "login": None}


class FakeDaemonV4(FakeDaemon):
    """capstan-stream 0.8.0-4: account, login_start (TIDAL device code), login_cancel,
    logout and quality, as docs/INTEGRATION.md "Accounts over stream.sock" writes them."""

    def __init__(self, mode: str = "v4") -> None:
        self.accounts = {"tidal": _out(), "qobuz": _out()}
        self.quality = {"tidal": "hi_res", "qobuz": "hi_res"}
        self.account_rev = 1
        self.services_rev = 1
        self.start_mode = "device"      # device | browser | config | silent
        self.logout_ok = True
        self.qobuz_mode = "ok"
        self.qobuz_md5 = None
        super().__init__(mode)

    def write_status(self, **kw) -> None:
        data = {"active": False, "pid": os.getpid(), "services_rev": getattr(self, "services_rev", 1),
                "settings_rev": self.rev, "account_rev": getattr(self, "account_rev", 1), "dsee_active": False}
        data.update(kw)
        Path(self.status).write_text(json.dumps(data))

    def bump(self, services: bool = False) -> None:
        self.account_rev += 1
        if services:
            self.services_rev += 1
        self.write_status()

    def sign_in(self, key: str, name: str | None = NAME) -> None:
        self.accounts[key].update(signed_in=True, display_name=name, login={"state": "signed_in"})
        self.bump(services=True)

    def set_login(self, key: str, login: dict | None) -> None:
        self.accounts[key]["login"] = login
        self.bump()

    def account_reply(self) -> dict:
        return {"ok": True, "accounts": json.loads(json.dumps(self.accounts)),
                "services_rev": self.services_rev, "account_rev": self.account_rev}

    def _reply(self, req: dict):
        cmd = req.get("cmd")
        if cmd == "account":
            return self.account_reply()
        if cmd == "login_start":
            if self.start_mode == "browser":
                return {"ok": False, "status": {}, "error": BROWSER}
            if self.start_mode == "config":
                return {"ok": False, "status": {}, "error": "tidal: no usable app config on this device (config)"}
            if req.get("service") == "qobuz":
                if "password" in req:
                    return {"ok": False, "status": {}, "error": "send password_md5, never the password itself"}
                if self.qobuz_mode == "config":
                    return {"ok": False, "status": {}, "error": "qobuz: no usable app config on this device (config)"}
                self.qobuz_md5 = req.get("password_md5")
                self.set_login("qobuz", {"state": "signing_in"})
                return self.account_reply()
            self.set_login("tidal", {"state": "waiting", "user_code": CODE, "verification_uri": "link.tidal.com",
                                     "verification_uri_complete": f"link.tidal.com/{CODE}", "expires_in": 300})
            return self.account_reply()
        if cmd == "login_cancel":
            login = self.accounts[req["service"]]["login"]
            if login and login["state"] in S.LOGIN_ACTIVE:
                self.set_login(req["service"], {"state": "cancelled"})
            return self.account_reply()
        if cmd == "logout":
            if not self.logout_ok:
                return {"ok": False, "status": {}, "error": "tidal: sign-out failed, the session could not be removed"}
            self.accounts[req["service"]] = _out()
            self.bump(services=True)
            return self.account_reply()
        if cmd in ("get_settings", "set_settings"):
            if cmd == "set_settings" and "quality" in req:
                if self.mode == "refuse" or any(v not in S.QUALITY_KEYS for v in req["quality"].values()):
                    return {"ok": False, "status": {}, "error": "invalid quality"}
                self.quality.update(req["quality"])
                self.rev += 1
            if cmd == "set_settings" and isinstance(req.get("dsee"), bool):
                self.dsee = req["dsee"]
                self.rev += 1
            return {"ok": True, "settings": {"dsee": self.dsee, "quality": dict(self.quality)}, "settings_rev": self.rev}
        if cmd == "services":
            return {"ok": True, "services_rev": self.services_rev, "services": {
                k: {"signed_in": a["signed_in"], "offline": a["offline"], "error": a["error"]}
                for k, a in self.accounts.items()}}
        return {"ok": False, "error": "invalid request"}


    def finish_qobuz(self) -> None:
        """Qobuz answers: the right password signs in, anything else is "auth"."""
        if self.qobuz_md5 == PASSWORD_MD5:
            self.accounts["qobuz"].update(signed_in=True, display_name="Listener")
            self.set_login("qobuz", {"state": "signed_in"})
            self.services_rev += 1
            self.write_status()
        else:
            self.set_login("qobuz", {"state": "failed", "error": "auth"})


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Timers:
    def __init__(self) -> None:
        self.calls: list = []

    def __call__(self, ms, fn):  # noqa: ANN001
        self.calls.append((ms, fn))
        return len(self.calls)


class Base(unittest.TestCase):
    daemon_mode = "v4"

    def setUp(self) -> None:
        self.d = FakeDaemonV4(self.daemon_mode)
        self.clock = Clock()
        self.timers = Timers()
        st = state()
        st.stream_sock, st.stream_status_path = self.d.sock, self.d.status
        st.stream_clock = self.clock
        st.stream_timeout_add = self.timers
        st.writes.spawn = st.spawn
        st.visible = True
        self.st = st

    def tearDown(self) -> None:
        self.d.close()

    def run_jobs(self) -> None:
        self.st.spawn.run_all()

    def open_streaming(self) -> None:
        self.st.push("streaming")
        self.run_jobs()

    def rows(self, page: str | None = None) -> list:
        return self.st.rows(page or self.st.page)

    def ids(self, page: str | None = None) -> list[str]:
        return [r.id for r in self.rows(page)]

    def row(self, rid: str, page: str | None = None):
        return next(r for r in self.rows(page) if r.id == rid)

    def tap(self, hid: str) -> str:
        return self.st.handle_hit(hid)

    def tick(self) -> bool:
        ms, fn = self.timers.calls[-1]
        self.assertEqual(ms, 1000)
        return fn()


class ParseTests(unittest.TestCase):
    def test_account_reply_keeps_documented_fields_only(self):
        rep = S.parse_account_reply({"ok": True, "services_rev": 3, "account_rev": 7, "token": "tok-FAKE", "accounts": {
            "tidal": {"signed_in": True, "offline": False, "error": None, "display_name": NAME, "user_id": 77,
                      "login": {"state": "signed_in"}},
            "qobuz": {"signed_in": False, "offline": False, "error": "boom", "display_name": "ghost",
                      "login": {"state": "waiting", "user_code": "AB CD", "verification_uri": "x y",
                                "expires_in": "300"}}}})
        self.assertTrue(rep.known)
        self.assertEqual((rep.services_rev, rep.account_rev), (3, 7))
        t, q = rep.get("tidal"), rep.get("qobuz")
        self.assertEqual((t.display_name, t.login.state), (NAME, "signed_in"))
        self.assertEqual((q.display_name, q.error), ("", ""))          # no name while signed out, odd code dropped
        self.assertEqual((q.login.user_code, q.login.verification_uri, q.login.expires_in), ("", "", None))
        self.assertNotIn(NAME, repr(rep))
        self.assertNotIn("FAKE", repr(rep))

    def test_login_view_states_and_errors(self):
        for state_ in S.LOGIN_STATES:
            lv = S.parse_account_reply({"ok": True, "accounts": {"tidal": dict(_out(), login={"state": state_})}}
                                       ).get("tidal").login
            self.assertEqual(lv.state, state_)
            self.assertEqual(lv.active, state_ in ("starting", "waiting", "signing_in"))
        bad = S.parse_account_reply({"ok": True, "accounts": {"tidal": dict(_out(), login={"state": "hacked"})}})
        self.assertIsNone(bad.get("tidal").login)
        for err in S.LOGIN_ERRORS:
            lv = S._parse_login({"state": "failed", "error": err})  # noqa: SLF001
            self.assertEqual(lv.error, err)
        self.assertEqual(S._parse_login({"state": "failed", "error": "upstream text"}).error, "")  # noqa: SLF001
        waiting = S._parse_login({"state": "waiting", "user_code": CODE, "verification_uri": "link.tidal.com",  # noqa: SLF001
                                  "verification_uri_complete": "link.tidal.com/KQXWT", "expires_in": 299})
        self.assertEqual((waiting.user_code, waiting.expires_in), (CODE, 299))
        self.assertNotIn(CODE, repr(waiting))

    def test_display_strings_are_cleaned_and_capped(self):
        rep = S.parse_account_reply({"ok": True, "accounts": {
            "tidal": dict(_out(), signed_in=True, display_name="a\x1b[31mb\n" + "x" * 500)}})
        name = rep.get("tidal").display_name
        self.assertTrue(name.startswith("a[31mb"))
        self.assertLessEqual(len(name), 120)

    def test_reason_text(self):
        self.assertEqual(S.reason_text(BROWSER)[:44], "This app config signs in through a browser r")
        self.assertNotIn("`", S.reason_text(BROWSER))
        self.assertEqual(S.reason_text(None), "")

    def test_old_daemon_account_is_unsupported(self):
        rep = S.parse_account_reply({"ok": False, "status": {}, "error": "invalid request: unknown variant `account`"})
        self.assertFalse(rep.known)
        self.assertEqual(rep.reason, S.REASON_UNSUPPORTED)

    def test_settings_quality(self):
        rep = S.parse_settings_reply({"ok": True, "settings_rev": 4, "settings": {
            "dsee": False, "quality": {"tidal": "cd", "qobuz": "ultra"}}})
        self.assertEqual((rep.quality_of("tidal"), rep.quality_of("qobuz")), ("cd", ""))
        v3 = S.parse_settings_reply({"ok": True, "settings_rev": 1, "settings": {"dsee": True}})
        self.assertEqual(v3.quality, ())

    def test_qobuz_login_is_never_sent(self):
        with mock.patch.object(S, "exchange") as ex:
            rep = S.login_start("qobuz", sock="/nonexistent")
        ex.assert_not_called()
        self.assertFalse(rep.known)


class StreamingPageTests(Base):
    def test_account_replaces_services_and_shows_signed_in_as(self):
        self.d.sign_in("tidal")
        self.open_streaming()
        self.assertIn("account", self.d.cmds())
        self.assertNotIn("services", self.d.cmds())            # the account answers sign-in state too
        r = self.row("stream-tidal")
        self.assertEqual((r.label, r.value, r.kind), ("signed in as", NAME, "value"))
        q = self.row("stream-quality-tidal")
        self.assertEqual((q.kind, q.value, q.target), ("nav", "Hi-Res", "streaming/tidal/quality"))
        self.assertIn("stream-signout-tidal", self.ids())
        self.assertNotIn("stream-signin-tidal", self.ids())
        self.assertIn("stream-dsee", self.ids())                # DSEE stays
        self.assertEqual(self.st.rows("hub")[1].value, "TIDAL")

    def test_signed_in_without_a_name_yet_shows_the_status(self):
        self.d.sign_in("tidal", name=None)
        self.open_streaming()
        self.assertEqual((self.row("stream-tidal").label, self.row("stream-tidal").value), ("signed in", ""))
        self.d.accounts["tidal"]["display_name"] = NAME          # fetched in the background
        self.d.bump()
        self.st.refresh_stream()
        self.run_jobs()
        self.assertEqual(self.row("stream-tidal").value, NAME)

    def test_offline_and_expired(self):
        self.d.sign_in("tidal")
        self.d.accounts["tidal"]["offline"] = True
        self.open_streaming()
        self.assertEqual(self.row("stream-tidal").label, "signed in as (offline)")
        self.d.accounts["tidal"].update(offline=False, error="auth_expired")
        self.d.bump(services=True)
        self.st.refresh_stream()
        self.run_jobs()
        self.assertEqual(self.row("stream-tidal").label, "sign-in expired")
        self.assertIn("stream-signin-tidal", self.ids())        # sign in again, or sign out
        self.assertIn("stream-signout-tidal", self.ids())

    def test_qobuz_rows(self):
        self.open_streaming()
        self.assertEqual([i for i in self.ids() if "qobuz" in i], ["s-qobuz", "stream-qobuz", "stream-signin-qobuz"])
        self.d.sign_in("qobuz", name="Listener")
        self.st.refresh_stream()
        self.run_jobs()
        ids = [i for i in self.ids() if "qobuz" in i]
        self.assertEqual(ids, ["s-qobuz", "stream-qobuz", "stream-quality-qobuz", "stream-signout-qobuz"])

    def test_signed_out_tidal_offers_sign_in_and_no_quality(self):
        self.open_streaming()
        self.assertEqual(self.row("stream-tidal").label, "not signed in")
        self.assertEqual(self.row("stream-signin-tidal").kind, "action")
        self.assertNotIn("stream-quality-tidal", self.ids())
        self.assertNotIn("stream-signout-tidal", self.ids())

    def test_tidal_not_set_up_has_no_sign_in_button(self):
        self.d.accounts["tidal"]["error"] = "config"
        self.open_streaming()
        self.assertEqual(self.row("stream-tidal").label, "not set up")
        self.assertNotIn("stream-signin-tidal", self.ids())

    def test_drawn_rows_hit_the_handlers(self):
        self.open_streaming()
        hits = [h for h, _r in L.page_hits(self.st.page, self.rows(), self.st.themes, back=True, state=self.st)]
        self.assertIn("action:stream-signin-tidal", hits)

    def test_deep_links_open_but_never_act(self):
        # Every page stays a deep link (test_settings_hub); opening one sends nothing.
        for page in ("streaming/tidal/sign-in", "streaming/qobuz/sign-in", "streaming/tidal/sign-out"):
            self.assertEqual(resolve_link(page), (page, None))
            n = len(self.d.requests)
            self.assertTrue(self.st.open_view(page))
            self.rows()
            self.run_jobs()
            self.assertFalse([r for r in self.d.requests[n:] if r["cmd"] in ("login_start", "logout")])


class SignInTests(Base):
    def start(self) -> None:
        self.open_streaming()
        before = list(self.d.requests)
        self.assertEqual(self.tap("action:stream-signin-tidal"), "redraw")
        self.assertEqual(self.st.page, SIGN_IN_PAGE)
        self.assertEqual(self.d.requests, before)               # nothing sent on the tap
        self.assertEqual(self.ids(), ["stream-login-state", "stream-login-cancel"])
        self.assertEqual(self.row("stream-login-state").label, "getting a code")
        self.run_jobs()
        new = self.d.requests[len(before):]
        self.assertEqual([r for r in new if r["cmd"] == "login_start"], [{"cmd": "login_start", "service": "tidal"}])

    def test_waiting_shows_code_link_and_a_countdown(self):
        self.start()
        self.assertEqual(self.ids(), ["stream-login-prompt", "stream-login-qr", "stream-login-code",
                                      "stream-login-time", "stream-login-cancel"])
        self.assertEqual(self.row("stream-login-prompt").label, "on your phone, scan or open link.tidal.com")
        self.assertEqual(self.row("stream-login-qr").kind, "qr")
        self.assertEqual(self.row("stream-login-qr").value, f"https://link.tidal.com/{CODE}")
        self.assertEqual((self.row("stream-login-code").label, self.row("stream-login-code").kind), (CODE, "passkey"))
        self.assertEqual(self.row("stream-login-time").label, "enter this code there. It expires in 5:00.")
        self.clock.t += 28.2
        self.assertEqual(self.row("stream-login-time").label, "enter this code there. It expires in 4:32.")

    def test_auth_expired_with_signed_in_false_shows_expired_and_sign_out(self):
        self.d.accounts["tidal"] = {
            "signed_in": False, "offline": False, "error": "auth_expired",
            "display_name": None, "login": None,
        }
        self.st.refresh_stream(force=True)
        self.run_jobs()
        rows = {r.id: r for r in self.st.rows("streaming")}
        self.assertEqual(rows["stream-tidal"].label, "sign-in expired")
        self.assertIn("stream-signin-tidal", rows)
        self.assertIn("stream-signout-tidal", rows)

    def test_qobuz_password_eye_hit_is_not_shadowed_by_field(self):
        from capstan_settings import layout as L
        from capstan_settings.state_stream import QOBUZ_SIGN_IN_PAGE
        self.st.open_qobuz_sign_in()
        rows = self.st.rows(QOBUZ_SIGN_IN_PAGE)
        hits = L.row_hits(rows, 0.0)
        eye = next((r for hid, r in hits if hid == "qobuz-eye"), None)
        self.assertIsNotNone(eye)
        cx, cy = eye[0] + eye[2] / 2.0, eye[1] + eye[3] / 2.0
        matched = next((hid for hid, r in hits if L.rect_contains(r, cx, cy)), "")
        self.assertEqual(matched, "qobuz-eye")

    def test_tick_redraws_polls_account_rev_and_stops(self):
        self.start()
        self.assertEqual(len(self.timers.calls), 1)
        n = len(self.d.requests)
        self.assertTrue(self.tick())
        self.run_jobs()
        self.assertNotIn("account", [r["cmd"] for r in self.d.requests[n:]])   # stream.json unchanged
        self.d.set_login("tidal", {"state": "signing_in"})                       # approved on the phone
        self.assertTrue(self.tick())
        self.run_jobs()
        self.assertIn("account", [r["cmd"] for r in self.d.requests[n:]])
        self.assertEqual(self.row("stream-login-state").label, "signing in")
        self.d.sign_in("tidal")
        self.tick()
        self.run_jobs()
        self.assertEqual(self.st.page, "streaming")                              # back by itself
        self.assertEqual(self.row("stream-tidal").value, NAME)
        self.assertFalse(self.tick())                                            # done: the tick ends

    def test_tick_asks_the_account_now_and_then_even_without_a_new_rev(self):
        self.start()
        n = len(self.d.requests)
        for _ in range(5):
            self.tick()
            self.run_jobs()
        self.assertEqual([r["cmd"] for r in self.d.requests[n:]].count("account"), 1)

    def test_tick_stops_when_hidden_or_left(self):
        self.start()
        self.st.visible = False
        self.assertFalse(self.tick())
        self.st.visible = True
        self.st.start_stream_login()       # running login: shows it again, restarts the tick
        self.run_jobs()
        self.assertEqual(self.st.page, SIGN_IN_PAGE)
        self.st.go_back()
        self.assertFalse(self.tick())

    def test_every_failure_has_its_message_and_try_again(self):
        self.start()
        want = {
            "expired": "the code expired. Try again for a new one.",
            "denied": "the sign-in was declined",
            "auth": "TIDAL did not accept the sign-in",
            "network": "no connection to TIDAL. Check Wi-Fi and try again.",
            "unavailable": "TIDAL is not answering. Try again later.",
            "config": "TIDAL sign-in is not set up on this player",
        }
        for err, text in want.items():
            self.d.set_login("tidal", {"state": "failed", "error": err})
            self.st.refresh_stream()
            self.run_jobs()
            self.assertEqual(self.ids(), ["stream-login-state", "stream-login-cancel", "stream-login-retry"], err)
            self.assertEqual(self.row("stream-login-state").label, text)
            self.assertEqual(self.row("stream-login-state").kind, "prompt")

    def test_cancelled_elsewhere(self):
        self.start()
        self.d.set_login("tidal", {"state": "cancelled"})
        self.st.refresh_stream()
        self.run_jobs()
        self.assertEqual(self.row("stream-login-state").label, "the sign-in was cancelled")
        self.assertIn("stream-login-retry", self.ids())

    def test_the_code_runs_out_on_the_screen(self):
        self.start()
        self.clock.t += 301
        self.assertEqual(self.row("stream-login-state").label, "the code expired. Try again for a new one.")
        self.assertNotIn("stream-login-code", self.ids())
        n = len(self.d.requests)
        self.tap("action:stream-login-retry")
        self.assertEqual(self.row("stream-login-state").label, "getting a code")
        self.run_jobs()
        self.assertIn({"cmd": "login_start", "service": "tidal"}, self.d.requests[n:])
        self.assertEqual(self.row("stream-login-time").label, "enter this code there. It expires in 5:00.")

    def test_cancel_goes_back_at_once_and_tells_the_daemon(self):
        self.start()
        self.tap("action:stream-login-cancel")
        self.assertEqual(self.st.page, "streaming")
        self.assertNotIn({"cmd": "login_cancel", "service": "tidal"}, self.d.requests)
        self.run_jobs()
        self.assertIn({"cmd": "login_cancel", "service": "tidal"}, self.d.requests)
        self.assertEqual(self.row("stream-tidal").label, "not signed in")
        self.assertIn("stream-signin-tidal", self.ids())

    def test_cancel_after_a_failure_sends_nothing(self):
        self.start()
        self.d.set_login("tidal", {"state": "failed", "error": "denied"})
        self.st.refresh_stream()
        self.run_jobs()
        self.tap("action:stream-login-cancel")
        self.run_jobs()
        self.assertEqual(self.st.page, "streaming")
        self.assertNotIn("login_cancel", self.d.cmds())

    def test_back_keeps_the_login_and_sign_in_shows_it_again(self):
        self.start()
        self.tap("back")
        self.assertEqual(self.st.page, "streaming")
        self.assertEqual(self.row("stream-tidal").label, "signing in")
        self.assertNotIn("login_cancel", self.d.cmds())
        self.tap("action:stream-signin-tidal")
        self.run_jobs()
        self.assertEqual(self.d.cmds().count("login_start"), 1)          # the same login, not a new code
        self.assertEqual(self.row("stream-login-code").label, CODE)

    def test_refused_start_shows_its_reason(self):
        self.d.start_mode = "browser"
        self.start()
        r = self.row("stream-login-state")
        self.assertEqual(r.kind, "prompt")
        self.assertTrue(r.label.startswith("This app config signs in through a browser redirect"))
        self.assertIn("capstan-stream tidal login", r.label)
        self.assertNotIn("`", r.label)
        self.assertNotIn("tidal:", r.label)
        self.assertEqual(self.ids(), ["stream-login-state", "stream-login-close"])
        self.tap("action:stream-login-close")
        self.assertEqual(self.st.page, "streaming")
        self.st.start_stream_login()
        self.assertEqual(self.row("stream-login-state").label, "getting a code")  # the old reason is gone

    def test_unreachable_daemon_on_start(self):
        self.open_streaming()
        self.st.stream_sock = os.path.join(self.d.tmp.name, "gone.sock")
        self.tap("action:stream-signin-tidal")
        self.run_jobs()
        self.assertEqual(self.row("stream-login-state").label, "could not reach streaming. Try again.")
        self.assertIn("stream-login-retry", self.ids())

    def test_silent_daemon_does_not_hold_the_tap(self):
        self.open_streaming()
        self.d.mode = "silent"
        with mock.patch.object(S, "ACCOUNT_TIMEOUT_S", 0.2), \
                mock.patch.object(S.login_start, "__kwdefaults__", {"sock": None, "timeout": 0.2}):
            self.tap("action:stream-signin-tidal")
            self.assertEqual(self.row("stream-login-state").label, "getting a code")
            self.run_jobs()
        self.assertEqual(self.row("stream-login-state").label, "could not reach streaming. Try again.")


class SignOutTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.d.sign_in("tidal")
        self.open_streaming()

    def test_sign_out_asks_first(self):
        self.tap("action:stream-signout-tidal")
        self.assertEqual(self.st.page, "streaming/tidal/sign-out")
        self.assertNotIn("logout", self.d.cmds())
        self.assertEqual(self.ids(), ["stream-signout-q", "stream-signout-cancel", "stream-signout-confirm-tidal"])
        self.assertEqual(self.row("stream-signout-q").label,
                         "sign out of TIDAL? This removes its sign-in from the player.")
        self.tap("action:stream-signout-cancel")
        self.assertEqual(self.st.page, "streaming")
        self.run_jobs()
        self.assertNotIn("logout", self.d.cmds())

    def test_confirm_signs_out_in_a_worker(self):
        self.tap("action:stream-signout-tidal")
        self.tap("action:stream-signout-confirm-tidal")
        self.assertNotIn("logout", self.d.cmds())
        self.run_jobs()
        self.assertIn({"cmd": "logout", "service": "tidal"}, self.d.requests)
        self.assertEqual(self.st.page, "streaming")
        self.assertEqual(self.row("stream-tidal").label, "not signed in")
        self.assertIn("stream-signin-tidal", self.ids())
        self.assertEqual(self.st.rows("hub")[1].value, "not signed in")

    def test_a_failed_sign_out_says_so_and_stays(self):
        self.d.logout_ok = False
        self.tap("action:stream-signout-tidal")
        self.tap("action:stream-signout-confirm-tidal")
        self.run_jobs()
        self.assertEqual(self.st.page, "streaming/tidal/sign-out")
        self.assertEqual(self.st.writes.note, "could not sign out of TIDAL")

    def test_confirm_only_for_the_page_service(self):
        self.tap("action:stream-signout-tidal")
        self.tap("action:stream-signout-confirm-qobuz")
        self.run_jobs()
        self.assertNotIn("logout", self.d.cmds())

    def test_qobuz_sign_out(self):
        self.d.sign_in("qobuz", name="Listener")
        self.st.refresh_stream()
        self.run_jobs()
        self.tap("action:stream-signout-qobuz")
        self.tap("action:stream-signout-confirm-qobuz")
        self.run_jobs()
        self.assertIn({"cmd": "logout", "service": "qobuz"}, self.d.requests)
        self.assertEqual([i for i in self.ids() if "qobuz" in i], ["s-qobuz", "stream-qobuz", "stream-signin-qobuz"])


class QualityTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.d.sign_in("tidal")
        self.open_streaming()

    def test_picker_shows_the_three_qualities(self):
        self.tap("open:streaming/tidal/quality")
        self.assertEqual(self.st.page, "streaming/tidal/quality")
        rows = self.rows()
        self.assertEqual([r.id for r in rows], ["stream-q:tidal:hi_res", "stream-q:tidal:cd", "stream-q:tidal:lossy"])
        self.assertEqual([r.label.split("  ")[0] for r in rows], ["Hi-Res", "CD", "Lossy"])
        self.assertEqual([r.selected for r in rows], [True, False, False])

    def test_pick_is_drawn_at_once_and_saved_off_the_ui_thread(self):
        self.tap("open:streaming/tidal/quality")
        self.run_jobs()
        n = len(self.d.requests)
        self.tap("choice:stream-q:tidal:cd")
        self.assertEqual([r.selected for r in self.rows()], [False, True, False])
        self.assertEqual(len(self.d.requests), n)
        self.run_jobs()
        self.assertEqual(self.d.requests[n], {"cmd": "set_settings", "quality": {"tidal": "cd"}})
        self.assertEqual(self.st.stream_settings.quality_of("tidal"), "cd")
        self.assertEqual(self.row("stream-quality-tidal", "streaming").value, "CD")

    def test_a_refused_pick_reverts(self):
        self.tap("open:streaming/tidal/quality")
        self.run_jobs()
        self.d.mode = "refuse"
        self.tap("choice:stream-q:tidal:lossy")
        self.run_jobs()
        self.assertEqual([r.selected for r in self.rows()], [True, False, False])
        self.assertEqual(self.st.writes.note, "could not change TIDAL quality")

    def test_no_quality_rows_from_a_0_8_0_3_settings_reply(self):
        self.st.stream_settings = S.parse_settings_reply({"ok": True, "settings_rev": 1, "settings": {"dsee": True}})
        self.assertNotIn("stream-quality-tidal", self.ids("streaming"))
        self.assertFalse(self.st.set_stream_quality("tidal", "cd"))
        self.assertEqual(self.ids("streaming/tidal/quality"), ["stream-q-none"])

    def test_bad_values_never_leave_the_page(self):
        n = len(self.d.requests)
        self.tap("choice:stream-q:tidal:ultra")
        self.tap("choice:stream-q:spotify:cd")
        self.run_jobs()
        self.assertEqual(len(self.d.requests), n)


class OldDaemonTests(Base):
    """capstan-stream 0.8.0-3 (no account): the 0.8.0-2 page, untouched."""
    daemon_mode = "new"

    def setUp(self) -> None:
        super().setUp()
        real = self.d._reply

        def v3(req):  # noqa: ANN001
            if req.get("cmd") in ("account", "login_start", "login_cancel", "logout"):
                return {"ok": False, "status": {}, "error": f"invalid request: unknown variant `{req['cmd']}`"}
            if req.get("cmd") in ("get_settings", "set_settings"):
                return {"ok": True, "settings": {"dsee": self.d.dsee}, "settings_rev": self.d.rev}
            return real(req)

        self.d._reply = v3
        self.d.sign_in("tidal")

    def test_rows_match_0_8_0_2(self):
        self.open_streaming()
        self.assertEqual(self.ids(), ["s-tidal", "stream-tidal", "s-qobuz", "stream-qobuz", "s-stream-sound", "stream-dsee"])
        self.assertEqual((self.row("stream-tidal").label, self.row("stream-tidal").value), ("signed in", ""))
        self.assertIn("services", self.d.cmds())

    def test_account_is_not_asked_again_for_the_same_daemon(self):
        self.open_streaming()
        self.d.bump(services=True)
        self.st.refresh_stream()
        self.run_jobs()
        self.assertEqual(self.d.cmds().count("account"), 1)
        self.assertEqual(self.d.cmds().count("services"), 2)
        self.d.write_status(pid=1)              # a restarted (maybe upgraded) daemon
        self.st.refresh_stream()
        self.run_jobs()
        self.assertEqual(self.d.cmds().count("account"), 2)

    def test_account_actions_do_nothing(self):
        self.open_streaming()
        self.assertFalse(self.st.start_stream_login())
        self.assertFalse(self.st.open_stream_sign_out("tidal"))
        self.tap("action:stream-signout-confirm-tidal")
        self.run_jobs()
        self.assertEqual(self.st.page, "streaming")
        self.assertFalse([c for c in self.d.cmds() if c in ("login_start", "logout")])


class QobuzSignInTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.osk: list[bool] = []
        self.st._osk = self.osk.append
        self.open_streaming()

    def type(self, text: str) -> None:
        for ch in text:
            self.assertEqual(self.st.qobuz_key(ch), "redraw")

    def fill(self, email: str = EMAIL, password: str = PASSWORD) -> None:
        self.tap("action:stream-signin-qobuz")
        self.type(email)
        self.st.qobuz_key("Return")
        self.type(password)

    def field(self, rid: str) -> str:
        from capstan_settings import render as R

        row = self.row(rid)
        return R._field_display(self.st, row)[0]  # noqa: SLF001

    def test_hash_is_md5_hex_of_utf8(self):
        from capstan_settings.state_stream import _md5_hex

        self.assertEqual(_md5_hex(PASSWORD), PASSWORD_MD5)
        self.assertEqual(_md5_hex(""), "d41d8cd98f00b204e9800998ecf8427e")
        self.assertEqual(_md5_hex("\u00e9"), hashlib.md5(b"\xc3\xa9").hexdigest())   # UTF-8 bytes
        self.assertTrue(S.is_md5_hex(_md5_hex("p\u00e4ss w\u00f6rd")))

    def test_form_fields_keyboard_and_masked_password(self):
        self.tap("action:stream-signin-qobuz")
        self.assertEqual(self.st.page, "streaming/qobuz/sign-in")
        self.assertEqual(self.ids(), ["qobuz-email", "qobuz-password", "qobuz-signin-submit", "stream-login-cancel"])
        self.assertEqual((self.row("qobuz-email").kind, self.row("qobuz-password").kind), ("field", "field"))
        self.assertEqual(self.st.qobuz_field, "email")
        self.assertEqual(self.osk, [True])                     # the on-screen keyboard, as Wi-Fi
        self.type(EMAIL)
        self.st.qobuz_key("Return")
        self.assertEqual(self.st.qobuz_field, "password")
        self.type(PASSWORD)
        self.assertEqual(self.field("qobuz-email"), EMAIL)
        self.assertEqual(self.field("qobuz-password"), "\u2022" * len(PASSWORD))   # masked by default
        self.tap("qobuz-eye")
        self.assertEqual(self.field("qobuz-password"), PASSWORD)
        self.tap("qobuz-eye")
        self.st.qobuz_key("BackSpace")
        self.assertEqual(len(self.st._qobuz_pw), len(PASSWORD) - 1)  # noqa: SLF001
        for r in self.rows():                                   # the typed text is never put into a row
            self.assertNotIn(EMAIL, r.label + r.value)
        hits = [h for h, _r in L.page_hits(self.st.page, self.rows(), self.st.themes, back=True, state=self.st)]
        for h in ("field:qobuz-email", "field:qobuz-password", "qobuz-eye", "action:qobuz-signin-submit"):
            self.assertIn(h, hits)

    def test_sign_in_sends_md5_and_clears_the_field_before_sending(self):
        self.fill()
        n = len(self.d.requests)
        self.assertEqual(self.tap("action:qobuz-signin-submit"), "redraw")
        self.assertEqual(self.st._qobuz_pw, "")               # noqa: SLF001  cleared on the tap
        self.assertEqual(self.field("qobuz-password") if "qobuz-password" in self.ids() else "", "")
        self.assertEqual(self.st.qobuz_field, "")
        self.assertEqual(self.osk[-1], False)
        self.assertEqual(len(self.d.requests), n)              # nothing sent on the UI thread
        self.assertEqual(self.ids(), ["stream-login-state", "stream-login-cancel"])
        self.assertEqual(self.row("stream-login-state").label, "signing in")
        self.run_jobs()
        sent = [r for r in self.d.requests[n:] if r["cmd"] == "login_start"]
        self.assertEqual(sent, [{"cmd": "login_start", "service": "qobuz", "email": EMAIL,
                                 "password_md5": PASSWORD_MD5}])
        for raw in self.d.raw:
            self.assertNotIn(b'"password"', raw)
            self.assertNotIn(b":" + json.dumps(PASSWORD).encode(), raw)
        self.assertEqual(self.row("stream-login-state").label, "signing in")
        self.d.finish_qobuz()
        self.assertTrue(self.tick())
        self.run_jobs()
        self.assertEqual(self.st.page, "streaming")             # back by itself
        self.assertEqual((self.row("stream-qobuz").label, self.row("stream-qobuz").value), ("signed in as", "Listener"))
        self.assertEqual((self.st._qobuz_pw, self.st._qobuz_email), ("", ""))  # noqa: SLF001

    def test_wrong_password_clears_the_field_and_says_so(self):
        self.fill(password="FAKE-wrong")
        self.tap("action:qobuz-signin-submit")
        self.run_jobs()
        self.d.finish_qobuz()
        self.st.refresh_stream()
        self.run_jobs()
        self.assertEqual(self.st.page, "streaming/qobuz/sign-in")
        self.assertEqual(self.ids(), ["qobuz-email", "qobuz-password", "stream-login-state",
                                      "qobuz-signin-submit", "stream-login-cancel"])
        self.assertEqual(self.row("stream-login-state").label, "Qobuz did not accept this email and password")
        self.assertEqual(self.st._qobuz_pw, "")               # noqa: SLF001
        self.assertEqual(self.field("qobuz-password"), "")
        self.assertEqual(self.field("qobuz-email"), EMAIL)     # kept for the retry, until the page is left
        self.tap("field:qobuz-password")
        self.type(PASSWORD)
        self.tap("action:qobuz-signin-submit")
        self.run_jobs()
        self.assertEqual(self.d.qobuz_md5, PASSWORD_MD5)

    def test_refused_and_unreachable_clear_the_field(self):
        self.d.qobuz_mode = "config"
        self.fill()
        self.tap("action:qobuz-signin-submit")
        self.run_jobs()
        self.assertEqual(self.row("stream-login-state").label, "No usable app config on this device (config)")
        self.assertEqual(self.st._qobuz_pw, "")               # noqa: SLF001
        self.st.stream_sock = os.path.join(self.d.tmp.name, "gone.sock")
        self.tap("field:qobuz-password")
        self.type(PASSWORD)
        self.tap("action:qobuz-signin-submit")
        self.run_jobs()
        self.assertEqual(self.row("stream-login-state").label, "could not reach streaming. Try again.")
        self.assertEqual(self.st._qobuz_pw, "")               # noqa: SLF001

    def test_empty_fields_send_nothing(self):
        self.tap("action:stream-signin-qobuz")
        self.type(EMAIL)
        self.tap("action:qobuz-signin-submit")
        self.run_jobs()
        self.assertNotIn("login_start", self.d.cmds())
        self.assertEqual(self.row("stream-login-state").label, "enter your email and password")

    def test_cancel_while_signing_in(self):
        self.fill()
        self.tap("action:qobuz-signin-submit")
        self.run_jobs()
        self.tap("action:stream-login-cancel")
        self.assertEqual(self.st.page, "streaming")
        self.run_jobs()
        self.assertIn({"cmd": "login_cancel", "service": "qobuz"}, self.d.requests)
        self.assertEqual((self.st._qobuz_pw, self.st._qobuz_email), ("", ""))  # noqa: SLF001

    def test_leaving_or_hiding_drops_what_was_typed(self):
        self.fill()
        self.tap("back")
        self.assertEqual((self.st._qobuz_pw, self.st._qobuz_email, self.st.qobuz_field), ("", "", ""))  # noqa: SLF001
        self.fill()
        self.st.hide()
        self.assertEqual((self.st._qobuz_pw, self.st._qobuz_email), ("", ""))  # noqa: SLF001
        self.assertNotIn("login_start", self.d.cmds())

    def test_secrets_stay_out_of_reprs_logs_and_output(self):
        buf, out = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(buf)
        root = logging.getLogger()
        old = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.fill()
                snapshot = repr(self.st) + repr(self.st.stream_view())
                self.tap("action:qobuz-signin-submit")
                self.run_jobs()
                self.d.finish_qobuz()
                self.st.refresh_stream()
                self.run_jobs()
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        for text in (buf.getvalue(), out.getvalue(), snapshot):
            for secret in (PASSWORD_MD5, EMAIL, "\u2022" * len(PASSWORD)):
                self.assertNotIn(secret, text)
        self.assertNotIn("_qobuz_pw", repr(self.st))

    def test_login_start_qobuz_checks_its_input(self):
        with mock.patch.object(S, "exchange") as ex:
            for args in (("", PASSWORD_MD5), (EMAIL, PASSWORD), (EMAIL, PASSWORD_MD5.upper()), (EMAIL, "")):
                self.assertFalse(S.login_start_qobuz(*args, sock="/nonexistent").known)
        ex.assert_not_called()


class PrivacyTests(Base):
    def test_no_code_or_name_in_logs_or_output_and_no_config_reads(self):
        opened: list[str] = []
        real_open = builtins.open

        def spy(file, *a, **k):  # noqa: ANN001
            opened.append(str(file))
            return real_open(file, *a, **k)

        buf = io.StringIO()
        handler = logging.StreamHandler(buf)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                    mock.patch("builtins.open", spy), mock.patch("io.open", spy):
                self.open_streaming()
                self.tap("action:stream-signin-tidal")
                self.run_jobs()
                self.rows()
                self.d.sign_in("tidal")
                self.st.refresh_stream()
                self.run_jobs()
                self.rows()
                self.tap("action:stream-signout-tidal")
                self.tap("action:stream-signout-confirm-tidal")
                self.run_jobs()
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        for text in (buf.getvalue(), out.getvalue(), err.getvalue()):
            self.assertNotIn(CODE, text)
            self.assertNotIn(NAME, text)
            self.assertNotIn("listener", text.lower())
        self.assertFalse([p for p in opened if ".config" in p])
        self.assertFalse([r for r in self.d.requests if "password" in json.dumps(r)])
        for mod in ("stream.py", "state_stream.py"):
            src = (ROOT / "capstan-settings" / "capstan_settings" / mod).read_text()
            for bad in (".config", "print(", "logging", "logger", "environ", "subprocess", "argv"):
                if bad == "environ" and mod == "stream.py":
                    continue    # XDG_RUNTIME_DIR only (run_dir), never a secret
                self.assertNotIn(bad, src, (mod, bad))


if __name__ == "__main__":
    unittest.main()
