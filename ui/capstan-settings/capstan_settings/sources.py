"""Backend reads for the settings pages. Worker thread only, never on a tap.

system.json (capstan-sys) and the capstan-dsp status.json are replaced
atomically (tmp + rename), so the app watches their DIRECTORIES and calls
these readers again. About and storage are read when the app starts and
each time it is shown. Nothing here writes, and nothing here returns a
serial number, UUID, mount path, label, host name or user name.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable
from capstan_ui import config as _config

Runner = Callable[..., subprocess.CompletedProcess]

SYSTEM_NAME = "system.json"
RADIO_NAME = "radio.json"
AUDIO_NAME = "audio.json"
DSP_NAME = "status.json"
PACKAGE_ORDER = (
    "capstan-player",
    "capstan-settings",
    "capstan-shell",
    "capstan-widgets",
    "capstan-ui",
    "capstan-sys",
)
LICENSE_ROOT = Path("/usr/share/licenses")
VERSION_FILE = Path("/usr/share/capstan/VERSION")


def run_dir() -> Path:
    from capstan_shell.sysctl import run_dir as _rd

    return _rd()


def system_path() -> Path:
    from capstan_shell.sysctl import system_path as _sp

    return _sp()


def dsp_dir() -> Path:
    raw = _config.get("CAPSTAN_DSP_DIR")
    if raw:
        return Path(raw).expanduser()
    return Path(f"/run/user/{os.getuid()}") / "capstan-dsp"


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def read_system(path: str | Path | None = None) -> dict[str, Any]:
    """Raw system.json. Keys are kept as published: a missing key = no row.

    One derived key: when battery_care is missing and the charger's care_mode
    (sysfs, read-only, read here in the worker, not per draw) is on, care_on: true."""
    raw = _read_json(Path(path) if path else system_path()) or {}
    if not isinstance(raw.get("battery_care"), bool):
        from capstan_ui import batterycare
        if batterycare.on(raw, sysfs=True):
            raw = {**raw, "care_on": True}
    return raw


def read_dsp(path: str | Path | None = None) -> dict[str, Any]:
    return _read_json(Path(path) if path else dsp_dir() / DSP_NAME) or {}


def read_lowpower(
    *,
    sock: str | Path | None = None,
    runner: Runner | None = None,
) -> dict[str, Any]:
    """On-demand read of Cortex-M7 low-power audio status from capstan-sys.

    Worker thread only, never called on status polls or draw paths.
    Returns {} when capstan-sys is unavailable or lacks the verb.
    """
    from capstan_shell import sysctl

    if runner is None:
        p = Path(sock) if sock is not None else sysctl.sys_sock_path()
        try:
            if not (p.is_socket() or p.exists()):
                return {}
        except OSError:
            return {}
    try:
        res = sysctl.sys_request(
            {"cmd": "dsp", "op": "lowpower", "value": "get"},
            sock=sock,
            runner=runner,
        )
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(res, dict) or not res.get("ok"):
        return {}
    lp = res.get("lowpower")
    return dict(lp) if isinstance(lp, dict) else {}


def radio_path() -> Path:
    raw = _config.get("CAPSTAN_RADIO_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / RADIO_NAME


def read_radio(path: str | Path | None = None) -> dict[str, Any]:
    """{wifi: {...}, bluetooth: {...}} from /run/capstan/radio.json (SYSTEM.md §9).

    A missing file is both radios off. This only reads the file; it never
    calls capstan-sys.
    """
    data = _read_json(Path(path) if path else radio_path()) or {}
    out: dict[str, Any] = {}
    for name in ("wifi", "bluetooth"):
        block = data.get(name)
        out[name] = dict(block) if isinstance(block, dict) else {}
    return out


# --- about -----------------------------------------------------------------


def audio_path() -> Path:
    raw = _config.get("CAPSTAN_AUDIO_STATUS")
    return Path(raw).expanduser() if raw else run_dir() / AUDIO_NAME


def read_audio(path: str | Path | None = None) -> dict[str, Any]:
    """Raw audio.json (usb_dac.gadget_enabled lives here). File only; no capstan-sys."""
    return _read_json(Path(path) if path else audio_path()) or {}


def read_battery_drain(
    *,
    sock: str | Path | None = None,
    runner: Runner | None = None,
) -> dict[str, Any]:
    """On-demand query of capstan-sys's in-memory battery drain telemetry ring.

    Worker thread only, never called on battery-status polls or draw paths.
    Returns {} when capstan-sys is unavailable or lacks the verb.
    """
    from capstan_shell import sysctl

    if runner is None:
        p = Path(sock) if sock is not None else sysctl.sys_sock_path()
        try:
            if not (p.is_socket() or p.exists()):
                return {}
        except OSError:
            return {}
    try:
        res = sysctl.sys_request(
            {"cmd": "battery", "op": "drain", "reset": False},
            sock=sock,
            runner=runner,
        )
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(res, dict) or not res.get("ok"):
        return {}
    return res



def read_sys_device(runner: Runner | None = None) -> dict[str, Any] | None:
    """{id, model, vendor, ...} from `capstan-sys device --json`, or None.

    Tests inject `runner`. The default runner is only used from the worker
    thread in read_about, never from a draw path.
    """
    run = runner or subprocess.run
    try:
        proc = run(
            ["capstan-sys", "device", "--json"],
            check=False, capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.SubprocessError, TypeError):
        return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    try:
        data = json.loads(proc.stdout or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not (data.get("model") or data.get("vendor") or data.get("id")):
        return None
    return data


def device_identity(runner: Runner | None = None) -> dict[str, str]:
    """Vendor / model / id for About: capstan-sys if it answers, else device.json."""
    from capstan_ui.device import identity as file_identity

    sysinfo = read_sys_device(runner)
    if sysinfo is not None:
        ident = file_identity()
        return {
            "id": str(sysinfo.get("id") or ident["id"]),
            "vendor": str(sysinfo.get("vendor") or ident["vendor"]),
            "model": str(sysinfo.get("model") or ident["model"]),
        }
    return file_identity()


def format_uptime(seconds: float | None) -> str | None:
    if seconds is None or seconds < 0:
        return None
    m = int(seconds // 60)
    d, rem = divmod(m, 1440)
    h, mins = divmod(rem, 60)
    if d:
        return f"{d} d {h} h"
    if h:
        return f"{h} h {mins} min"
    return f"{mins} min"


def parse_pacman_q(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].startswith("capstan-"):
            out[parts[0]] = parts[1]
    return out


def compositor_name(env: dict[str, str] | None = None) -> str | None:
    """Running compositor from the session environment (no privileged call)."""
    env = dict(os.environ if env is None else env)
    if env.get("SWAYSOCK"):
        return "sway"
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    rt = env.get("XDG_RUNTIME_DIR")
    if rt:
        try:
            names = os.listdir(rt)
        except OSError:
            names = []
        if any(n.startswith("sway-ipc.") for n in names):
            return "sway"
        if "hypr" in names:
            return "hyprland"
    return None


def licence_id(text: str) -> str:
    head = (text or "")[:400]
    if re.search(r"\bMIT License\b|Permission is hereby granted, free of charge", head + text[:1200]):
        return "MIT"
    if "GNU GENERAL PUBLIC LICENSE" in head:
        return "GPL"
    if "Creative Commons" in head or "CC0" in head:
        return "CC0"
    return "see text"


def read_licences(root: Path = LICENSE_ROOT, names: list[str] | None = None) -> list[dict[str, str]]:
    out = []
    for pkg in names or list(PACKAGE_ORDER):
        f = root / pkg / "LICENSE"
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        out.append({"package": pkg, "id": licence_id(text), "text": text.strip()})
    return out


def read_about(
    runner: Runner | None = None,
    *,
    model_file: Path = Path("/proc/device-tree/model"),
    uptime_file: Path = Path("/proc/uptime"),
    version_file: Path = VERSION_FILE,
    licence_root: Path = LICENSE_ROOT,
) -> dict[str, Any]:
    about: dict[str, Any] = {}
    ident = device_identity(runner)
    about["id"] = ident.get("id") or None
    about["vendor"] = ident.get("vendor") or None
    about["model"] = ident.get("model") or None
    try:
        about["capstan"] = version_file.read_text(encoding="utf-8").strip().split()[0]
    except (OSError, IndexError):
        about["capstan"] = None
    try:
        about["kernel"] = os.uname().release
    except Exception:
        about["kernel"] = None
    try:
        about["uptime"] = format_uptime(float(uptime_file.read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        about["uptime"] = None
    about["compositor"] = compositor_name()
    pkgs: dict[str, str] = {}
    try:
        run = runner or subprocess.run
        proc = run(["pacman", "-Q"], check=False, capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            pkgs = parse_pacman_q(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        pkgs = {}
    about["packages"] = [(n, pkgs[n]) for n in PACKAGE_ORDER if n in pkgs]
    if not about.get("capstan"):
        # No /usr/share/capstan/VERSION on the device: use the installed capstan-ui version.
        about["capstan"] = pkgs.get("capstan-ui") or None
    about["licences"] = read_licences(licence_root)
    return about


# --- storage ---------------------------------------------------------------

def _vfs(path: Path | str) -> dict[str, int] | None:
    try:
        st = os.statvfs(str(path))
    except OSError:
        return None
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    if total <= 0:
        return None
    return {"total": int(total), "free": int(free), "used": int(total - st.f_bfree * st.f_frsize)}


def music_card_root() -> Path | None:
    try:
        from capstan_library.paths import music_card_path
    except Exception:
        return None
    try:
        return music_card_path()
    except Exception:
        return None


def read_storage(root: str | Path = "/", card: Path | None | str = "auto") -> dict[str, Any]:
    """Sizes only. The card's mount path, UUID and label never leave here."""
    out: dict[str, Any] = {"internal": _vfs(root)}
    path = music_card_root() if card == "auto" else card
    out["microsd"] = _vfs(path) if path else None
    return out


def probe_display(runner: Runner | None = None) -> bool:
    """True if `capstan-sys display status` answers (always-on can work)."""
    try:
        from capstan_shell.displayctl import display_status

        return display_status(runner) is not None
    except Exception:
        return False
