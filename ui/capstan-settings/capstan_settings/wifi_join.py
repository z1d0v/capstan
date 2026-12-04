"""Wi-Fi join helpers: labels, list order, and error copy. No I/O."""
from __future__ import annotations

from typing import Any, Mapping

UNSUPPORTED = frozenset({"8021x", "wep"})
PASSPHRASE = frozenset({"psk", "sae"})
SECURED = frozenset({"psk", "sae", "8021x", "wep"})

ERROR_COPY = {
    "wrong_passphrase": "wrong password",
    "not_found": "network not found",
    "timeout": "timed out",
    "dhcp_failed": "could not get an address",
    "unsupported": "not supported",
    "busy": "busy, try again",
    "bad_request": "something went wrong",
    "no_permission": "no permission",
}

SECURITY_LABEL = {
    "open": "open",
    "psk": "WPA",
    "sae": "WPA3",
    "8021x": "802.1X",
    "wep": "WEP",
}


def security_of(net: Mapping[str, Any] | None) -> str:
    src = dict(net or {})
    raw = str(src.get("security") or "").strip().lower()
    if raw in SECURITY_LABEL:
        return raw
    if raw:
        return raw
    if src.get("secure") is True:
        return "psk"
    return "open"


def is_secured(sec: str) -> bool:
    return sec in SECURED or (sec not in {"", "open"})


def is_unsupported(sec: str) -> bool:
    return sec in UNSUPPORTED


def needs_passphrase(sec: str) -> bool:
    return sec in PASSPHRASE


def security_label(sec: str) -> str:
    return SECURITY_LABEL.get(sec, sec or "open")


def band_text(freq_mhz: Any) -> str:
    try:
        freq = float(freq_mhz)
    except (TypeError, ValueError):
        return ""
    if freq <= 0:
        return ""
    if freq < 3000:
        return "2.4 GHz"
    return "5 GHz"


def signal_level(dbm: Any) -> int:
    """0–3, matching the status-bar Wi-Fi arcs."""
    try:
        n = float(dbm)
    except (TypeError, ValueError):
        return 0
    if n >= -50:
        return 3
    if n >= -60:
        return 2
    if n >= -70:
        return 1
    return 0


def signal_text(dbm: Any) -> str:
    try:
        n = int(round(float(dbm)))
    except (TypeError, ValueError):
        return ""
    return f"{n} dBm"


def error_message(error: str | None) -> str:
    key = str(error or "").strip()
    if not key:
        return ""
    return ERROR_COPY.get(key, ERROR_COPY["bad_request"])


def ssid_of(net: Mapping[str, Any] | None) -> str:
    return str((net or {}).get("ssid") or "").strip()


# Field names a capstan-sys `wifi status` (or radio.json) block may use for the
# network it is on. 0.1.0-24 reports none of them (state comes from wlan0's
# operstate only, on both the ath10k_sdio and the stock wlan driver), so the
# settings app fills `ssid`/`bssid` from `iw dev wlan0 link` (see
# capstan_settings.state.refresh_wifi_link). Later capstan-sys builds can
# report any of these and win.
CONNECTED_SSID_KEYS = ("ssid", "connected_ssid", "current_ssid", "network", "connected_network", "current_network")
CONNECTED_BSSID_KEYS = ("bssid", "connected_bssid", "current_bssid")
# Per-scan-entry flags for "this is the BSS we are on" (iw prints `-- associated`).
SCAN_CONNECTED_KEYS = ("connected", "associated", "current", "in_use", "active")
CONNECTED_STATES = frozenset({"connected", "online", "associated"})


def _name_from(value: Any) -> str:
    if isinstance(value, Mapping):
        return ssid_of(value) or str(value.get("name") or "").strip()
    if isinstance(value, str):
        return value.strip()
    return ""


def is_connected_state(block: Mapping[str, Any] | None) -> bool:
    src = dict(block or {})
    state = str(src.get("state") or "").strip().lower()
    if state in CONNECTED_STATES:
        return True
    return src.get("connected") is True


