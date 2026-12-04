"""capstan-stream for the Streaming page: one JSON line each way on stream.sock.

Worker threads only, never on a tap or a draw: every call has one deadline for
the whole exchange (connect + send + reply) and returns a report, never raises.

What is read:
  * stream.json in capstan-stream's runtime directory ($XDG_RUNTIME_DIR/capstan-stream,
    CAPSTAN_STREAM_RUN_DIR / CAPSTAN_STREAM_STATUS): pid, settings_rev, services_rev,
    account_rev, dsee_active and active. Nothing else of it is kept.
  * {"cmd": "services"}: per service signed_in / offline and a fixed error code.
  * {"cmd": "get_settings"} / {"cmd": "set_settings", "dsee": bool} (capstan-stream
    >= 0.8.0-3). An older daemon answers {"ok": false, ...}: the settings are then
    unknown and the page hides the DSEE row. 0.8.0-4 adds "quality" per service
    (hi_res / cd / lossy); without it the quality rows stay hidden.
  * Accounts (capstan-stream >= 0.8.0-4): {"cmd": "account"}, "login_start" (TIDAL
    device code; Qobuz e-mail + password_md5), "login_cancel" and "logout". An older daemon answers
    {"ok": false}: the page keeps the services-only rows. Only the documented
    fields are kept, each checked and length-capped.

Never opened, listed or stat'ed: the sign-in directory of capstan-stream (its
sessions and app keys). Replies are never logged or printed.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from capstan_ui import config as _config

SERVICES = (("tidal", "TIDAL"), ("qobuz", "Qobuz"))
# The daemon's fixed service error codes; anything else is ignored.
ERROR_CODES = ("auth_expired", "network", "unavailable", "config")

READ_TIMEOUT_S = 0.25     # services / get_settings / account: the daemon answers in well under 10 ms
WRITE_TIMEOUT_S = 1.0     # set_settings saves a small file before it answers
ACCOUNT_TIMEOUT_S = 2.0   # login_start / login_cancel / logout (logout may stop playback first)

QUALITIES = (("hi_res", "Hi-Res"), ("cd", "CD"), ("lossy", "Lossy"))
QUALITY_KEYS = tuple(k for k, _ in QUALITIES)
LOGIN_STATES = ("starting", "waiting", "signing_in", "signed_in", "failed", "cancelled")
LOGIN_ACTIVE = ("starting", "waiting", "signing_in")
LOGIN_ERRORS = ("expired", "denied", "auth", "network", "unavailable", "config")
MAX_REPLY = 16 * 1024

# Report reasons. Only REASON_OK means the daemon answered the call.
REASON_OK = "ok"
REASON_DOWN = "down"                # no socket / refused: not running
REASON_TIMEOUT = "timeout"
REASON_UNSUPPORTED = "unsupported"  # {"ok": false}: an older daemon (or a refused change)
REASON_BAD_REPLY = "bad_reply"
REASON_PENDING = "pending"


def run_dir() -> Path:
    raw = _config.get("CAPSTAN_STREAM_RUN_DIR")
    if raw:
        return Path(raw).expanduser()
    xdg = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(xdg) / "capstan-stream"


def socket_path() -> Path:
    raw = _config.get("CAPSTAN_STREAM_SOCK")
    return Path(raw).expanduser() if raw else run_dir() / "stream.sock"


def status_path() -> Path:
    raw = _config.get("CAPSTAN_STREAM_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / "stream.json"


def installed() -> bool:
    """capstan-stream is on this player (its binary is on PATH)."""
    return shutil.which("capstan-stream") is not None


def exchange(request: dict[str, Any], *, sock: str | os.PathLike | None = None,
             timeout: float = READ_TIMEOUT_S) -> tuple[str, Any]:
    """Send one request line, read one reply line: (reason, parsed reply or None)."""
    path = Path(sock) if sock is not None else socket_path()
    deadline = time.monotonic() + max(0.01, float(timeout))
    payload = (json.dumps(request, separators=(",", ":")) + "\n").encode("utf-8")
    buf = b""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(max(0.01, deadline - time.monotonic()))
            s.connect(str(path))
            s.sendall(payload)
            while b"\n" not in buf:
                left = deadline - time.monotonic()
                if left <= 0:
                    return REASON_TIMEOUT, None
                s.settimeout(left)
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > MAX_REPLY:
                    return REASON_BAD_REPLY, None
    except TimeoutError:
        return REASON_TIMEOUT, None
    except OSError:
        return REASON_DOWN, None
    if b"\n" not in buf:
        return (REASON_BAD_REPLY if buf else REASON_DOWN), None
    try:
        return REASON_OK, json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return REASON_BAD_REPLY, None


# --- settings ----------------------------------------------------------------

@dataclass(frozen=True)
class SettingsReport:
    """capstan-stream's own settings. known: the daemon answered get/set_settings."""
    known: bool = False
    dsee: bool = False
    rev: int = 0
    reason: str = REASON_PENDING
    # ((service, quality), ...) from 0.8.0-4; () from an older daemon (no quality rows).
    quality: tuple[tuple[str, str], ...] = ()

    def quality_of(self, service: str) -> str:
        return dict(self.quality).get(service, "")


