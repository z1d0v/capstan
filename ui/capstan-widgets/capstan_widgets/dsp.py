"""Adapter for `capstan-sys dsp` verbs.

The host stores choices in sound.json; this module is the only place that
talks to capstan-sys for DSP. When the binary is missing the calls are a
no-op and the UI still works: status reports every known capability.
Tests inject a runner — they never exec capstan-sys. Never write ALSA
controls or /proc from here.

The DSP chain order is replaygain, eq, phase, normalizer, dsee, limiter.
Volume leveling uses `dsp replaygain off|auto` only; the UI never sends
preamp or fallback (those restart MPD and refuse with exit 3 while
playing). The normalizer verb is `off|on` — the UI never sends gentle.
"""
from __future__ import annotations

import errno
import json
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping
from capstan_ui import config as _config

PHASE_TYPES = ("a", "b", "c")
PHASE_LEVELS = ("low", "normal", "high")
PHASE_PRESETS = ("off",) + tuple(f"{t}-{lv}" for t in PHASE_TYPES for lv in PHASE_LEVELS)
REPLAYGAIN_MODES = ("off", "track", "album", "auto")
# Volume leveling in the UI is a plain on/off; on maps to MPD auto.
REPLAYGAIN_VERBS = ("off", "auto")
PREAMP_MIN, PREAMP_MAX = -15.0, 15.0
EQ_BANDS_HZ = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_DB_MIN, EQ_DB_MAX = -10.0, 10.0
# Verb and status values. "on" is the only mode the UI sends; "gentle" is
# accepted by the backend and migrated to on.
NORMALIZER_MODES = ("off", "on", "gentle")
DSP_BIN = "capstan-sys"
BUSY_EXIT = 3
UNAVAILABLE_EXIT = 4
STATUS_TIMEOUT = 2.0
APPLY_TIMEOUT = 15.0
DSP_SOCK_TIMEOUT = 120.0
DSP_REQUEST_MAX = 8192
# ReplayGain is always present (MPD). These are the optional DSP capabilities.
# remaster / dsd_remaster is not listed: there is no backend yet, so the
# remaster DSD row stays visible but disabled until status advertises it.
DEFAULT_CAPABILITIES = (
    "phase",
    "normalizer",
    "normalizer.gentle",
    "eq",
    "eq.am2",
    "limiter",
    "dsee",
)

Runner = Callable[[list[str]], tuple[int, str, str]]


@dataclass
class DspResult:
    """Outcome of a capstan-sys dsp verb. Truthy only on success."""

    ok: bool = False
    busy: bool = False
    missing: bool = False
    unavailable: Any = None
    code: int = 0
    data: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def __bool__(self) -> bool:
        return bool(self.ok) and not self.busy


def clamp_preamp(value: Any, default: float = 0.0) -> float:
    """Clamp a preamp/fallback value to -15..+15 in 0.5 dB steps."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    n = max(PREAMP_MIN, min(PREAMP_MAX, n))
    return round(n * 2) / 2


def clamp_eq_db(value: Any, default: float = 0.0) -> float:
    """Clamp an EQ gain to -10..+10 in 0.5 dB steps."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    n = max(EQ_DB_MIN, min(EQ_DB_MAX, n))
    return round(n * 2) / 2


def normalizer_mode(state: Mapping[str, Any] | None) -> str:
    """Map sound.json `{enabled, mode}` to a verb (off|on).

    Leftover stored "gentle" migrates to on. The UI never sends gentle.
    """
    if not state:
        return "off"
    raw = state.get("normalizer") if "normalizer" in state else state
    if not isinstance(raw, Mapping):
        return "off"
    if not raw.get("enabled"):
        return "off"
    return "on"


def normalizer_from_mode(mode: str, last: str = "normal") -> dict[str, Any]:
    """Map a status/verb mode onto `{enabled, mode}`.

    The UI is a plain on/off; any non-off verb, including leftover
    "gentle", becomes standard on.
    """
    if mode in ("on", "gentle", "normal"):
        return {"enabled": True, "mode": "normal"}
    return {"enabled": False, "mode": "normal"}


