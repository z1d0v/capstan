# SPDX-License-Identifier: MIT
"""Which device Capstan runs on, and what it has. Imported by capstan-sys; standard library only.

The description is /usr/share/capstan/device.json (schema 1, docs/device.md), installed by the device package
(capstan-device-am2 on the Sony NW-WM1AM2). When the file is missing or unreadable, AM2 below is used, so a
system without a device package behaves exactly as Capstan did before device.json existed.

Detection reads /proc/device-tree/compatible and /proc/device-tree/model and matches them against the
description's dt_compatible (any entry) and dt_model (a substring of the model, when set). The AM2's own device
tree only says "fsl,imx8mp-evk", "fsl,imx8mp" (Sony's board files reuse NXP's EVK compatible), so dt_model
"ICX1298" is what tells it apart from any other i.MX 8M Plus board.

state: "match" (the running hardware is the described device), "mismatch" (a device tree is readable and does not
match), "unknown" (no device tree, e.g. a development host). AM2-only verbs are refused on "mismatch", and on
"unknown" only when the description is not the AM2's.

Overrides for tests and manual runs: CAPSTAN_DEVICE_JSON, CAPSTAN_DT_ROOT (or patch DEVICE_JSON / DT_ROOT)."""
from __future__ import annotations

import copy
import json
import os
import sys

DEVICE_JSON = os.environ.get("CAPSTAN_DEVICE_JSON") or "/usr/share/capstan/device.json"
DT_ROOT = os.environ.get("CAPSTAN_DT_ROOT") or "/proc/device-tree"
SCHEMA = 1
AM2_ID = "sony-nw-wm1am2"

# The NW-WM1AM2, the same values as devices/am2/capstan-device-am2/device.json (a test keeps them equal).
AM2 = {
    "schema": 1,
    "id": AM2_ID,
    "model": "NW-WM1AM2",
    "vendor": "Sony",
    "board": "icx1298",
    "soc": "NXP i.MX 8M Plus",
    "dtb": "imx8mp-icx1298",
    "dt_compatible": ["fsl,imx8mp-evk", "fsl,imx8mp"],
    "dt_model": "ICX1298",
    "display": {"width": 720, "height": 1280, "scale": 2, "rotation": 0, "connector": "DSI-1", "panel": "ST7703",
                "touch": "cyttsp5_mt", "touch_alt": ["cyttsp5"]},
    "outputs": [
        {"id": "se", "label": "3.5 mm", "kind": "analog", "jack_control": "jack status se"},
        {"id": "btl", "label": "4.4 mm balanced", "kind": "analog_balanced", "jack_control": "jack status btl"},
    ],
    "audio": {"dac": "CXD3778GF", "alsa_card": "imxaudiocxd3778"},
    "radios": {"wifi": {"chip": "QCA9377", "iface": "wlan0"},
               "bluetooth": {"chip": "QCA9377", "rfkill": "qca9377-bt"}},
    "keys": [
        {"id": "power", "code": 116, "name": "KEY_POWER", "input": "30370000.snvs:snvs-powerkey"},
        {"id": "volume_up", "code": 115, "name": "KEY_VOLUMEUP", "input": "gpio-keys"},
        {"id": "volume_down", "code": 114, "name": "KEY_VOLUMEDOWN", "input": "gpio-keys"},
        {"id": "play_pause", "code": 164, "name": "KEY_PLAYPAUSE", "input": "gpio-keys"},
        {"id": "next", "code": 163, "name": "KEY_NEXT", "input": "gpio-keys"},
        {"id": "previous", "code": 165, "name": "KEY_PREV", "input": "gpio-keys"},
    ],
    "switches": [{"id": "hold", "path": "/sys/bus/platform/devices/hold_switch/state"}],
    "battery": {"supply": "battery", "gauge": "LC709204", "charger": "bq25898-charger", "charger_chip": "BQ25898",
                "care_mode_path": "/sys/bus/i2c/devices/3-006b/care_mode", "care_default": True,
                "charge_voltage_mv": 4320, "care_charge_voltage_mv": 4208},
    "backlight": {"device": "pwm_backlight", "max": 255, "floor_pct": 5, "step_pct": 5},
    "splash": {
        "background": "/usr/share/capstan/splash/fallback-modern.pack",
        "device_line": "NW-WM1AM2",
        "logos": [],
    },
}


