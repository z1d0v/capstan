"""The device description at /usr/share/capstan/device.json (schema 1).

Shared UI packages read this instead of assuming the Sony NW-WM1AM2.
The file is optional: when it is missing, unreadable, or not schema 1,
the built-in AM2 values are used, so a system without a device package
behaves as before. A missing key on a valid description also falls back
to the AM2 value, except that an explicit empty or partial list (outputs,
radios, keys, switches) is taken as-is — a radio or jack the file leaves
out is not filled in from the AM2.

CAPSTAN_DEVICE_JSON overrides the path (tests and development). load()
reads the file once and caches it; reset() drops the cache.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from capstan_ui import config as _config

DEFAULT_PATH = Path("/usr/share/capstan/device.json")
SCHEMA = 1
FALLBACK_ID = "sony-nw-wm1am2"

# Same values as devices/am2/capstan-device-am2/device.json (a test keeps
# them equal when that file is on this machine).
AM2: dict[str, Any] = {
    "schema": 1,
    "id": FALLBACK_ID,
    "model": "NW-WM1AM2",
    "vendor": "Sony",
    "board": "icx1298",
    "soc": "NXP i.MX 8M Plus",
    "dtb": "imx8mp-icx1298",
    "dt_compatible": ["fsl,imx8mp-evk", "fsl,imx8mp"],
    "dt_model": "ICX1298",
    "display": {
        "width": 720, "height": 1280, "scale": 2, "rotation": 0,
        "connector": "DSI-1", "panel": "ST7703", "touch": "cyttsp5",
    },
    "outputs": [
        {"id": "se", "label": "3.5 mm", "kind": "analog", "jack_control": "jack status se"},
        {"id": "btl", "label": "4.4 mm balanced", "kind": "analog_balanced", "jack_control": "jack status btl"},
    ],
    "audio": {"dac": "CXD3778GF", "alsa_card": "imxaudiocxd3778"},
    "radios": {
        "wifi": {"chip": "QCA9377", "iface": "wlan0"},
        "bluetooth": {"chip": "QCA9377", "rfkill": "qca9377-bt"},
    },
    "keys": [
        {"id": "power", "code": 116, "name": "KEY_POWER", "input": "30370000.snvs:snvs-powerkey"},
        {"id": "volume_up", "code": 115, "name": "KEY_VOLUMEUP", "input": "gpio-keys"},
        {"id": "volume_down", "code": 114, "name": "KEY_VOLUMEDOWN", "input": "gpio-keys"},
        {"id": "play_pause", "code": 164, "name": "KEY_PLAYPAUSE", "input": "gpio-keys"},
        {"id": "next", "code": 163, "name": "KEY_NEXT", "input": "gpio-keys"},
        {"id": "previous", "code": 165, "name": "KEY_PREV", "input": "gpio-keys"},
    ],
    "switches": [{"id": "hold", "path": "/sys/bus/platform/devices/hold_switch/state"}],
    "battery": {
        "supply": "battery", "gauge": "LC709204", "charger": "bq25898-charger",
        "charger_chip": "BQ25898",
        "care_mode_path": "/sys/bus/i2c/devices/3-006b/care_mode",
        "care_default": True,
        "charge_voltage_mv": 4320, "care_charge_voltage_mv": 4208,
    },
    "backlight": {"device": "pwm_backlight", "max": 255, "floor_pct": 5, "step_pct": 5},
    "splash": {
        "background": "/usr/share/capstan/splash/fallback-modern.pack",
        "device_line": "NW-WM1AM2",
        "logos": [],
    },
}

# Route ids that are not jack outputs in device.json (USB host / gadget).
USB_ROUTE_LABELS = {"usb": "USB", "usb_gadget": "USB DAC"}

_cache: dict[str, Any] | None = None
_cache_key: str | None = None


def device_json_path() -> Path:
    raw = (_config.get("CAPSTAN_DEVICE_JSON") or "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_PATH


def reset() -> None:
    """Drop the cached description. Tests call this after changing the path."""
    global _cache, _cache_key
    _cache = None
    _cache_key = None


def load(path: str | os.PathLike | None = None, *, reload: bool = False) -> dict[str, Any]:
    """The device description, or a copy of the built-in AM2 fallback."""
    global _cache, _cache_key
    key = str(Path(path) if path is not None else device_json_path())
    if not reload and _cache is not None and _cache_key == key:
        return _cache
    desc = _read(Path(key))
    _cache, _cache_key = desc, key
    return desc


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return copy.deepcopy(AM2)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"capstan-device: {path}: {exc}; using the built-in NW-WM1AM2 description",
              file=sys.stderr, flush=True)
        return copy.deepcopy(AM2)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not data.get("id"):
        print(f"capstan-device: {path}: not a schema {SCHEMA} description; "
              "using the built-in NW-WM1AM2 description",
              file=sys.stderr, flush=True)
        return copy.deepcopy(AM2)
    return data


def device_id(desc: Mapping[str, Any] | None = None) -> str:
    d = desc if desc is not None else load()
    return str((d or {}).get("id") or FALLBACK_ID)


def is_am2(desc: Mapping[str, Any] | None = None) -> bool:
    return device_id(desc) == FALLBACK_ID


def vendor(desc: Mapping[str, Any] | None = None) -> str:
    d = desc if desc is not None else load()
    raw = (d or {}).get("vendor")
    return str(raw) if raw else str(AM2["vendor"])


def model(desc: Mapping[str, Any] | None = None) -> str:
    d = desc if desc is not None else load()
    raw = (d or {}).get("model")
    return str(raw) if raw else str(AM2["model"])


def show_battery_care(desc: Mapping[str, Any] | None = None) -> bool:
    """Battery care is an AM2 verb. Hidden on any other device id."""
    return is_am2(desc)


def display(desc: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Display object with AM2 defaults for any missing field."""
    d = desc if desc is not None else load()
    src = (d or {}).get("display") if isinstance(d, Mapping) else None
    out = dict(AM2["display"])
    if isinstance(src, Mapping):
        for key, val in src.items():
            if val is not None:
                out[key] = val
    return out


