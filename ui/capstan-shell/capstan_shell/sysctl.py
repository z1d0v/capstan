"""Talk to capstan-sys, capstan-audio-route (gain only) and capstan-theme.

Brightness, timeout and power go through /run/capstan/sys.sock or the
capstan-sys CLI. Power is refused unless confirm is true. Gain is set
only with `capstan-audio-route gain normal|high` on a user tap. Theme
changes use capstan-theme list / set.
"""
from __future__ import annotations

import errno
import json
import socket
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping
from capstan_ui import config as _config

DEFAULT_RUN_DIR = Path("/run/capstan")
DEFAULT_SOCK = DEFAULT_RUN_DIR / "sys.sock"
DEFAULT_STATUS = DEFAULT_RUN_DIR / "system.json"
DEFAULT_RADIO = DEFAULT_RUN_DIR / "radio.json"
DEFAULT_AUDIO_SOCK = DEFAULT_RUN_DIR / "audio.sock"

BRIGHTNESS_FLOOR = 13
BRIGHTNESS_MAX = 255
DEFAULT_TIMEOUT_S = 60  # UI default when the key is missing: 1 minute, capstan-sys's default (item 7)
# capstan-sys itself defaults to 60 if the file is absent; we do not write
# that back, and we do not overwrite a stored 60.

POWER_ACTIONS = {
    "sleep": "suspend",
    "suspend": "suspend",
    "restart": "reboot",
    "reboot": "reboot",
    "poweroff": "poweroff",
    "power off": "poweroff",
}

TIMEOUT_CHIPS = (
    (30, "30s"),
    (60, "1m"),
    (120, "2m"),
    (300, "5m"),
    (0, "never"),
)


def run_dir() -> Path:
    raw = _config.get("CAPSTAN_RUN_DIR")
    return Path(raw).expanduser() if raw else DEFAULT_RUN_DIR