def _log(msg):
    print(f"capstan-device: {msg}", file=sys.stderr, flush=True)


def load(path=None):
    """The device description: device.json, or the AM2 when it is missing, unreadable or of another schema."""
    path = path or DEVICE_JSON
    try:
        with open(path, encoding="utf-8") as f:
            desc = json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(AM2)
    except (OSError, ValueError) as e:
        _log(f"{path}: {e}; using the built-in NW-WM1AM2 description")
        return copy.deepcopy(AM2)
    if not isinstance(desc, dict) or desc.get("schema") != SCHEMA or not desc.get("id"):
        _log(f"{path}: not a schema {SCHEMA} description; using the built-in NW-WM1AM2 description")
        return copy.deepcopy(AM2)
    return desc


def value(desc, section, key):
    """desc[section][key], else the AM2's value (the fallback that keeps behaviour identical)."""
    sec = desc.get(section) if isinstance(desc, dict) else None
    if isinstance(sec, dict) and sec.get(key) is not None:
        return sec[key]
    return AM2[section][key]


def output(desc, oid, key):
    """outputs[id=oid][key], else the AM2's."""
    for src in (desc.get("outputs") if isinstance(desc, dict) else None, AM2["outputs"]):
        for o in src or ():
            if isinstance(o, dict) and o.get("id") == oid and o.get(key) is not None:
                return o[key]
    return None


def input_names(desc):
    """evdev device names capstan-sys watches for activity: the key inputs, then the touch screen."""
    names = []
    for k in desc.get("keys") or AM2["keys"]:
        n = k.get("input") if isinstance(k, dict) else None
        if n and n not in names:
            names.append(n)
    touch = value(desc, "display", "touch")
    if touch and touch not in names:
        names.append(touch)
    # other evdev names of the same touch screen (AM2: upstream cyttsp5 on 6.18)
    for n in value(desc, "display", "touch_alt") or ():
        if isinstance(n, str) and n and n not in names:
            names.append(n)
    return tuple(names)


def read_dt(root=None):
    """{"compatible": [...], "model": str|None, "available": bool} from the running device tree."""
    root = root or DT_ROOT
    compat, model, seen = [], None, False
    try:
        with open(os.path.join(root, "compatible"), "rb") as f:
            compat = [c for c in f.read().decode(errors="replace").split("\0") if c]
        seen = True
    except OSError:
        pass
    try:
        with open(os.path.join(root, "model"), "rb") as f:
            model = f.read().decode(errors="replace").replace("\0", " ").strip() or None
        seen = True
    except OSError:
        pass
    return {"compatible": compat, "model": model, "available": seen}


def matches(desc, dt):
    want = [str(c) for c in (desc.get("dt_compatible") or [])]
    if not want or not any(c in dt["compatible"] for c in want):
        return False
    dm = desc.get("dt_model")
    return not dm or (dt["model"] is not None and str(dm) in dt["model"])


def detect(desc=None, root=None):
    desc = desc if desc is not None else load()
    dt = read_dt(root)
    if not dt["available"]:
        state = "unknown"
    else:
        state = "match" if matches(desc, dt) else "mismatch"
    return {
        "id": desc.get("id"),
        "model": desc.get("model"),
        "vendor": desc.get("vendor"),
        "state": state,
        "matched": state == "match",
        "dt_model": dt["model"],
        "dt_compatible": dt["compatible"],
        "description": DEVICE_JSON if os.path.exists(DEVICE_JSON) else "built-in (NW-WM1AM2)",
    }


def is_am2(info):
    if info["id"] != AM2_ID:
        return False
    return info["state"] in ("match", "unknown")


def refuse_unless_am2(what, info):
    """None when `what` may run here, else the message to refuse it with."""
    if is_am2(info):
        return None
    if info["state"] == "mismatch":
        return (f"`{what}` is only for the Sony NW-WM1AM2, and this hardware is not one "
                f"(device tree model: {info['dt_model'] or 'none'})")
    return f"`{what}` is only for the Sony NW-WM1AM2; this device is {info['model'] or info['id']} ({info['id']})"