def connected_ssid(block: Mapping[str, Any] | None, scan: list[Mapping[str, Any]] | None = None) -> str:
    """The SSID we are on, from whatever the status block and scan carry. "" if unknown or not connected."""
    src = dict(block or {})
    nets = [n for n in (scan if scan is not None else src.get("scan") or []) if isinstance(n, Mapping)]
    if is_connected_state(src):
        for key in CONNECTED_SSID_KEYS:
            name = _name_from(src.get(key))
            if name:
                return name
        want = ""
        for key in CONNECTED_BSSID_KEYS:
            want = str(src.get(key) or "").strip().lower()
            if want:
                break
        if want:
            for net in nets:
                if str(net.get("bssid") or "").strip().lower() == want and ssid_of(net):
                    return ssid_of(net)
    state = str(src.get("state") or "").strip().lower()
    if state in ("off", "turning-on", "partial"):
        return ""
    for net in nets:
        flagged = any(net.get(k) is True for k in SCAN_CONNECTED_KEYS) or \
            str(net.get("status") or "").strip().lower() in ("associated", "connected")
        if flagged and ssid_of(net):
            return ssid_of(net)
    return ""


def _index_by_ssid(items: list[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for raw in items:
        if not isinstance(raw, Mapping):
            continue
        name = ssid_of(raw)
        if not name:
            continue
        cur = dict(raw)
        prev = out.get(name)
        if prev is None:
            out[name] = cur
            continue
        # Keep the stronger in-range copy when the same SSID appears twice.
        try:
            new_s = float(cur.get("signal_dbm"))
        except (TypeError, ValueError):
            new_s = None
        try:
            old_s = float(prev.get("signal_dbm"))
        except (TypeError, ValueError):
            old_s = None
        if new_s is not None and (old_s is None or new_s > old_s):
            merged = dict(prev)
            merged.update(cur)
            out[name] = merged
        else:
            for key, val in cur.items():
                if key not in prev or prev[key] in (None, ""):
                    prev[key] = val
    return out


def ordered_networks(
    wifi: Mapping[str, Any] | None,
    known: list[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """(connected, known-not-connected, other in-range networks). Hidden empty SSIDs omitted."""
    block = dict(wifi or {})
    scan = [n for n in (block.get("scan") or []) if isinstance(n, Mapping)]
    known_list = [n for n in (known if known is not None else block.get("known") or []) if isinstance(n, Mapping)]
    by_scan = _index_by_ssid(scan)
    by_known = _index_by_ssid(known_list)

    connected_name = connected_ssid(block, scan)
    if not connected_name and str(block.get("state") or "").strip().lower() not in ("off", "turning-on", "partial", ""):
        for net in known_list:
            if any(net.get(k) is True for k in SCAN_CONNECTED_KEYS) and ssid_of(net):
                connected_name = ssid_of(net)
                break

    connected = None
    if connected_name:
        connected = dict(by_known.get(connected_name) or {})
        connected.update(by_scan.get(connected_name) or {})
        connected["ssid"] = connected_name
        if "security" not in connected:
            connected["security"] = security_of(block) if ssid_of(block) == connected_name else security_of(connected)
        for key in ("signal_dbm", "freq_mhz", "bssid", "ip"):
            if key not in connected or connected[key] in (None, ""):
                if block.get(key) not in (None, "") and (
                    key != "ip" or ssid_of(block) == connected_name
                ):
                    connected[key] = block.get(key)
        connected["connected"] = True
        connected["known"] = True

    known_rows: list[dict[str, Any]] = []
    seen = {connected_name} if connected_name else set()
    for name, net in by_known.items():
        if name in seen:
            continue
        row = dict(net)
        if name in by_scan:
            merged = dict(row)
            merged.update(by_scan[name])
            row = merged
        row["ssid"] = name
        row["known"] = True
        row["connected"] = False
        known_rows.append(row)
        seen.add(name)

    others: list[dict[str, Any]] = []
    for name, net in by_scan.items():
        if name in seen:
            continue
        row = dict(net)
        row["ssid"] = name
        row["known"] = bool(row.get("known"))
        row["connected"] = False
        others.append(row)
        seen.add(name)

    def sort_key(item: Mapping[str, Any]) -> tuple:
        try:
            strength = float(item.get("signal_dbm"))
            missing = False
        except (TypeError, ValueError):
            strength = 0.0
            missing = True
        return (1 if missing else 0, -strength, ssid_of(item).lower())

    known_rows.sort(key=sort_key)
    others.sort(key=sort_key)
    return connected, known_rows, others