def parse_settings_reply(data: Any) -> SettingsReport:
    if not isinstance(data, dict):
        return SettingsReport(reason=REASON_BAD_REPLY)
    if data.get("ok") is not True:
        # Older daemon: {"ok": false, "error": "invalid request: unknown variant ..."};
        # a refused set_settings looks the same and changes nothing.
        return SettingsReport(reason=REASON_UNSUPPORTED)
    block = data.get("settings")
    if not isinstance(block, dict) or not isinstance(block.get("dsee"), bool):
        return SettingsReport(reason=REASON_BAD_REPLY)
    rev = data.get("settings_rev")
    rev = rev if isinstance(rev, int) and not isinstance(rev, bool) else 0
    q = block.get("quality")
    quality: tuple[tuple[str, str], ...] = ()
    if isinstance(q, dict):
        quality = tuple((key, q[key]) for key, _ in SERVICES if q.get(key) in QUALITY_KEYS)
    return SettingsReport(known=True, dsee=bool(block["dsee"]), rev=rev, reason=REASON_OK, quality=quality)


def get_settings(*, sock: str | os.PathLike | None = None, timeout: float = READ_TIMEOUT_S) -> SettingsReport:
    reason, data = exchange({"cmd": "get_settings"}, sock=sock, timeout=timeout)
    return parse_settings_reply(data) if reason == REASON_OK else SettingsReport(reason=reason)


def set_settings(*, dsee: bool | None = None, quality: dict[str, str] | None = None,
                 sock: str | os.PathLike | None = None, timeout: float = WRITE_TIMEOUT_S) -> SettingsReport:
    """Change any subset: dsee, and/or quality for some services ({"tidal": "cd"})."""
    req: dict[str, Any] = {"cmd": "set_settings"}
    if dsee is not None:
        req["dsee"] = bool(dsee)
    if quality:
        req["quality"] = {k: v for k, v in quality.items() if k in dict(SERVICES) and v in QUALITY_KEYS}
    reason, data = exchange(req, sock=sock, timeout=timeout)
    return parse_settings_reply(data) if reason == REASON_OK else SettingsReport(reason=reason)


# --- services ----------------------------------------------------------------

@dataclass(frozen=True)
class ServiceState:
    signed_in: bool = False
    offline: bool = False
    error: str = ""          # one of ERROR_CODES or ""


@dataclass(frozen=True)
class ServicesReport:
    known: bool = False
    services: tuple[tuple[str, ServiceState], ...] = ()
    reason: str = REASON_PENDING

    def get(self, key: str) -> ServiceState | None:
        return dict(self.services).get(key)

    @property
    def signed_in(self) -> tuple[str, ...]:
        return tuple(k for k, s in self.services if s.signed_in)


def parse_services_reply(data: Any) -> ServicesReport:
    """Only the documented booleans and fixed codes are kept; nothing else of the reply."""
    if not isinstance(data, dict):
        return ServicesReport(reason=REASON_BAD_REPLY)
    if data.get("ok") is not True:
        return ServicesReport(reason=REASON_UNSUPPORTED)
    block = data.get("services")
    if not isinstance(block, dict):
        return ServicesReport(reason=REASON_BAD_REPLY)
    out = []
    for key, _name in SERVICES:
        entry = block.get(key)
        if not isinstance(entry, dict):
            continue
        err = entry.get("error")
        out.append((key, ServiceState(
            signed_in=entry.get("signed_in") is True,
            offline=entry.get("offline") is True,
            error=err if err in ERROR_CODES else "",
        )))
    return ServicesReport(known=True, services=tuple(out), reason=REASON_OK)