def _default_runner(argv: list[str], timeout: float = STATUS_TIMEOUT) -> tuple[int, str, str]:
    import shutil  # first sound-page call only (startup 2026-11-23)

    if not shutil.which(argv[0]):
        return 127, "", "missing"
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _run(args: list[str], runner: Runner | None = None, *, timeout: float = STATUS_TIMEOUT) -> tuple[int, str, str]:
    argv = [DSP_BIN, "dsp", *args]
    if runner is not None:
        return runner(argv)
    return _default_runner(argv, timeout=timeout)


def _payload(out: str, err: str) -> dict[str, Any]:
    for text in (out, err):
        text = (text or "").strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return {}


def interpret_dsp_exit(code: int, out: str = "", err: str = "") -> DspResult:
    """Map a capstan-sys exit status onto a DspResult.

    0 = applied; 3 = busy (keep the previous state); 4 = plugin missing
    (disable that row); 127 = binary missing (no-op).
    """
    payload = _payload(out, err)
    err_text = str(payload.get("error") or "")
    if code == 0:
        return DspResult(ok=True, code=0, data=payload, error=err_text)
    if code == 127:
        return DspResult(missing=True, code=code, data=payload, error=err_text)
    if code == BUSY_EXIT or payload.get("busy") or payload.get("exit") == BUSY_EXIT:
        return DspResult(busy=True, code=BUSY_EXIT, data=payload, error=err_text)
    if code == UNAVAILABLE_EXIT or payload.get("exit") == UNAVAILABLE_EXIT:
        cap = payload.get("unavailable")
        if not cap or cap is True:
            cap = True
        else:
            cap = str(cap)
        return DspResult(unavailable=cap, code=UNAVAILABLE_EXIT, data=payload, error=err_text)
    return DspResult(ok=False, code=code, data=payload, error=err_text)


def _empty_status(*, unavailable: bool, capabilities: tuple[str, ...] | list[str]) -> dict[str, Any]:
    return {
        "unavailable": unavailable,
        "bitperfect": True,
        "replaygain": {"mode": "off", "preamp": 0.0, "fallback": 0.0, "limit": True},
        "eq": {"enabled": False, "preset": "flat"},
        "phase": {"preset": "off"},
        "normalizer": {"mode": "off"},
        "dsee": {"enabled": False, "active": False},
        "capabilities": list(capabilities),
        "output": None,
    }


def default_dsp_status() -> dict[str, Any]:
    """Status the no-op adapter reports when capstan-sys is missing."""
    return _empty_status(unavailable=False, capabilities=DEFAULT_CAPABILITIES)


def unavailable_dsp_status() -> dict[str, Any]:
    return _empty_status(unavailable=True, capabilities=())