def display_width(desc: Mapping[str, Any] | None = None) -> int:
    return int(display(desc).get("width") or AM2["display"]["width"])


def display_height(desc: Mapping[str, Any] | None = None) -> int:
    return int(display(desc).get("height") or AM2["display"]["height"])


def display_scale(desc: Mapping[str, Any] | None = None) -> float:
    try:
        return float(display(desc).get("scale") or AM2["display"]["scale"])
    except (TypeError, ValueError):
        return float(AM2["display"]["scale"])


def display_rotation(desc: Mapping[str, Any] | None = None) -> int:
    try:
        return int(display(desc).get("rotation") or 0)
    except (TypeError, ValueError):
        return 0


def _listed(desc: Mapping[str, Any] | None, key: str) -> Any:
    """Return desc[key] when the key is present, else the AM2 value."""
    d = desc if desc is not None else load()
    if isinstance(d, Mapping) and key in d:
        return d[key]
    return AM2[key]


def outputs(desc: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    raw = _listed(desc, "outputs")
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping) and item.get("id"):
                out.append(dict(item))
    return out


def has_output(oid: str, desc: Mapping[str, Any] | None = None) -> bool:
    return any(o.get("id") == oid for o in outputs(desc))


def output_label(oid: str, desc: Mapping[str, Any] | None = None) -> str | None:
    """Label for an outputs[] id, or the USB route labels, or None."""
    if oid in USB_ROUTE_LABELS:
        return USB_ROUTE_LABELS[oid]
    for item in outputs(desc):
        if item.get("id") == oid:
            label = item.get("label")
            return str(label) if label else None
    return None


def radios(desc: Mapping[str, Any] | None = None) -> dict[str, Any]:
    raw = _listed(desc, "radios")
    if not isinstance(raw, Mapping):
        return {}
    return {str(k): dict(v) if isinstance(v, Mapping) else v for k, v in raw.items()}


def has_radio(name: str, desc: Mapping[str, Any] | None = None) -> bool:
    return name in radios(desc)


def has_any_radio(desc: Mapping[str, Any] | None = None) -> bool:
    return bool(radios(desc))


def keys(desc: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    raw = _listed(desc, "keys")
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping) and item.get("id"):
                out.append(dict(item))
    return out


def has_key(kid: str, desc: Mapping[str, Any] | None = None) -> bool:
    return any(k.get("id") == kid for k in keys(desc))


def key(kid: str, desc: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    for item in keys(desc):
        if item.get("id") == kid:
            return item
    return None


# Short names used in help copy, keyed by the device.json key id.
_KEY_HELP_NAMES = {
    "power": "power",
    "volume_up": "volume up",
    "volume_down": "volume down",
    "play_pause": "play/pause",
    "next": "next",
    "previous": "previous",
}


def key_help_name(kid: str, desc: Mapping[str, Any] | None = None) -> str | None:
    """Human name for a hardware key, or None if this device has no such key."""
    if not has_key(kid, desc):
        return None
    item = key(kid, desc) or {}
    label = item.get("label") or item.get("help")
    if label:
        return str(label)
    return _KEY_HELP_NAMES.get(kid, str(item.get("name") or kid).replace("KEY_", "").lower().replace("_", " "))


def key_help_names(desc: Mapping[str, Any] | None = None) -> list[str]:
    """Help names for every key this device lists, in device.json order."""
    names: list[str] = []
    for item in keys(desc):
        n = key_help_name(str(item.get("id")), desc)
        if n:
            names.append(n)
    return names


def switches(desc: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    raw = _listed(desc, "switches")
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping) and item.get("id"):
                out.append(dict(item))
    return out


def switch_path(sid: str, desc: Mapping[str, Any] | None = None) -> str | None:
    for item in switches(desc):
        if item.get("id") == sid:
            path = item.get("path")
            return str(path) if path else None
    return None


def hold_path(desc: Mapping[str, Any] | None = None) -> str | None:
    return switch_path("hold", desc)


def identity(desc: Mapping[str, Any] | None = None) -> dict[str, str]:
    """vendor / model / id for the About page."""
    d = desc if desc is not None else load()
    return {
        "id": device_id(d),
        "vendor": vendor(d),
        "model": model(d),
    }