def query_services(*, sock: str | os.PathLike | None = None, timeout: float = READ_TIMEOUT_S) -> ServicesReport:
    reason, data = exchange({"cmd": "services"}, sock=sock, timeout=timeout)
    return parse_services_reply(data) if reason == REASON_OK else ServicesReport(reason=reason)


# --- accounts (0.8.0-4) -------------------------------------------------------

_CTRL = dict.fromkeys(range(32)) | {127: None}


def _text(v: Any, cap: int) -> str:
    """A display string from the daemon: control characters dropped, length capped."""
    if not isinstance(v, str):
        return ""
    return v.translate(_CTRL).strip()[:cap]


def _code(v: Any) -> str:
    """A device code as typed on the phone: letters, digits and dashes only."""
    t = _text(v, 16)
    return t if t and all(ch.isalnum() or ch == "-" for ch in t) else ""


def _uri(v: Any) -> str:
    t = _text(v, 200)
    return t if t and " " not in t else ""


@dataclass(frozen=True)
class LoginView:
    """One service's current or last in-app sign-in, as account reports it."""
    state: str = ""              # one of LOGIN_STATES
    user_code: str = ""
    verification_uri: str = ""
    verification_uri_complete: str = ""
    expires_in: int | None = None
    error: str = ""              # one of LOGIN_ERRORS or ""

    @property
    def active(self) -> bool:
        return self.state in LOGIN_ACTIVE

    def __repr__(self) -> str:   # never the code in a traceback or a test failure
        return f"LoginView(state={self.state!r}, error={self.error!r}, code={'set' if self.user_code else 'none'})"


@dataclass(frozen=True)
class AccountState:
    signed_in: bool = False
    offline: bool = False
    error: str = ""              # one of ERROR_CODES or ""
    display_name: str = ""
    login: LoginView | None = None

    def __repr__(self) -> str:   # never the name (often an e-mail) in a log line
        return (f"AccountState(signed_in={self.signed_in}, offline={self.offline}, error={self.error!r}, "
                f"name={'set' if self.display_name else 'none'}, login={self.login!r})")


@dataclass(frozen=True)
class AccountReport:
    known: bool = False
    accounts: tuple[tuple[str, AccountState], ...] = ()
    services_rev: int = 0
    account_rev: int = 0
    reason: str = REASON_PENDING
    error: str = ""              # the daemon's reason for an ok:false answer (login_start)

    def get(self, key: str) -> AccountState | None:
        return dict(self.accounts).get(key)

    def services(self) -> ServicesReport:
        """The same sign-in state as the services call answers."""
        if not self.known:
            return ServicesReport(reason=self.reason)
        return ServicesReport(known=True, reason=REASON_OK, services=tuple(
            (k, ServiceState(signed_in=a.signed_in, offline=a.offline, error=a.error)) for k, a in self.accounts))


def _parse_login(v: Any) -> LoginView | None:
    if not isinstance(v, dict) or v.get("state") not in LOGIN_STATES:
        return None
    state = v["state"]
    waiting = state == "waiting"
    exp = v.get("expires_in")
    return LoginView(
        state=state,
        user_code=_code(v.get("user_code")) if waiting else "",
        verification_uri=_uri(v.get("verification_uri")) if waiting else "",
        verification_uri_complete=_uri(v.get("verification_uri_complete")) if waiting else "",
        expires_in=max(0, exp) if waiting and isinstance(exp, int) and not isinstance(exp, bool) else None,
        error=v.get("error") if v.get("error") in LOGIN_ERRORS else "",
    )


def reason_text(v: Any) -> str:
    """The daemon's ok:false reason as a sentence for the screen: no service prefix,
    no shell quoting, capped. The daemon never puts tokens or upstream text there."""
    t = _text(v, 240).replace("`", "")
    for key, _name in SERVICES:
        if t.lower().startswith(key + ":"):
            t = t[len(key) + 1:].strip()
    return t[:1].upper() + t[1:] if t else ""