def parse_dsp_status(raw: Any) -> dict[str, Any] | None:
    """Parse `dsp status` JSON.

    Shape: {bitperfect, replaygain:{mode, preamp, fallback, limit},
    eq:{enabled, preset, bands?}, phase:{preset},
    normalizer:{mode} (or {preset}, as capstan-sys currently emits),
    dsee:{enabled, active}, capabilities:[...], output}. `{unavailable}`
    (or a truthy unavailable field) means every optional DSP feature is
    hidden. Unknown payloads return None.
    """
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, Mapping):
        return None
    if raw.get("unavailable"):
        return unavailable_dsp_status()
    rg = raw.get("replaygain") if isinstance(raw.get("replaygain"), Mapping) else {}
    eq = raw.get("eq") if isinstance(raw.get("eq"), Mapping) else {}
    phase = raw.get("phase") if isinstance(raw.get("phase"), Mapping) else {}
    norm = raw.get("normalizer") if isinstance(raw.get("normalizer"), Mapping) else {}
    dsee = raw.get("dsee") if isinstance(raw.get("dsee"), Mapping) else {}
    mode = str(rg.get("mode") or "off")
    if mode not in REPLAYGAIN_MODES:
        mode = "off"
    preset = str(phase.get("preset") or "off")
    if preset not in PHASE_PRESETS:
        preset = "off"
    # capstan-sys status currently uses {preset}; the UI contract is {mode}.
    n_mode = str(norm.get("mode") or norm.get("preset") or "off")
    if n_mode not in NORMALIZER_MODES:
        n_mode = "off"
    eq_preset = str(eq.get("preset") or "flat")
    caps = raw.get("capabilities")
    if isinstance(caps, list):
        capabilities = [str(c) for c in caps]
    else:
        capabilities = list(DEFAULT_CAPABILITIES)
    parsed: dict[str, Any] = {
        "unavailable": False,
        "bitperfect": bool(raw.get("bitperfect")),
        "replaygain": {
            "mode": mode,
            "preamp": clamp_preamp(rg.get("preamp", 0)),
            "fallback": clamp_preamp(rg.get("fallback", 0)),
            "limit": bool(rg.get("limit", True)),
        },
        "eq": {"enabled": bool(eq.get("enabled")), "preset": eq_preset},
        "phase": {"preset": preset},
        "normalizer": {"mode": n_mode},
        "dsee": {
            "enabled": bool(dsee.get("enabled")),
            "active": bool(dsee.get("active")),
        },
        "capabilities": capabilities,
        "output": raw.get("output"),
    }
    if isinstance(eq.get("bands"), list):
        parsed["eq"]["bands"] = [clamp_eq_db(v) for v in eq["bands"]]
    vinyl = raw.get("vinyl")
    if isinstance(vinyl, Mapping):
        typ = vinyl.get("type")
        pref = vinyl.get("preferred_type")
        parsed["vinyl"] = {
            "type": typ,
            "preferred_type": pref,
            "available": bool(vinyl.get("available")),
        }
    peq = raw.get("peq")
    if isinstance(peq, Mapping):
        from capstan_widgets.soundspec import clamp_peq_preamp

        bands = peq.get("bands")
        parsed["peq"] = {
            "enabled": bool(peq.get("enabled")),
            "preamp_db": clamp_peq_preamp(peq.get("preamp_db", 0.0)),
            "bands": list(bands) if isinstance(bands, list) else [],
            "name": str(peq.get("name") or ""),
        }
    cf = raw.get("crossfeed")
    if isinstance(cf, Mapping):
        from capstan_widgets.soundspec import parse_crossfeed

        parsed["crossfeed"] = {
            "mode": parse_crossfeed(cf.get("mode") or cf.get("preset") or "off"),
        }
    elif isinstance(cf, str):
        from capstan_widgets.soundspec import parse_crossfeed

        parsed["crossfeed"] = {"mode": parse_crossfeed(cf)}
    return parsed


def dsp_status(runner: Runner | None = None) -> dict[str, Any]:
    """Read `dsp status`. Missing binary → all capabilities; exit 4 → unavailable."""
    code, out, _err = _run(["status"], runner=runner, timeout=STATUS_TIMEOUT)
    if code == UNAVAILABLE_EXIT:
        return unavailable_dsp_status()
    if code == 127:
        return default_dsp_status()
    parsed = parse_dsp_status(out)
    if parsed is not None:
        return parsed
    if code != 0:
        return unavailable_dsp_status() if code == UNAVAILABLE_EXIT else default_dsp_status()
    return default_dsp_status()


