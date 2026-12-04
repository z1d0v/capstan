"""SettingsState: the Streaming page (capstan-stream accounts, quality and DSEE).

Every daemon call runs in a worker (self.spawn) with a deadline and comes back
through self.idle_add; a tap or a draw never waits on stream.sock. stream.json is
read for its revisions: the account (or, from an older daemon, services) and the
settings are asked again only when the daemon (pid) or a revision changed, or
when the page is opened.

In-app sign-in (capstan-stream >= 0.8.0-4): TIDAL's device code, and Qobuz's
e-mail + password form. While a sign-in screen is up and a login runs, a 1 s tick
redraws (the TIDAL countdown) and re-reads stream.json in a worker; a new
account_rev there fetches the login state.

The Qobuz password lives only in self._qobuz_pw while it is typed. On Sign in it
is hashed (MD5 hex, what Qobuz's login takes) on the spot and the field is
emptied before the worker even starts; the worker drops the hash after its one
send. Nothing here logs, prints or stores the password, its hash, the e-mail,
the TIDAL code, the account name or any reply.
"""
from __future__ import annotations

import math
from typing import Any

from . import stream

DSEE_KEY = "stream-dsee"
DSEE_FIELD = "stream_dsee"
DSEE_LABEL = "DSEE Ultimate"
DSEE_DETAIL = "Only 44.1 and 48 kHz streams. Applies from the next track."
DSEE_ACTIVE = "Active on this track"
# Transient answers keep the last good one, so a row does not blink while the daemon is busy.
_TRANSIENT = (stream.REASON_TIMEOUT, stream.REASON_BAD_REPLY)

SERVICE_NAMES = dict(stream.SERVICES)
STREAM_PAGE = "streaming"
SIGN_IN_PAGE = "streaming/tidal/sign-in"
QOBUZ_SIGN_IN_PAGE = "streaming/qobuz/sign-in"
SIGN_IN_PAGES = {"tidal": SIGN_IN_PAGE, "qobuz": QOBUZ_SIGN_IN_PAGE}
MAX_PASSWORD = 128


def sign_in_service(page: str) -> str:
    return next((k for k, v in SIGN_IN_PAGES.items() if v == page), "")


def quality_page(service: str) -> str:
    return f"streaming/{service}/quality"


def sign_out_page(service: str) -> str:
    return f"streaming/{service}/sign-out"


def service_of_page(page: str) -> str:
    parts = (page or "").split("/")
    return parts[1] if len(parts) >= 3 and parts[0] == STREAM_PAGE and parts[1] in SERVICE_NAMES else ""


def quality_field(service: str) -> str:
    return f"stream_quality_{service}"


TICK_MS = 1000
TICK_ACCOUNT_EVERY = 5      # ask the account every 5 ticks even if stream.json missed a step
SIGN_IN_PHASES = ("starting", "waiting", "signing_in", "signed_in", "failed", "expired",
                  "cancelled", "refused", "unreachable", "idle")