def parse_account_reply(data: Any) -> AccountReport:
    if not isinstance(data, dict):
        return AccountReport(reason=REASON_BAD_REPLY)
    if data.get("ok") is not True:
        return AccountReport(reason=REASON_UNSUPPORTED, error=reason_text(data.get("error")))
    block = data.get("accounts")
    if not isinstance(block, dict):
        return AccountReport(reason=REASON_BAD_REPLY)
    out = []
    for key, _name in SERVICES:
        e = block.get(key)
        if not isinstance(e, dict):
            continue
        err = e.get("error")
        signed = e.get("signed_in") is True
        out.append((key, AccountState(
            signed_in=signed,
            offline=e.get("offline") is True,
            error=err if err in ERROR_CODES else "",
            display_name=_text(e.get("display_name"), 120) if signed else "",
            login=_parse_login(e.get("login")),
        )))
    return AccountReport(known=True, accounts=tuple(out), reason=REASON_OK,
                         services_rev=_int(data.get("services_rev")), account_rev=_int(data.get("account_rev")))


def _account_call(req: dict[str, Any], sock: str | os.PathLike | None, timeout: float) -> AccountReport:
    reason, data = exchange(req, sock=sock, timeout=timeout)
    return parse_account_reply(data) if reason == REASON_OK else AccountReport(reason=reason)


def query_account(*, sock: str | os.PathLike | None = None, timeout: float = READ_TIMEOUT_S) -> AccountReport:
    return _account_call({"cmd": "account"}, sock, timeout)


def login_start(service: str, *, sock: str | os.PathLike | None = None,
                timeout: float = ACCOUNT_TIMEOUT_S) -> AccountReport:
    """TIDAL device-code sign-in. Qobuz has its own call (login_start_qobuz)."""
    if service != "tidal":
        return AccountReport(reason=REASON_UNSUPPORTED)
    return _account_call({"cmd": "login_start", "service": service}, sock, timeout)


MAX_EMAIL = 254


def is_md5_hex(v: Any) -> bool:
    return isinstance(v, str) and len(v) == 32 and all(c in "0123456789abcdef" for c in v)


def login_start_qobuz(email: str, password_md5: str, *, sock: str | os.PathLike | None = None,
                      timeout: float = ACCOUNT_TIMEOUT_S) -> AccountReport:
    """Qobuz sign-in: the e-mail and the MD5 hex of the password (what Qobuz's login
    takes; the daemon refuses a plain password field). Neither is kept or logged here."""
    email = email.strip() if isinstance(email, str) else ""
    if not email or len(email) > MAX_EMAIL or not is_md5_hex(password_md5):
        return AccountReport(reason=REASON_UNSUPPORTED)
    return _account_call({"cmd": "login_start", "service": "qobuz", "email": email,
                          "password_md5": password_md5}, sock, timeout)


def login_cancel(service: str, *, sock: str | os.PathLike | None = None,
                 timeout: float = ACCOUNT_TIMEOUT_S) -> AccountReport:
    return _account_call({"cmd": "login_cancel", "service": service}, sock, timeout)


def logout(service: str, *, sock: str | os.PathLike | None = None,
           timeout: float = ACCOUNT_TIMEOUT_S) -> AccountReport:
    """Sign out on this player (the daemon removes the session and its cached name)."""
    return _account_call({"cmd": "logout", "service": service}, sock, timeout)


# --- stream.json -------------------------------------------------------------

@dataclass(frozen=True)
class StreamInfo:
    """The few stream.json fields the page uses."""
    present: bool = False
    pid: int = 0
    active: bool = False
    services_rev: int = 0
    settings_rev: int = 0
    dsee_active: bool = False
    account_rev: int = 0


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_status(path: str | os.PathLike | None = None) -> StreamInfo:
    p = Path(path) if path is not None else status_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return StreamInfo()
    if not isinstance(raw, dict):
        return StreamInfo()
    pid = _int(raw.get("pid"))
    live = _pid_alive(pid) if pid else True   # pre-0.8 daemons wrote no pid
    return StreamInfo(
        present=live,
        pid=pid,
        active=live and raw.get("active") is True,
        services_rev=_int(raw.get("services_rev")),
        settings_rev=_int(raw.get("settings_rev")),
        dsee_active=live and raw.get("active") is True and raw.get("dsee_active") is True,
        account_rev=_int(raw.get("account_rev")),
    )