def dsp_phase(preset: str, runner: Runner | None = None) -> DspResult:
    if preset not in PHASE_PRESETS:
        return DspResult(ok=False)
    code, out, err = _run(["phase", preset], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_replaygain(mode: str, runner: Runner | None = None) -> DspResult:
    if mode not in REPLAYGAIN_MODES:
        return DspResult(ok=False)
    code, out, err = _run(["replaygain", mode], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_replaygain_preamp(
    db: float,
    runner: Runner | None = None,
    *,
    playing: bool = False,
) -> DspResult:
    """Set the ReplayGain preamp. The UI never calls this (it restarts MPD)."""
    if playing:
        return DspResult(ok=False, busy=True, code=BUSY_EXIT)
    value = clamp_preamp(db)
    code, out, err = _run(["replaygain", "preamp", f"{value:g}"], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_normalizer(mode: str, runner: Runner | None = None) -> DspResult:
    if mode not in NORMALIZER_MODES:
        return DspResult(ok=False)
    code, out, err = _run(["normalizer", mode], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_dsee(enabled: bool, runner: Runner | None = None) -> DspResult:
    code, out, err = _run(["dsee", "on" if enabled else "off"], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_eq(enabled: bool, runner: Runner | None = None) -> DspResult:
    code, out, err = _run(["eq", "on" if enabled else "off"], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_eq_bands(gains: list[Any], runner: Runner | None = None) -> DspResult:
    if not isinstance(gains, (list, tuple)) or len(gains) != len(EQ_BANDS_HZ):
        return DspResult(ok=False)
    values = [f"{clamp_eq_db(v):g}" for v in gains]
    code, out, err = _run(["eq", "bands", *values], runner=runner, timeout=APPLY_TIMEOUT)
    return interpret_dsp_exit(code, out, err)


def dsp_eq_band(band: Any, db: Any, runner: Runner | None = None) -> DspResult:
    """Single-band verb (`dsp eq band B DB`). Prefer dsp_eq_bands for presets."""
    code, out, err = _run(
        ["eq", "band", str(band), f"{clamp_eq_db(db):g}"],
        runner=runner,
        timeout=APPLY_TIMEOUT,
    )
    return interpret_dsp_exit(code, out, err)


def _eq_gains(state: Mapping[str, Any]) -> list[float]:
    from capstan_widgets.soundspec import EQ_BUILTIN, clean_bands, preset_bands

    stored = clean_bands(state.get("eq_bands"))
    if stored:
        return stored
    name = str(state.get("eq") or "off")
    if name in ("", "off"):
        return list(EQ_BUILTIN["flat"])
    return preset_bands(state, name)


def apply_sound_dsp(
    state: Mapping[str, Any] | None,
    runner: Runner | None = None,
    *,
    playing: bool = False,  # kept for callers; preamp is never sent.
    vinyl_cmd: object | None = None,
) -> DspResult:
    """Push sound.json choices through capstan-sys in chain order.

    Order: replaygain off|auto, eq on|off (and eq bands when on), phase,
    normalizer off|on, dsee on|off. Never sends replaygain preamp/fallback
    or normalizer gentle. Missing binary is a no-op (falsy, missing=True).
    Exit 3 (busy) aborts and is reported so the caller can keep the
    previous state. Exit 4 (unavailable) records the capability so the
    row can be disabled.
    """
    if not state:
        return DspResult(ok=False)
    result = DspResult(ok=True)
    unavailable: list[str] = []

    def take(res: DspResult) -> bool:
        """Fold one verb result in. True means abort the rest of the chain."""
        nonlocal result
        if res.missing:
            result = res
            return True
        if res.busy:
            result = res
            return True
        if res.unavailable:
            cap = res.unavailable
            if isinstance(cap, str) and cap:
                unavailable.append(cap)
            result = DspResult(
                ok=False,
                unavailable=list(unavailable) if unavailable else cap,
                code=res.code,
            )
            return False
        if not res.ok:
            result = DspResult(ok=False, code=res.code, unavailable=result.unavailable)
            return False
        return False

    del playing  # preamp/fallback are never sent, even while stopped.
    mode = str(state.get("replaygain") or "off")
    rg = "off" if mode in ("", "off") else "auto"
    if take(dsp_replaygain(rg, runner=runner)):
        return result

    eq = state.get("eq") or "off"
    enabled = eq not in ("", "off", False, None)
    if take(dsp_eq(bool(enabled), runner=runner)):
        return result
    if enabled:
        if take(dsp_eq_bands(_eq_gains(state), runner=runner)):
            return result

    phase = str(state.get("dcpl") or "off")
    if phase not in PHASE_PRESETS:
        from capstan_widgets.soundspec import migrate_dcpl

        phase = migrate_dcpl(phase)
    if phase not in PHASE_PRESETS:
        phase = "off"
    if take(dsp_phase(phase, runner=runner)):
        return result

    nmode = normalizer_mode(state)
    if nmode not in ("off", "on"):
        nmode = "on" if nmode else "off"
    if take(dsp_normalizer(nmode, runner=runner)):
        return result

    rec = state.get("dsee") if isinstance(state.get("dsee"), Mapping) else {}
    if take(dsp_dsee(bool(rec.get("enabled")), runner=runner)):
        return result

    # Only when the vinyl row is visible, so existing apply-order tests stay intact.
    # The switch sends "on"/"off"; the type picker passes N via vinyl_cmd.
    from capstan_widgets.soundspec import (
        crossfeed_available,
        parse_crossfeed,
        peq_available,
        peq_on,
        vinyl_available,
        vinyl_on,
    )
    if vinyl_available(state):
        if vinyl_cmd is not None:
            value = vinyl_cmd
        else:
            value = "on" if vinyl_on(state) else "off"
        if take(dsp_vinyl(value, runner=runner)):
            return result

    if peq_available(state):
        if take(dsp_peq("on" if peq_on(state) else "off", runner=runner)):
            return result

    if crossfeed_available(state):
        cf_mode = parse_crossfeed(state.get("crossfeed"))
        if take(dsp_crossfeed(cf_mode, runner=runner)):
            return result

    if unavailable:
        result = DspResult(
            ok=False,
            unavailable=unavailable[0] if len(unavailable) == 1 else unavailable,
            code=UNAVAILABLE_EXIT,
        )
    return result


def _sys_sock_path(sock: str | Path | None = None) -> Path:
    if sock is not None:
        return Path(sock)
    raw = _config.get("CAPSTAN_SYS_SOCK")
    if raw:
        return Path(raw).expanduser()
    run = _config.get("CAPSTAN_RUN_DIR")
    root = Path(run).expanduser() if run else Path("/run/capstan")
    return root / "sys.sock"


def _send_dsp_line(sock_path: Path, req: Mapping[str, Any], timeout: float) -> dict[str, Any]:
    """One JSON line over sys.sock. Never execs capstan-sys."""
    try:
        payload = json.dumps(dict(req), separators=(",", ":")) + "\n"
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    if len(payload.encode("utf-8")) > DSP_REQUEST_MAX:
        return {"ok": False, "error": "bad_request"}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    buf = b""
    try:
        sock.settimeout(float(timeout))
        sock.connect(str(sock_path))
        sock.sendall(payload.encode("utf-8"))
        while b"\n" not in buf and len(buf) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
    except PermissionError:
        return {"ok": False, "error": "no_permission"}
    except OSError as exc:
        if getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
            return {"ok": False, "error": "no_permission"}
        if isinstance(exc, TimeoutError) or getattr(exc, "errno", None) in (errno.ETIMEDOUT,):
            return {"ok": False, "error": "timeout"}
        return {"ok": False, "error": "bad_request"}
    except TimeoutError:
        return {"ok": False, "error": "timeout"}
    finally:
        try:
            sock.close()
        except OSError:
            pass
    line = buf.split(b"\n", 1)[0].decode("utf-8", "replace")
    if not line:
        return {"ok": False, "error": "bad_request"}
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return {"ok": False, "error": "bad_request"}
    return data if isinstance(data, dict) else {"ok": False, "error": "bad_request"}


def _result_from_reply(data: Mapping[str, Any], code: int | None = None) -> DspResult:
    payload = dict(data)
    err = str(payload.get("error") or "")
    exit_code = int(payload["exit"]) if payload.get("exit") is not None else (code or 0)
    if payload.get("busy") or exit_code == BUSY_EXIT:
        return DspResult(busy=True, code=BUSY_EXIT, data=payload, error=err)
    if exit_code == UNAVAILABLE_EXIT or (payload.get("unavailable") and payload.get("ok") is False):
        cap = payload.get("unavailable")
        if not cap or cap is True:
            cap = True
        else:
            cap = str(cap)
        return DspResult(unavailable=cap, code=UNAVAILABLE_EXIT, data=payload, error=err)
    if payload.get("ok") is False:
        return DspResult(ok=False, code=exit_code or 1, data=payload, error=err)
    return DspResult(ok=True, code=0, data=payload, error=err)


def _vinyl_token(value: Any):
    """Return CLI/socket token: 'off', 'on', or int N. None if invalid."""
    if value in ("off", 0, "0", False, None, ""):
        return "off"
    if value is True or (isinstance(value, str) and value.strip().lower() == "on"):
        return "on"
    try:
        typ = int(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, float) and value != typ:
        return None
    if typ in (1, 2, 3, 4, 6, 7, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19):
        return typ
    return None


def dsp_vinyl(
    value: Any,
    runner: Runner | None = None,
    *,
    sock: str | Path | None = None,
    timeout: float | None = None,
) -> DspResult:
    """`dsp vinyl off|on|N`, or socket `{"cmd":"dsp","op":"vinyl","value":"off"|"on"|N}`."""
    token = _vinyl_token(value)
    if token is None:
        return DspResult(ok=False, error="bad_request", code=1)
    wait = APPLY_TIMEOUT if timeout is None else float(timeout)
    if runner is not None:
        code, out, err = _run(["vinyl", str(token)], runner=runner, timeout=wait)
        return interpret_dsp_exit(code, out, err)
    path = _sys_sock_path(sock)
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        data = _send_dsp_line(path, {"cmd": "dsp", "op": "vinyl", "value": token}, timeout=wait)
        if data.get("error") in {"no_permission", "timeout", "bad_request"} and "cmd" not in data and "op" not in data:
            return DspResult(ok=False, code=1, data=dict(data), error=str(data.get("error") or ""))
        return _result_from_reply(data)
    code, out, err = _run(["vinyl", str(token)], runner=None, timeout=wait)
    return interpret_dsp_exit(code, out, err)


def probe_dsp_vinyl(
    sock: str | Path | None = None,
    runner: Runner | None = None,
) -> str:
    """Return 'available', 'unavailable', or 'denied'.

    `CAPSTAN_VINYL=1` forces available (previews). A runner, when set, is
    used and the live CLI is never spawned. Without a runner or a
    sys.sock, the live `capstan-sys` binary is not exec'd.
    """
    raw = _config.get("CAPSTAN_VINYL", "").strip().lower()
    if raw in {"1", "on", "true", "yes"}:
        return "available"
    if raw in {"0", "off", "false", "no"}:
        return "unavailable"
    # A status read that already includes vinyl means the verb exists.
    # Probe uses a deliberately invalid value so it cannot change state.
    req = {"cmd": "dsp", "op": "vinyl", "value": ""}
    if runner is not None:
        # CLI `dsp vinyl` with no type should error without applying.
        code, out, err = runner([DSP_BIN, "dsp", "vinyl"])
        return _probe_vinyl_from(interpret_dsp_exit(code, out, err), out, err)
    path = _sys_sock_path(sock)
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if not use_sock:
        return "unavailable"
    data = _send_dsp_line(path, req, timeout=2.0)
    return _probe_vinyl_from(_result_from_reply(data), "", "")


def _probe_vinyl_from(result: DspResult, out: str = "", err: str = "") -> str:
    text = (result.error or str(result.data.get("error") or "") or out or err).lower()
    if text in {"no_permission", "no permission"} or text.startswith("no permission"):
        return "denied"
    if "unknown dsp op" in text or "unknown request" in text or text.startswith("unknown"):
        return "unavailable"
    if result.missing:
        return "unavailable"
    # ValueError from the real verb: "vinyl must be off|1|..."
    if "vinyl" in text or result.ok or result.busy or result.unavailable:
        return "available"
    if result.data.get("vinyl") is not None or result.data.get("op") == "vinyl":
        return "available"
    return "unavailable"



def dsp_peq(
    value: Any,
    runner: Runner | None = None,
    *,
    sock: str | Path | None = None,
    timeout: float | None = None,
) -> DspResult:
    """`dsp peq on|off|clear`, or socket `{"cmd":"dsp","op":"peq","value":...}`."""
    if value is True:
        token = "on"
    elif value in (False, None, ""):
        token = "off"
    else:
        token = str(value).strip().lower()
    if token not in ("on", "off", "clear"):
        return DspResult(ok=False, error="bad_request", code=1)
    wait = APPLY_TIMEOUT if timeout is None else float(timeout)
    if runner is not None:
        code, out, err = _run(["peq", token], runner=runner, timeout=wait)
        return interpret_dsp_exit(code, out, err)
    path = _sys_sock_path(sock)
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        data = _send_dsp_line(path, {"cmd": "dsp", "op": "peq", "value": token}, timeout=wait)
        if data.get("error") in {"no_permission", "timeout", "bad_request"} and "cmd" not in data and "op" not in data:
            return DspResult(ok=False, code=1, data=dict(data), error=str(data.get("error") or ""))
        return _result_from_reply(data)
    code, out, err = _run(["peq", token], runner=None, timeout=wait)
    return interpret_dsp_exit(code, out, err)


def dsp_peq_preamp(
    db: Any,
    runner: Runner | None = None,
    *,
    sock: str | Path | None = None,
    timeout: float | None = None,
) -> DspResult:
    """`dsp peq preamp DB`, or socket `{"cmd":"dsp","op":"peq-preamp","value":DB}`."""
    from capstan_widgets.soundspec import clamp_peq_preamp

    val = clamp_peq_preamp(db)
    wait = APPLY_TIMEOUT if timeout is None else float(timeout)
    if runner is not None:
        code, out, err = _run(["peq", "preamp", f"{val:g}"], runner=runner, timeout=wait)
        return interpret_dsp_exit(code, out, err)
    path = _sys_sock_path(sock)
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        data = _send_dsp_line(path, {"cmd": "dsp", "op": "peq-preamp", "value": val}, timeout=wait)
        if data.get("error") in {"no_permission", "timeout", "bad_request"} and "cmd" not in data and "op" not in data:
            return DspResult(ok=False, code=1, data=dict(data), error=str(data.get("error") or ""))
        return _result_from_reply(data)
    code, out, err = _run(["peq", "preamp", f"{val:g}"], runner=None, timeout=wait)
    return interpret_dsp_exit(code, out, err)


def dsp_crossfeed(
    mode: Any,
    runner: Runner | None = None,
    *,
    sock: str | Path | None = None,
    timeout: float | None = None,
) -> DspResult:
    """`dsp crossfeed off|default|cmoy|jmeier|subtle|FC,FEED_DB`."""
    from capstan_widgets.soundspec import parse_crossfeed

    token = parse_crossfeed(mode, default="")
    if not token:
        return DspResult(ok=False, error="bad_request", code=1)
    wait = APPLY_TIMEOUT if timeout is None else float(timeout)
    if runner is not None:
        code, out, err = _run(["crossfeed", token], runner=runner, timeout=wait)
        return interpret_dsp_exit(code, out, err)
    path = _sys_sock_path(sock)
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        data = _send_dsp_line(path, {"cmd": "dsp", "op": "crossfeed", "value": token}, timeout=wait)
        if data.get("error") in {"no_permission", "timeout", "bad_request"} and "cmd" not in data and "op" not in data:
            return DspResult(ok=False, code=1, data=dict(data), error=str(data.get("error") or ""))
        return _result_from_reply(data)
    code, out, err = _run(["crossfeed", token], runner=None, timeout=wait)
    return interpret_dsp_exit(code, out, err)


__all__ = [
    "APPLY_TIMEOUT",
    "BUSY_EXIT",
    "DEFAULT_CAPABILITIES",
    "EQ_BANDS_HZ",
    "NORMALIZER_MODES",
    "PHASE_LEVELS",
    "PHASE_PRESETS",
    "PHASE_TYPES",
    "PREAMP_MAX",
    "PREAMP_MIN",
    "REPLAYGAIN_MODES",
    "REPLAYGAIN_VERBS",
    "STATUS_TIMEOUT",
    "UNAVAILABLE_EXIT",
    "DspResult",
    "apply_sound_dsp",
    "clamp_eq_db",
    "clamp_preamp",
    "default_dsp_status",
    "dsp_crossfeed",
    "dsp_dsee",
    "dsp_eq",
    "dsp_eq_band",
    "dsp_eq_bands",
    "dsp_normalizer",
    "dsp_peq",
    "dsp_peq_preamp",
    "dsp_phase",
    "dsp_replaygain",
    "dsp_replaygain_preamp",
    "dsp_status",
    "dsp_vinyl",
    "interpret_dsp_exit",
    "probe_dsp_vinyl",
    "normalizer_from_mode",
    "normalizer_mode",
    "parse_dsp_status",
    "unavailable_dsp_status",
]