def system_path() -> Path:
    raw = _config.get("CAPSTAN_SYS_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / "system.json"


def radio_path() -> Path:
    raw = _config.get("CAPSTAN_RADIO_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / "radio.json"


def sys_sock_path() -> Path:
    raw = _config.get("CAPSTAN_SYS_SOCK")
    return Path(raw).expanduser() if raw else run_dir() / "sys.sock"


def audio_sock_path() -> Path:
    raw = _config.get("CAPSTAN_AUDIO_SOCK")
    return Path(raw).expanduser() if raw else run_dir() / "audio.sock"


def clamp_brightness(value: int, maximum: int = BRIGHTNESS_MAX, floor: int = BRIGHTNESS_FLOOR) -> int:
    maximum = max(floor, int(maximum or BRIGHTNESS_MAX))
    return max(floor, min(maximum, int(value)))


def brightness_pct(value: int, maximum: int = BRIGHTNESS_MAX) -> int:
    maximum = max(1, int(maximum or BRIGHTNESS_MAX))
    return int(round(100 * max(0, int(value)) / maximum))


def brightness_from_pct(pct: int, maximum: int = BRIGHTNESS_MAX, floor: int = BRIGHTNESS_FLOOR) -> int:
    maximum = max(floor, int(maximum or BRIGHTNESS_MAX))
    n = int(round(int(pct) / 100.0 * maximum))
    return clamp_brightness(n, maximum, floor)


def timeout_label(seconds: int | None) -> str:
    if seconds is None:
        seconds = DEFAULT_TIMEOUT_S
    for n, label in TIMEOUT_CHIPS:
        if n == int(seconds):
            return label
    if int(seconds) <= 0:
        return "never"
    if int(seconds) < 60:
        return f"{int(seconds)}s"
    if int(seconds) % 60 == 0:
        return f"{int(seconds) // 60}m"
    return f"{int(seconds)}s"


def timeout_from_label(label: str) -> int:
    want = (label or "").strip().lower()
    for n, name in TIMEOUT_CHIPS:
        if name == want:
            return n
    return DEFAULT_TIMEOUT_S


def parse_system(raw: Mapping[str, Any] | None, *, sysfs: bool = False) -> dict[str, Any]:
    """Normalize a system.json object. Missing screen_timeout_s becomes 60.

    care_held: Battery Care is holding the plugged-in battery (care on, charger
    Full). care_on: the Battery Care setting is on (the status bar glyph).
    With sysfs=True a field system.json lacks is read from sysfs, read-only."""
    from capstan_ui import batterycare
    src = dict(raw or {})
    present = "screen_timeout_s" in src
    try:
        timeout = int(src["screen_timeout_s"]) if present and src["screen_timeout_s"] is not None else DEFAULT_TIMEOUT_S
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_S
    try:
        bmax = int(src.get("brightness_max") or BRIGHTNESS_MAX)
    except (TypeError, ValueError):
        bmax = BRIGHTNESS_MAX
    bmax = bmax or BRIGHTNESS_MAX
    try:
        brightness = int(src["brightness"]) if "brightness" in src and src["brightness"] is not None else 0
    except (TypeError, ValueError):
        brightness = 0
    if "brightness" in src:
        brightness = clamp_brightness(brightness, bmax)
    try:
        pct = int(src["battery_pct"]) if src.get("battery_pct") is not None else None
    except (TypeError, ValueError):
        pct = None
    if pct is not None:
        pct = max(0, min(100, pct))

    def _min(key: str) -> int | None:
        v = src.get(key)
        if v is None:
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    return {
        "battery_pct": pct,
        "charging": bool(src.get("charging")),
        "plugged": bool(src.get("plugged")),
        "care_held": batterycare.held(src, sysfs=sysfs),
        "care_on": batterycare.on(src, sysfs=sysfs),
        "brightness": brightness,
        "brightness_max": bmax,
        "screen_timeout_s": timeout,
        "timeout_present": present,
        "time_to_empty_min": _min("time_to_empty_min"),
        "time_to_full_min": _min("time_to_full_min"),
    }


def load_system(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else system_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return parse_system(None)
    if not isinstance(raw, dict):
        return parse_system(None)
    return parse_system(raw, sysfs=True)



def load_radio(path: str | Path | None = None) -> dict[str, Any]:
    """{wifi, bluetooth} from /run/capstan/radio.json (SYSTEM.md §9).

    A missing or invalid file is both radios off. This only reads the
    file; it never calls capstan-sys or the socket.
    """
    target = Path(path) if path else radio_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {"wifi": {}, "bluetooth": {}}
    if not isinstance(raw, dict):
        return {"wifi": {}, "bluetooth": {}}
    out: dict[str, Any] = {}
    for name in ("wifi", "bluetooth"):
        block = raw.get(name)
        out[name] = dict(block) if isinstance(block, dict) else {}
    return out


def _send_json_line(sock_path: Path, req: Mapping[str, Any], timeout: float = 1.0) -> dict[str, Any]:
    payload = json.dumps(dict(req), separators=(",", ":")) + "\n"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(str(sock_path))
        sock.sendall(payload.encode("utf-8"))
        buf = b""
        while b"\n" not in buf and len(buf) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
    finally:
        try:
            sock.close()
        except OSError:
            pass
    line = buf.split(b"\n", 1)[0].decode("utf-8", "replace")
    if not line:
        return {"ok": False, "error": "empty reply"}
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return {"ok": False, "error": "bad reply"}
    return data if isinstance(data, dict) else {"ok": False, "error": "bad reply"}


def _run(cmd: list[str], runner: Callable[..., subprocess.CompletedProcess] | None = None,
         timeout: float = 5) -> subprocess.CompletedProcess:
    run = runner or subprocess.run
    return run(cmd, check=False, capture_output=True, text=True, timeout=timeout)


# Radio on/scan can take several seconds (bluetooth scan is ~11 s).
RADIO_TIMEOUT_S = 20
RADIO_CMDS = ("wifi", "bluetooth")
RADIO_OPS = ("status", "on", "off", "scan")
USB_TARGETS = ("data", "dac")
USB_OPS = ("status", "on", "off")
# Remember a missing usb verb so settings does not re-probe (and log
# "unknown cmd") on every data/dac/summary read. Live path only.
_usb_cmd_available: bool | None = None


def sys_request(
    req: Mapping[str, Any],
    sock: str | Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Send a capstan-sys request. Prefers the socket; falls back to the CLI.

    A test runner (or any injected CLI) skips the live socket, so tests
    never call the capstan-sys binary.
    """
    wait = 1.0 if timeout is None else float(timeout)
    # A test runner (or any injected CLI) skips the live socket.
    if runner is None:
        path = Path(sock) if sock else sys_sock_path()
        if path.is_socket() or path.exists():
            try:
                return _send_json_line(path, req, timeout=wait)
            except (OSError, TimeoutError):
                pass
    cmd = req.get("cmd")
    argv = ["capstan-sys"]
    if cmd == "brightness" and req.get("op") == "set":
        argv += ["brightness", "set", str(int(req["value"]))]
    elif cmd == "timeout" and req.get("op") == "set":
        argv += ["timeout", "set", str(int(req["value"]))]
    elif cmd == "timeout" and req.get("op") in ("enable", "disable"):
        argv += ["timeout", str(req["op"])]
    elif cmd == "battery" and req.get("op") == "care" and req.get("value") in ("on", "off"):
        # New verb (capstan-sys battery care on|off|get); until it ships the
        # settings row is hidden, so this is only reached on a new build.
        argv += ["battery", "care", str(req["value"])]
    elif cmd == "dsp" and req.get("op") == "lowpower" and req.get("value") in ("off", "screen-off", "get"):
        argv += ["dsp", "lowpower", str(req["value"])]
    elif cmd == "power":
        action = str(req.get("action") or "")
        argv += ["power", action]
        if req.get("confirm"):
            argv.append("--confirm")
    elif cmd == "wifi" and req.get("op") in ("country", "suggest"):
        argv += ["wifi", "country"]
        val = req.get("value")
        if val:
            argv.append(str(val))
        elif req.get("op") == "suggest":
            argv.append("suggest")
    elif cmd in RADIO_CMDS and req.get("op") in RADIO_OPS:
        argv += [str(cmd), str(req["op"])]
    elif cmd == "usb" and req.get("op") in USB_OPS and (
        req.get("target") in USB_TARGETS or (req.get("op") == "status" and not req.get("target"))
    ):
        argv.append("usb")
        if req.get("target") in USB_TARGETS:
            argv += [str(req["target"]), str(req["op"])]
        else:
            argv.append("status")
        if req.get("json"):
            argv.append("--json")
    else:
        return {"ok": False, "error": f"unknown request: {cmd}"}
    proc = _run(argv, runner, timeout=5.0 if timeout is None else float(timeout))
    if cmd == "usb":
        return parse_usb_output(proc.stdout or "", proc.stderr or "", proc.returncode)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "capstan-sys failed").strip()
        return {"ok": False, "error": err}
    out = (proc.stdout or "").strip()
    if out:
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"ok": True}


def set_brightness(value: int, maximum: int = BRIGHTNESS_MAX, **kw: Any) -> dict[str, Any]:
    n = clamp_brightness(value, maximum)
    return sys_request({"cmd": "brightness", "op": "set", "value": n}, **kw)


def set_timeout(seconds: int, **kw: Any) -> dict[str, Any]:
    return sys_request({"cmd": "timeout", "op": "set", "value": int(seconds)}, **kw)


def set_timeout_enabled(on: bool, **kw: Any) -> dict[str, Any]:
    return sys_request({"cmd": "timeout", "op": "enable" if on else "disable"}, **kw)


def set_battery_care(on: bool, **kw: Any) -> dict[str, Any]:
    """Sony charger care mode (4.208 V instead of 4.32 V) via capstan-sys."""
    return sys_request({"cmd": "battery", "op": "care", "value": "on" if on else "off"}, **kw)


def set_direct_dc(on: bool, **kw: Any) -> dict[str, Any]:
    """Charger Direct DC mode (VBUS powers VSYS without charging battery) via capstan-sys."""
    return sys_request({"cmd": "battery", "op": "direct-dc", "value": "on" if on else "off"}, **kw)


def set_lowpower(on: bool, **kw: Any) -> dict[str, Any]:
    """Cortex-M7 low-power audio (LPA) when the screen is off via capstan-sys."""
    return sys_request({"cmd": "dsp", "op": "lowpower", "value": "screen-off" if on else "off"}, **kw)


def radio_status(radio: str, **kw: Any) -> dict[str, Any]:
    """Read one radio. Tests must pass runner= so capstan-sys is never called."""
    name = "bluetooth" if radio in ("bt", "bluetooth") else "wifi"
    return sys_request({"cmd": name, "op": "status"}, **kw)


def set_radio(radio: str, on: bool, **kw: Any) -> dict[str, Any]:
    """Switch Wi-Fi or Bluetooth on or off through capstan-sys."""
    name = "bluetooth" if radio in ("bt", "bluetooth") else "wifi"
    kw.setdefault("timeout", RADIO_TIMEOUT_S)
    return sys_request({"cmd": name, "op": "on" if on else "off"}, **kw)


def scan_radio(radio: str, **kw: Any) -> dict[str, Any]:
    """Scan for networks or devices. Needs the radio to be on."""
    name = "bluetooth" if radio in ("bt", "bluetooth") else "wifi"
    kw.setdefault("timeout", RADIO_TIMEOUT_S)
    return sys_request({"cmd": name, "op": "scan"}, **kw)


def wifi_country(**kw: Any) -> dict[str, Any]:
    """Read the saved Wi-Fi country, the timezone suggestion, and the timezone."""
    return sys_request({"cmd": "wifi", "op": "country"}, **kw)


def set_wifi_country(value: str, **kw: Any) -> dict[str, Any]:
    """Save a country (ISO 3166 alpha-2, '00'/'world', or 'auto')."""
    return sys_request({"cmd": "wifi", "op": "country", "value": str(value)}, **kw)



def parse_usb_output(stdout: str, stderr: str = "", returncode: int = 0) -> dict[str, Any]:
    """Parse capstan-sys usb stdout: on|off, or --json objects.

    Exit 2 means the gadget could not be bound. Missing or unknown
    shapes stay tolerant so an older capstan-sys still parses.
    """
    out = (stdout or "").strip()
    err = (stderr or "").strip()
    data: dict[str, Any] = {}
    if out.lower() in ("on", "off"):
        on = out.lower() == "on"
        data = {"on": on, "enabled": on}
    elif out:
        try:
            raw = json.loads(out)
            if isinstance(raw, dict):
                data = dict(raw)
            elif isinstance(raw, bool):
                data = {"enabled": raw, "on": raw}
        except json.JSONDecodeError:
            pass
    if returncode != 0:
        data["ok"] = False
        data["exit"] = int(returncode)
        if "error" not in data:
            data["error"] = err or out or "capstan-sys failed"
        return data
    if "ok" not in data:
        data["ok"] = True
    return data or {"ok": True}


def _usb_target(target: str | None) -> str | None:
    if target is None or str(target).strip() == "":
        return None
    name = str(target).strip().lower()
    if name in {"dac", "usb_dac", "gadget"}:
        return "dac"
    if name in {"data", "usb_data"}:
        return "data"
    if name in {"status", "all", "summary"}:
        return None
    return "data"


def usb_verb_missing(res: Mapping[str, Any] | None) -> bool:
    """True when capstan-sys does not know the `usb` command."""
    if not res or res.get("ok", True):
        return False
    err = str(res.get("error") or "").lower()
    return "unknown cmd" in err or "unknown command" in err


def reset_usb_availability() -> None:
    """Clear the cached usb-verb result (tests)."""
    global _usb_cmd_available
    _usb_cmd_available = None


def usb_cached_available() -> bool | None:
    """Cached live result, or None if usb has not been probed yet."""
    return _usb_cmd_available


_SYS_CMDS = frozenset({"brightness", "timeout", "wifi", "bluetooth", "power", "display", "battery", "dsp", "usb"})


def usb_listed_in_capabilities(capabilities: object | None) -> bool | None:
    """True/False when `capabilities` is a capstan-sys command list; else None.

    DSP status also uses a 'capabilities' key (eq, phase, vinyl, …). Those
    lists are ignored so a missing 'usb' there does not hide the USB page.
    """
    if not isinstance(capabilities, (list, tuple)) or not capabilities:
        return None
    names = {str(c) for c in capabilities}
    if names & (_SYS_CMDS - {"usb"}):
        return "usb" in names
    if names <= {"usb"}:
        return "usb" in names
    return None


def usb_available(*, capabilities: object | None = None, **kw: Any) -> bool:
    """Whether the usb verb exists. Capabilities first, then one cached probe."""
    global _usb_cmd_available
    listed = usb_listed_in_capabilities(capabilities)
    if listed is not None:
        if kw.get("runner") is None:
            _usb_cmd_available = listed
        return listed
    if kw.get("runner") is None and _usb_cmd_available is not None:
        return _usb_cmd_available
    res = usb_status(None, **kw)
    missing = usb_verb_missing(res)
    if kw.get("runner") is None:
        _usb_cmd_available = not missing
    return not missing


def usb_status(target: str | None = "data", **kw: Any) -> dict[str, Any]:
    """Read USB data, USB DAC, or the combined `usb status` summary.

    Tests must pass runner=. Status requests use --json; the parser
    also accepts a plain on|off line from an older binary. After a live
    'unknown cmd' the result is cached so later reads do not re-hit sys.
    """
    global _usb_cmd_available
    if kw.get("runner") is None and _usb_cmd_available is False:
        return {"ok": False, "error": "unknown cmd 'usb'"}
    name = _usb_target(target)
    req: dict[str, Any] = {"cmd": "usb", "op": "status", "json": True}
    if name:
        req["target"] = name
    res = sys_request(req, **kw)
    if kw.get("runner") is None and usb_verb_missing(res):
        _usb_cmd_available = False
    elif kw.get("runner") is None and res.get("ok"):
        _usb_cmd_available = True
    return res


def set_usb(target: str, on: bool, **kw: Any) -> dict[str, Any]:
    """Set USB data or USB DAC gadget on or off through capstan-sys.

    capstan-sys applies exclusivity atomically (`dac on` turns data off
    first, and vice versa). Exit 2 means the gadget could not be bound.
    """
    name = _usb_target(target) or "data"
    return sys_request({"cmd": "usb", "target": name, "op": "on" if on else "off"}, **kw)


def power(action: str, confirm: bool = False, **kw: Any) -> dict[str, Any]:
    mapped = POWER_ACTIONS.get((action or "").strip().lower())
    if not mapped:
        return {"ok": False, "error": f"unknown power action: {action}"}
    if not confirm:
        return {"ok": False, "error": "refused: confirm required"}
    return sys_request({"cmd": "power", "action": mapped, "confirm": True}, **kw)


def set_gain(
    value: str,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """User-tap only. Calls capstan-audio-route gain normal|high."""
    want = (value or "").strip().lower()
    if want not in {"normal", "high"}:
        return {"ok": False, "error": f"gain needs normal|high, not {value!r}"}
    proc = _run(["capstan-audio-route", "gain", want], runner)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "gain failed").strip()
        return {"ok": False, "error": err}
    return {"ok": True, "gain": want}


BALANCE_MIN, BALANCE_MAX = -56, 56


def set_balance(
    value: int | str,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """User-tap only. Calls capstan-audio-route balance set N (or center when 0)."""
    if isinstance(value, str) and value.strip().lower() == "center":
        want = 0
    else:
        try:
            want = int(value)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"balance needs -56..56 or center, not {value!r}"}
    want = max(BALANCE_MIN, min(BALANCE_MAX, want))
    argv = ["capstan-audio-route", "balance", "center"] if want == 0 else [
        "capstan-audio-route", "balance", "set", str(want),
    ]
    proc = _run(argv, runner)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "balance failed").strip()
        return {"ok": False, "error": err}
    return {"ok": True, "balance": want, "balance_db": round(want * 0.5, 1)}


def battery_drain(*, reset: bool = False, **kw: Any) -> dict[str, Any]:
    """Query (or reset) capstan-sys's in-memory battery drain telemetry ring."""
    return sys_request({"cmd": "battery", "op": "drain", "reset": bool(reset)}, **kw)


def theme_label(theme_id: str) -> str:
    tid = (theme_id or "").strip()
    if not tid:
        return ""
    return tid.replace("_", "-").replace("-", " ").title()


def theme_id_from_label(label: str) -> str:
    return (label or "").strip().lower().replace("_", "-").replace(" ", "-")


def list_themes(runner: Callable[..., subprocess.CompletedProcess] | None = None) -> list[str]:
    proc = _run(["capstan-theme", "list"], runner)
    if proc.returncode == 0 and (proc.stdout or "").strip():
        ids: list[str] = []
        for line in proc.stdout.splitlines():
            name = line.strip().lstrip("*").strip()
            if name and not name.startswith("("):
                ids.append(name)
        if ids:
            return ids
    try:
        from capstan_ui import theme
        cur = theme.current()
        root = cur.themes_dir() if hasattr(cur, "themes_dir") else None
    except Exception:
        root = None
    ids = []
    for base in filter(None, [root, Path("/usr/share/capstan/themes")]):
        try:
            p = Path(base)
            if not p.is_dir():
                continue
            for child in p.iterdir():
                if child.is_dir() and not child.name.startswith("."):
                    if (child / "colors.toml").is_file() or (child / "theme.toml").is_file():
                        ids.append(child.name)
        except OSError:
            continue
    return sorted(set(ids)) or ["modern", "midnight-gold"]


def set_theme(
    name: str,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    want = theme_id_from_label(name)
    if not want:
        return {"ok": False, "error": "missing theme name"}
    proc = _run(["capstan-theme", "set", want], runner)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "theme set failed").strip()
        return {"ok": False, "error": err}
    return {"ok": True, "theme": want}


# --- Wi-Fi join (Hacker v0 sys.sock contract) --------------------------------
# One JSON object plus newline per connection, 8 KB max. Prefer the socket so a
# passphrase never lands on argv or in the environment. Client timeout is 120 s.
WIFI_JOIN_TIMEOUT_S = 120
WIFI_REQUEST_MAX = 8192
WIFI_CONNECT_ERRORS = (
    "wrong_passphrase", "not_found", "timeout", "unsupported",
    "dhcp_failed", "busy", "bad_request", "no_permission",
)


def _redact_wifi(req: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(req)
    if "psk" in out:
        out["psk"] = "***"
    return out


def _send_wifi_line(sock_path: Path, req: Mapping[str, Any], timeout: float = WIFI_JOIN_TIMEOUT_S) -> dict[str, Any]:
    """Send one wifi request. Never includes psk in raised or returned text."""
    try:
        payload = json.dumps(dict(req), separators=(",", ":")) + "\n"
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    if len(payload.encode("utf-8")) > WIFI_REQUEST_MAX:
        return {"ok": False, "error": "bad_request"}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(float(timeout))
        sock.connect(str(sock_path))
        sock.sendall(payload.encode("utf-8"))
        buf = b""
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


def _wifi_cli_argv(req: Mapping[str, Any]) -> list[str] | None:
    """CLI fallback with no passphrase on argv. None = cannot go via the CLI."""
    if req.get("psk"):
        return None
    op = str(req.get("op") or "")
    argv = ["capstan-sys", "wifi", op]
    if op == "connect":
        ssid = req.get("ssid")
        if not ssid:
            return None
        argv.append(str(ssid))
        if req.get("hidden"):
            argv.append("--hidden")
    elif op == "forget":
        ssid = req.get("ssid")
        if not ssid:
            return None
        argv.append(str(ssid))
    elif op == "autoconnect":
        ssid = req.get("ssid")
        if not ssid:
            return None
        argv += [str(ssid), "on" if req.get("on") else "off"]
    elif op in ("status", "scan", "known", "on", "off"):
        pass
    else:
        return None
    if op in ("status", "scan", "known"):
        argv.append("--json")
    return argv


def _wifi_cli_result(proc: subprocess.CompletedProcess) -> dict[str, Any]:
    code = int(proc.returncode or 0)
    code_map = {
        0: None,
        3: "wrong_passphrase",
        4: "not_found",
        6: "timeout",
        7: "unsupported",
        8: "dhcp_failed",
    }
    out = (proc.stdout or "").strip()
    data: dict[str, Any] = {}
    if out:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, dict):
                data = parsed
            elif isinstance(parsed, list) and True:
                # scan/known may print a bare list
                data = {"scan": parsed} if "scan" in (proc.args or []) else {"known": parsed}
        except json.JSONDecodeError:
            pass
    err = data.get("error")
    if not err and code in code_map:
        err = code_map[code]
    elif not err and code != 0:
        err = "bad_request"
    data["ok"] = err in (None, "")
    data["error"] = err
    return data


def wifi_request(
    req: Mapping[str, Any],
    sock: str | Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Wifi verb over sys.sock. Connect with a psk never falls back to the CLI."""
    wait = WIFI_JOIN_TIMEOUT_S if timeout is None else float(timeout)
    path = Path(sock) if sock else sys_sock_path()
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    # Prefer the socket whenever it is there, including tests with a fake server.
    if use_sock:
        try:
            return _send_wifi_line(path, req, timeout=wait)
        except PermissionError:
            return {"ok": False, "error": "no_permission"}
        except OSError as exc:
            if getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
                return {"ok": False, "error": "no_permission"}
    argv = _wifi_cli_argv(req)
    if argv is None:
        return {"ok": False, "error": "bad_request"}
    proc = _run(argv, runner, timeout=wait)
    return _wifi_cli_result(proc)


def wifi_connect(ssid: str, psk: str | None = None, hidden: bool = False, **kw: Any) -> dict[str, Any]:
    """Join a network. `psk` is optional (open networks) and is dropped after the call."""
    req: dict[str, Any] = {"cmd": "wifi", "op": "connect", "ssid": str(ssid), "hidden": bool(hidden)}
    if psk:
        req["psk"] = psk
    try:
        kw.setdefault("timeout", WIFI_JOIN_TIMEOUT_S)
        return wifi_request(req, **kw)
    finally:
        req.pop("psk", None)


def wifi_status(**kw: Any) -> dict[str, Any]:
    return wifi_request({"cmd": "wifi", "op": "status"}, **kw)


def wifi_scan(**kw: Any) -> dict[str, Any]:
    return wifi_request({"cmd": "wifi", "op": "scan"}, **kw)


def wifi_known(**kw: Any) -> dict[str, Any]:
    return wifi_request({"cmd": "wifi", "op": "known"}, **kw)


def wifi_forget(ssid: str, **kw: Any) -> dict[str, Any]:
    return wifi_request({"cmd": "wifi", "op": "forget", "ssid": str(ssid)}, **kw)


def wifi_autoconnect(ssid: str, on: bool, **kw: Any) -> dict[str, Any]:
    return wifi_request({"cmd": "wifi", "op": "autoconnect", "ssid": str(ssid), "on": bool(on)}, **kw)


def wifi_reconnect(**kw: Any) -> dict[str, Any]:
    return wifi_request({"cmd": "wifi", "op": "reconnect"}, **kw)


WIFI_IFACE = "wlan0"
WIFI_LINK_TIMEOUT_S = 3.0
_IFACE_OK = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")


def parse_iw_link(text: str) -> dict[str, Any]:
    """`iw dev wlan0 link` (or `iw dev wlan0 info`) -> {ssid, bssid, freq_mhz, signal_dbm}.

    Both Wi-Fi drivers the player ships (mainline ath10k_sdio on 6.x, the stock
    wlan module on 5.4) sit on cfg80211, so the same nl80211 text comes back.
    "Not connected." (or no SSID line) gives {}.
    """
    import re

    out: dict[str, Any] = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        m = re.match(r"^Connected to ([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})", line)
        if m:
            out["bssid"] = m.group(1).lower()
            continue
        low = line.lower()
        if low.startswith("ssid:"):
            out["ssid"] = line[5:].strip()
        elif low.startswith("ssid "):  # `iw dev X info`
            out["ssid"] = line[5:].strip()
        elif low.startswith("freq:"):
            try:
                out["freq_mhz"] = int(float(line.split()[1]))
            except (IndexError, ValueError):
                pass
        elif low.startswith("signal:"):
            try:
                out["signal_dbm"] = float(line.split()[1])
            except (IndexError, ValueError):
                pass
    if not out.get("ssid"):
        return {}
    return out


def wifi_link(iface: str | None = None,
              runner: Callable[..., subprocess.CompletedProcess] | None = None) -> dict[str, Any]:
    """The network wlan0 is on, read-only and unprivileged (`iw dev IFACE link`, then `info`).

    capstan-sys 0.1.0-24 `wifi status` has no SSID. Never writes, never needs root,
    and no passphrase is involved. {} when not connected or iw is missing.
    """
    name = str(iface or WIFI_IFACE).strip() or WIFI_IFACE
    if not set(name) <= _IFACE_OK:
        return {}
    for verb in ("link", "info"):
        try:
            proc = _run(["iw", "dev", name, verb], runner, timeout=WIFI_LINK_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError, ValueError):
            return {}
        if getattr(proc, "returncode", 1) != 0:
            continue
        info = parse_iw_link(getattr(proc, "stdout", "") or "")
        if info:
            return info
    return {}


def probe_wifi_connect(
    sock: str | Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> str:
    """Return 'available', 'unavailable', or 'denied' (EACCES on the socket)."""
    path = Path(sock) if sock else sys_sock_path()
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        res = wifi_request({"cmd": "wifi", "op": "known"}, sock=path, timeout=2.0)
        err = str(res.get("error") or "")
        if err == "no_permission":
            return "denied"
        # An older capstan-sys that does not know `known` / `connect`.
        if err in {"unknown request: wifi", "unknown request: known"} or (
            err.startswith("unknown request") and "wifi" in err
        ):
            return "unavailable"
        if "wifi needs " in err and "connect" not in err:
            return "unavailable"
        if "unknown" in err and "connect" in err:
            return "unavailable"
        if res.get("ok", True) or err in WIFI_CONNECT_ERRORS or "known" in res or "state" in res:
            return "available"
        return "unavailable"
    if runner is not None:
        proc = _run(["capstan-sys"], runner, timeout=2.0)
        text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        if "wifi connect" in text or "connect SSID" in text:
            return "available"
        return "unavailable"
    return "unavailable"



# --- Bluetooth pairing (Hacker v0 sys.sock contract) -------------------------
# One JSON object plus newline per connection, 8 KB max. A PIN never lands on
# argv, in the environment, or in logs. Client timeout is 120 s.
BT_PAIR_TIMEOUT_S = 120
BT_PROMPT_TIMEOUT_S = 30
BT_REQUEST_MAX = 8192
BT_PAIR_ERRORS = (
    "failed", "rejected", "timeout", "auth_failed",
    "busy", "bad_request", "no_permission",
)


def _redact_bt(req: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(req)
    if "pin" in out:
        out["pin"] = "***"
    return out


def _send_bt_line(sock_path: Path, req: Mapping[str, Any], timeout: float = BT_PAIR_TIMEOUT_S) -> dict[str, Any]:
    """Send one bluetooth request. Never includes a PIN in raised or returned text."""
    try:
        payload = json.dumps(dict(req), separators=(",", ":")) + "\n"
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    if len(payload.encode("utf-8")) > BT_REQUEST_MAX:
        return {"ok": False, "error": "bad_request"}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(float(timeout))
        sock.connect(str(sock_path))
        sock.sendall(payload.encode("utf-8"))
        buf = b""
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


def _bt_cli_argv(req: Mapping[str, Any]) -> list[str] | None:
    """CLI fallback. None if the request carries a PIN or has no CLI form."""
    if req.get("pin"):
        return None
    op = str(req.get("op") or "")
    if op == "pair-reply":
        return None
    argv = ["capstan-sys", "bt", op]
    addr = req.get("address")
    if op in ("pair", "connect", "disconnect", "forget"):
        if not addr:
            return None
        argv.append(str(addr))
    elif op == "scan":
        if req.get("seconds") is not None:
            argv += ["--seconds", str(int(req["seconds"]))]
        argv.append("--json")
    elif op in ("status", "paired"):
        argv.append("--json")
    elif op in ("on", "off"):
        pass
    else:
        return None
    return argv


def _bt_cli_result(proc: subprocess.CompletedProcess) -> dict[str, Any]:
    code = int(proc.returncode or 0)
    out = (proc.stdout or "").strip()
    data: dict[str, Any] = {}
    if out:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, dict):
                data = parsed
            elif isinstance(parsed, list):
                args = " ".join(str(a) for a in (proc.args or []))
                if "scan" in args:
                    data = {"scan": parsed}
                else:
                    data = {"paired": parsed}
        except json.JSONDecodeError:
            pass
    err = data.get("error")
    if not err and code != 0:
        err = "failed" if code else None
        if code != 0 and not err:
            err = "bad_request"
    if not err and code != 0:
        err = "bad_request"
    data["ok"] = err in (None, "")
    data["error"] = err
    return data


def bt_request(
    req: Mapping[str, Any],
    sock: str | Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Bluetooth verb over sys.sock. A PIN never falls back to the CLI."""
    wait = BT_PAIR_TIMEOUT_S if timeout is None else float(timeout)
    path = Path(sock) if sock else sys_sock_path()
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        try:
            return _send_bt_line(path, req, timeout=wait)
        except PermissionError:
            return {"ok": False, "error": "no_permission"}
        except OSError as exc:
            if getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
                return {"ok": False, "error": "no_permission"}
    argv = _bt_cli_argv(req)
    if argv is None:
        return {"ok": False, "error": "bad_request"}
    proc = _run(argv, runner, timeout=wait)
    return _bt_cli_result(proc)


def _as_list(res: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        val = res.get(key)
        if isinstance(val, list):
            return res
    return res


def bt_status(**kw: Any) -> dict[str, Any]:
    return bt_request({"cmd": "bluetooth", "op": "status"}, **kw)


def bt_scan(seconds: int | None = None, **kw: Any) -> dict[str, Any]:
    req: dict[str, Any] = {"cmd": "bluetooth", "op": "scan"}
    if seconds is not None:
        req["seconds"] = int(seconds)
    res = bt_request(req, **kw)
    if isinstance(res, dict) and isinstance(res.get("scan"), list):
        return res
    # A bare list was wrapped by the CLI helper; socket may return {devices: [...]}.
    if isinstance(res, dict) and isinstance(res.get("devices"), list) and "scan" not in res:
        res = dict(res)
        res["scan"] = res["devices"]
    return res


def bt_paired(**kw: Any) -> dict[str, Any]:
    res = bt_request({"cmd": "bluetooth", "op": "paired"}, **kw)
    if isinstance(res, dict) and isinstance(res.get("paired"), list):
        return res
    if isinstance(res, dict) and isinstance(res.get("devices"), list) and "paired" not in res:
        res = dict(res)
        res["paired"] = res["devices"]
    return res


def bt_pair(address: str, **kw: Any) -> dict[str, Any]:
    """Start pairing. Returns at once; the prompt arrives via radio.json."""
    return bt_request({"cmd": "bluetooth", "op": "pair", "address": str(address)}, **kw)


def bt_pair_reply(address: str, accept: bool, pin: str | None = None, **kw: Any) -> dict[str, Any]:
    """Answer a confirm/pin/display prompt. `pin` is dropped after the call."""
    req: dict[str, Any] = {
        "cmd": "bluetooth",
        "op": "pair-reply",
        "address": str(address),
        "accept": bool(accept),
    }
    if pin:
        req["pin"] = pin
    try:
        kw.setdefault("timeout", BT_PAIR_TIMEOUT_S)
        return bt_request(req, **kw)
    finally:
        req.pop("pin", None)


def bt_connect(address: str, **kw: Any) -> dict[str, Any]:
    return bt_request({"cmd": "bluetooth", "op": "connect", "address": str(address)}, **kw)


def bt_disconnect(address: str, **kw: Any) -> dict[str, Any]:
    return bt_request({"cmd": "bluetooth", "op": "disconnect", "address": str(address)}, **kw)


def bt_forget(address: str, **kw: Any) -> dict[str, Any]:
    return bt_request({"cmd": "bluetooth", "op": "forget", "address": str(address)}, **kw)


def probe_bt_pair(
    sock: str | Path | None = None,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> str:
    """Return 'available', 'unavailable', or 'denied' (EACCES on the socket)."""
    path = Path(sock) if sock else sys_sock_path()
    try:
        use_sock = path.is_socket() or path.exists()
    except OSError:
        use_sock = False
    if use_sock:
        res = bt_request({"cmd": "bluetooth", "op": "paired"}, sock=path, timeout=2.0)
        err = str(res.get("error") or "")
        if err == "no_permission":
            return "denied"
        if err.startswith("unknown request") or "unknown" in err and "pair" in err:
            return "unavailable"
        if err in {"unknown request: bluetooth", "unknown request: paired", "unknown request: pair"}:
            return "unavailable"
        if res.get("ok", True) or err in BT_PAIR_ERRORS or "paired" in res or "scan" in res:
            return "available"
        return "unavailable"
    if runner is not None:
        proc = _run(["capstan-sys"], runner, timeout=2.0)
        text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        if "bt pair" in text or "bluetooth pair" in text:
            return "available"
        return "unavailable"
    return "unavailable"