class StreamMixin:
    def _stream_keys(self) -> tuple[tuple[int, int], tuple[int, int]]:
        info = self.stream_info or stream.StreamInfo()
        return (info.pid, info.services_rev), (info.pid, info.settings_rev)

    # --- reading ------------------------------------------------------------

    def refresh_stream(self, force: bool = False, account: bool = False) -> None:
        """Re-read stream.json, then ask the daemon only what changed. Never blocks.

        account=True asks for the account even if no revision moved (the login tick)."""
        if self._stream_busy:
            self._stream_again = True
            self._stream_force = self._stream_force or force
            self._stream_force_account = self._stream_force_account or account
            return
        self._stream_busy = True
        last_srv_key, last_set_key = self._stream_keys()
        last_acct_key = self._stream_acct_key
        have_srv = self.stream_services is not None and self.stream_services.known
        have_set = self.stream_settings is not None
        acct = self.stream_account
        have_acct = acct is not None and acct.known
        no_acct_pid = self._stream_no_account_pid
        sock = self.stream_sock
        status = self.stream_status_path

        def work() -> None:
            try:
                info = stream.read_status(status)
                available = info.present or stream.installed()
                srv_key = (info.pid, info.services_rev)
                set_key = (info.pid, info.settings_rev)
                acct_key = (info.pid, info.services_rev, info.account_rev)
                account_rep = None
                services = None
                old_daemon = no_acct_pid is not None and no_acct_pid == info.pid
                if not old_daemon and (force or account or not have_acct or acct_key != last_acct_key):
                    account_rep = stream.query_account(sock=sock)
                    if account_rep.known:
                        services = account_rep.services()
                    elif account_rep.reason == stream.REASON_UNSUPPORTED:
                        old_daemon = True      # 0.8.0-3 or older: the services call, as before
                    else:
                        services = stream.ServicesReport(reason=account_rep.reason)   # down / busy
                if old_daemon and (force or not have_srv or srv_key != last_srv_key or account_rep is not None):
                    services = stream.query_services(sock=sock)
                settings = (stream.get_settings(sock=sock)
                            if force or not have_set or set_key != last_set_key else None)
            except Exception:  # noqa: BLE001  a broken read is "unknown", never a dead worker
                info, available, services, settings, account_rep = stream.StreamInfo(), False, None, None, None

            def deliver() -> bool:
                self._stream_busy = False
                if self.apply_stream(info, services, settings, available=available, account=account_rep):
                    self._stream_changed()
                if self._stream_again:
                    again_force, again_acct = self._stream_force, self._stream_force_account
                    self._stream_again = self._stream_force = self._stream_force_account = False
                    self.refresh_stream(force=again_force, account=again_acct)
                return False

            (self.idle_add or (lambda fn: fn()))(deliver)

        self.spawn(work)

    def _stream_changed(self) -> None:
        if self.writes is not None:
            self.writes.on_change()

    def apply_stream(self, info: stream.StreamInfo, services: stream.ServicesReport | None,
                     settings: stream.SettingsReport | None, *, available: bool,
                     account: stream.AccountReport | None = None) -> bool:
        """Take a worker's answer (main thread). True when something drawn changed."""
        before = self._stream_snapshot()
        self.stream_available = bool(available)
        self.stream_info = info
        if services is not None and (services.reason not in _TRANSIENT or self.stream_services is None):
            self.stream_services = services
        if settings is not None and (settings.reason not in _TRANSIENT or self.stream_settings is None
                                     or not self.stream_settings.known):
            self.stream_settings = settings
        if account is not None:
            self._take_account(account, pid=info.pid)
        return self._stream_snapshot() != before

    def _take_account(self, account: stream.AccountReport, *, pid: int) -> None:
        if account.known:
            self.stream_account = account
            self._stream_acct_key = (pid, account.services_rev, account.account_rev)   # = stream.json's
            self._stream_no_account_pid = None
            self.stream_services = account.services()
        elif account.reason == stream.REASON_UNSUPPORTED:
            self.stream_account = account          # known=False: the 0.8.0-2 rows
            self._stream_no_account_pid = pid
        elif account.reason not in _TRANSIENT or self.stream_account is None:
            self.stream_account = account          # down: nothing to show
        self._follow_login()

    def _stream_snapshot(self) -> tuple:
        info = self.stream_info or stream.StreamInfo()
        return (self.stream_available, info.active, info.dsee_active, self.stream_services, self.stream_settings,
                self.stream_account, self.stream_login_note, self.stream_login_pending, self.page,
                self.stream_login_service)

    # --- what the pages draw ------------------------------------------------

    def stream_view(self) -> dict[str, Any]:
        """What the hub row and the Streaming pages draw, with pending changes applied."""
        sett = self.stream_settings
        known = bool(sett is not None and sett.known)
        dsee = bool(sett.dsee) if known else False
        ov = self.writes.overrides() if self.writes is not None else {}
        if DSEE_FIELD in ov:
            dsee = bool(ov[DSEE_FIELD])
        quality: dict[str, str] = dict(sett.quality) if known else {}
        for key in list(quality):
            if quality_field(key) in ov:
                quality[key] = str(ov[quality_field(key)])
        info = self.stream_info or stream.StreamInfo()
        acct = self.stream_account
        return {
            "available": bool(self.stream_available),
            "running": info.present,
            "services": self.stream_services,
            "settings_known": known,
            "dsee": dsee,
            "dsee_active": bool(known and info.dsee_active),
            "account": acct if acct is not None and acct.known else None,
            "quality": quality,
            "sign_in": self.stream_sign_in_view("tidal"),
            "sign_in_qobuz": self.stream_sign_in_view("qobuz"),
        }

    def stream_login(self, service: str = "tidal") -> stream.LoginView | None:
        acct = self.stream_account
        a = acct.get(service) if acct is not None and acct.known else None
        return a.login if a is not None else None

    def stream_login_remaining(self) -> int | None:
        if self.stream_login_deadline is None:
            return None
        return max(0, math.ceil(self.stream_login_deadline - self.stream_clock()))

    def _mine(self, service: str) -> bool:
        """The sign-in screen's own flags (pending / note) belong to this service."""
        return self.stream_login_service == service

    def stream_sign_in_phase(self, service: str = "tidal") -> str:
        """A sign-in screen's state: one of SIGN_IN_PHASES."""
        if self._mine(service) and self.stream_login_note:
            return "unreachable" if self.stream_login_note == UNREACHABLE else "refused"
        if self._mine(service) and self.stream_login_pending:
            return "starting"
        login = self.stream_login(service)
        if login is None:
            return "idle"
        if service == "qobuz" and not login.active and not (self._mine(service) and self.stream_login_started):
            return "idle"          # an old result from before this visit: a fresh form
        if login.state == "waiting":
            left = self.stream_login_remaining()
            if not login.user_code:
                return "starting"
            return "expired" if left is not None and left <= 0 else "waiting"
        if login.state == "failed" and login.error == "expired":
            return "expired"
        return login.state

    def stream_sign_in_view(self, service: str = "tidal") -> dict[str, Any]:
        login = self.stream_login(service)
        phase = self.stream_sign_in_phase(service)
        return {
            "phase": phase,
            "user_code": login.user_code if (login is not None and phase == "waiting") else "",
            "uri": login.verification_uri if (login is not None and phase == "waiting") else "",
            "uri_complete": login.verification_uri_complete if (login is not None and phase == "waiting") else "",
            "remaining": self.stream_login_remaining() if phase == "waiting" else None,
            "error": login.error if (login is not None and phase == "failed") else "",
            "note": self.stream_login_note if self._mine(service) else "",
            "hint": self.stream_qobuz_hint if service == "qobuz" else "",
        }

    def stream_login_running(self, service: str = "tidal") -> bool:
        login = self.stream_login(service)
        return (self._mine(service) and self.stream_login_pending) or bool(login is not None and login.active)

    # --- DSEE and quality ---------------------------------------------------

    def toggle_stream_dsee(self) -> None:
        sett = self.stream_settings
        if sett is None or not sett.known or self.writes is None:
            return  # an older daemon (or none): the row is hidden
        want = not self.stream_view()["dsee"]
        sock = self.stream_sock
        got: list[stream.SettingsReport] = []

        def verb() -> dict:
            rep = stream.set_settings(dsee=want, sock=sock)
            got.append(rep)
            ok = rep.known and rep.dsee == want
            return {"ok": ok, "error": None if ok else rep.reason}

        def on_success() -> None:
            if got and got[-1].known:
                self.stream_settings = got[-1]

        self.writes.submit(DSEE_KEY, {DSEE_FIELD: want}, verb, DSEE_LABEL,
                           on_success=on_success, merge=False)

    def set_stream_quality(self, service: str, quality: str) -> bool:
        """Pick a service's streaming quality: drawn at once, reverted if the daemon refuses."""
        sett = self.stream_settings
        if (sett is None or not sett.known or self.writes is None or service not in SERVICE_NAMES
                or quality not in stream.QUALITY_KEYS or not sett.quality_of(service)):
            return False
        if self.stream_view()["quality"].get(service) == quality:
            return False
        sock = self.stream_sock
        got: list[stream.SettingsReport] = []

        def verb() -> dict:
            rep = stream.set_settings(quality={service: quality}, sock=sock)
            got.append(rep)
            ok = rep.known and rep.quality_of(service) == quality
            return {"ok": ok, "error": None if ok else rep.reason}

        def on_success() -> None:
            if got and got[-1].known:
                self.stream_settings = got[-1]

        self.writes.submit(f"stream-quality-{service}", {quality_field(service): quality}, verb,
                           f"{SERVICE_NAMES[service]} quality", on_success=on_success, merge=False)
        return True

    # --- sign in -------------------------------------------------------------

    def _account_supported(self) -> bool:
        return self.stream_account is not None and self.stream_account.known

    def start_stream_login(self, service: str = "tidal", *, retry: bool = False) -> bool:
        """TIDAL: open the code screen and start the device-code sign-in (or show the one
        already running). Qobuz: open its form (open_qobuz_sign_in)."""
        if service == "qobuz":
            return self.open_qobuz_sign_in()
        if service != "tidal" or not self._account_supported():
            return False
        login = self.stream_login(service)
        self.stream_login_service = service
        self.stream_login_note = ""
        if self.page != SIGN_IN_PAGE:
            self.push(SIGN_IN_PAGE)
        if login is not None and login.active and not retry:
            self._stream_tick_start()
            self.refresh_stream(account=True)
            return True
        if self.stream_login_pending:
            return True
        self.stream_login_started = True
        self._send_login(service, lambda sock: stream.login_start(service, sock=sock))
        self.stream_login_deadline = None
        return True

    def _send_login(self, service: str, call) -> None:  # noqa: ANN001
        """Run one login_start in a worker; its answer comes back on the main thread."""
        self.stream_login_pending = True
        sock = self.stream_sock
        pid = (self.stream_info or stream.StreamInfo()).pid

        def work() -> None:
            try:
                rep = call(sock)
            except Exception:  # noqa: BLE001
                rep = stream.AccountReport(reason=stream.REASON_DOWN)

            def deliver() -> bool:
                if self._mine(service):
                    self.stream_login_pending = False
                    if rep.known:
                        self._take_account(rep, pid=pid)
                    elif rep.reason == stream.REASON_UNSUPPORTED:
                        self.stream_login_note = rep.error or REFUSED_FALLBACK.format(name=SERVICE_NAMES[service])
                    else:
                        self.stream_login_note = UNREACHABLE
                elif rep.known:
                    self._take_account(rep, pid=pid)
                self._stream_changed()
                return False

            (self.idle_add or (lambda fn: fn()))(deliver)

        self.spawn(work)
        self._stream_tick_start()
        self._stream_changed()

    # Qobuz: e-mail + password form (on-screen keyboard, as the Wi-Fi password).

    def open_qobuz_sign_in(self) -> bool:
        if not self._account_supported():
            return False
        a = self.stream_account.get("qobuz")
        if a is not None and a.signed_in and a.error != "auth_expired":
            return False
        self.leave_stream_login()
        self.stream_login_service = "qobuz"
        self.push(QOBUZ_SIGN_IN_PAGE)
        if self.stream_login_running("qobuz"):
            self._stream_tick_start()
            return True
        self.qobuz_focus("email")
        return True

    def qobuz_focus(self, field: str) -> None:
        if self.page != QOBUZ_SIGN_IN_PAGE or self.stream_login_running("qobuz"):
            field = ""
        was = self.qobuz_field
        self.qobuz_field = field if field in ("email", "password") else ""
        if bool(was) != bool(self.qobuz_field):
            self._osk(bool(self.qobuz_field))

    def toggle_qobuz_show_password(self) -> None:
        self.qobuz_show_password = not self.qobuz_show_password

    def qobuz_key(self, name: str) -> str:
        """Typing on the Qobuz form (capstan-osk or a keyboard)."""
        if self.page != QOBUZ_SIGN_IN_PAGE or self.stream_login_running("qobuz"):
            return ""
        if name == "Escape":
            if self.qobuz_field:
                self.qobuz_focus("")
                return "redraw"
            return ""
        if name in ("Return", "KP_Enter"):
            if self.qobuz_field == "email":
                self.qobuz_focus("password")
            else:
                self.submit_qobuz_sign_in()
            return "redraw"
        field = self.qobuz_field or "email"
        if not self.qobuz_field:
            self.qobuz_focus(field)
        self.stream_qobuz_hint = ""
        if name == "BackSpace":
            if field == "email":
                self._qobuz_email = self._qobuz_email[:-1]
            else:
                self._qobuz_pw = self._qobuz_pw[:-1]
            return "redraw"
        if name in ("space", " "):
            name = " "
        if len(name) == 1 and name.isprintable():
            if field == "email":
                if name != " " and len(self._qobuz_email) < stream.MAX_EMAIL:
                    self._qobuz_email += name
            elif len(self._qobuz_pw) < MAX_PASSWORD:
                self._qobuz_pw += name
            return "redraw"
        return ""

    def submit_qobuz_sign_in(self) -> bool:
        """Hash the password, empty the field, then send e-mail + MD5 hex in a worker."""
        if (self.page != QOBUZ_SIGN_IN_PAGE or not self._account_supported()
                or self.stream_login_running("qobuz")):
            return False
        email = self._qobuz_email.strip()
        if not email or not self._qobuz_pw:
            self.stream_qobuz_hint = "enter your email and password"
            return False
        holder = [_md5_hex(self._qobuz_pw)]
        self.clear_stream_secrets()        # the field is empty before anything is sent
        self.stream_qobuz_hint = ""
        self.stream_login_note = ""
        self.stream_login_service = "qobuz"
        self.stream_login_started = True

        def call(sock):  # noqa: ANN001, ANN202
            digest = holder.pop() if holder else ""
            try:
                return stream.login_start_qobuz(email, digest, sock=sock)
            finally:
                del digest

        self._send_login("qobuz", call)
        return True

    def clear_stream_secrets(self) -> None:
        """Drop the Qobuz password reference and hide the keyboard."""
        self._qobuz_pw = ""
        self.qobuz_show_password = False
        if self.qobuz_field:
            self.qobuz_field = ""
            self._osk(False)

    # Both services.

    def cancel_stream_login(self, service: str = "") -> None:
        """Cancel on a sign-in screen: back to Streaming at once; the daemon is told in a worker."""
        service = service or sign_in_service(self.page) or self.stream_login_service or "tidal"
        running = self.stream_login_running(service)
        self.leave_stream_login()
        while self.page.startswith(STREAM_PAGE + "/") and self.go_back():
            pass
        if not running:
            return
        sock = self.stream_sock
        pid = (self.stream_info or stream.StreamInfo()).pid

        def work() -> None:
            try:
                rep = stream.login_cancel(service, sock=sock)
            except Exception:  # noqa: BLE001
                rep = stream.AccountReport(reason=stream.REASON_DOWN)

            def deliver() -> bool:
                if rep.known:
                    self._take_account(rep, pid=pid)
                    self._stream_changed()
                return False

            (self.idle_add or (lambda fn: fn()))(deliver)

        self.spawn(work)

    def leave_stream_login(self) -> None:
        """Leaving a sign-in screen: forget its note, the form and any secret. A running
        login keeps running in the daemon (the row says so; Sign in shows it again)."""
        self.stream_login_note = ""
        self.stream_login_started = False
        self._qobuz_email = ""
        self.stream_qobuz_hint = ""
        self.clear_stream_secrets()

    def _follow_login(self) -> None:
        """After a new account answer: the countdown's deadline, the tick, and back to
        Streaming once signed in."""
        login = self.stream_login("tidal")
        if login is not None and login.state == "waiting" and login.expires_in is not None:
            self.stream_login_deadline = self.stream_clock() + float(login.expires_in)
        elif login is None or login.state != "waiting":
            self.stream_login_deadline = None
        service = sign_in_service(self.page)
        if service:
            mine = self.stream_login(service)
            if (not (self._mine(service) and self.stream_login_pending) and mine is not None
                    and mine.state == "signed_in"
                    and (service == "tidal" or (self._mine(service) and self.stream_login_started))):
                self.leave_stream_login()
                while self.page.startswith(STREAM_PAGE + "/") and self.go_back():
                    pass
        if any(self.stream_login_running(k) for k in SIGN_IN_PAGES):
            self._stream_tick_start()

    def _stream_tick_start(self) -> None:
        if self._stream_ticking or self.stream_timeout_add is None:
            return
        self._stream_ticking = True
        self._stream_tick_n = 0
        self.stream_timeout_add(TICK_MS, self._stream_tick)

    def _stream_tick(self) -> bool:
        """1 s while a sign-in screen shows a running login: redraw, then stream.json."""
        service = sign_in_service(self.page)
        if not (self.visible and service and self.stream_login_running(service)):
            self._stream_ticking = False
            return False
        self._stream_tick_n += 1
        self._stream_changed()
        self.refresh_stream(account=self._stream_tick_n % TICK_ACCOUNT_EVERY == 0)
        return True

    # --- sign out -------------------------------------------------------------

    def open_stream_sign_out(self, service: str) -> bool:
        a = self.stream_account.get(service) if self._account_supported() else None
        if a is None or (not a.signed_in and a.error != "auth_expired"):
            return False
        self.push(sign_out_page(service))
        return True

    def confirm_stream_sign_out(self, service: str) -> None:
        """Sign out on this player: the daemon stops that service and removes its session."""
        if service not in SERVICE_NAMES or not self._account_supported() or self._stream_signing_out:
            return
        self._stream_signing_out = True
        sock = self.stream_sock
        pid = (self.stream_info or stream.StreamInfo()).pid

        def work() -> None:
            try:
                rep = stream.logout(service, sock=sock)
            except Exception:  # noqa: BLE001
                rep = stream.AccountReport(reason=stream.REASON_DOWN)

            def deliver() -> bool:
                self._stream_signing_out = False
                a = rep.get(service) if rep.known else None
                if a is not None and not a.signed_in:
                    self._take_account(rep, pid=pid)
                    while self.page.startswith(STREAM_PAGE + "/") and self.go_back():
                        pass
                elif self.writes is not None:
                    self.writes._set_note(f"could not sign out of {SERVICE_NAMES[service]}")  # noqa: SLF001
                self._stream_changed()
                return False

            (self.idle_add or (lambda fn: fn()))(deliver)

        self.spawn(work)
        self._stream_changed()


UNREACHABLE = "could not reach streaming. Try again."
REFUSED_FALLBACK = "{name} sign-in is not available on this player"


def _md5_hex(password: str) -> str:
    """What Qobuz's login takes: the MD5 hex of the password (UTF-8)."""
    import hashlib

    return hashlib.md5(password.encode("utf-8"), usedforsecurity=False).hexdigest()
