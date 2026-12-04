"""Bluetooth pairing helpers: labels, list order, and error copy. No I/O."""
from __future__ import annotations

from typing import Any, Mapping

KINDS = ("headphones", "speaker", "phone", "computer", "other")
AUDIO_KINDS = frozenset({"headphones", "speaker"})
KIND_ICON = {
    "headphones": "headphones",
    "speaker": "speaker",
    "phone": "phone",
    "computer": "laptop",
    "other": "bluetooth",
}
KIND_LABEL = {
    "headphones": "headphones",
    "speaker": "speaker",
    "phone": "phone",
    "computer": "computer",
    "other": "other",
}
ERROR_COPY = {
    "failed": "pairing failed",
    "rejected": "rejected",
    "timeout": "timed out",
    "auth_failed": "wrong code",
    "no_permission": "no permission",
    "busy": "busy, try again",
    "bad_request": "something went wrong",
}
AUDIO_LATER = "Bluetooth audio is coming later"
CONFIRM_PROMPT = "Does this code match on the other device?"
DISPLAY_PROMPT = "Type this code on the other device"
PAIRING_NOTE = "pairing"
SEARCHING = "searching"
SCAN_AGAIN = "scan again"
PAIRING_UNAVAILABLE = "pairing is not available yet"


def kind_of(dev: Mapping[str, Any] | None) -> str:
    raw = str((dev or {}).get("kind") or "").strip().lower()
    if raw in ("headphones", "headset", "earbuds", "earbud"):
        return "headphones"
    if raw in ("speaker", "speakers"):
        return "speaker"
    if raw in ("phone", "handset"):
        return "phone"
    if raw in ("computer", "laptop", "pc", "desktop"):
        return "computer"
    if raw in KINDS:
        return raw
    return "other"


def kind_label(kind: str) -> str:
    return KIND_LABEL.get(kind_of({"kind": kind}), "other")


def kind_icon(kind: str) -> str:
    return KIND_ICON.get(kind_of({"kind": kind}), "bluetooth")


def is_audio_kind(kind: str) -> bool:
    return kind_of({"kind": kind}) in AUDIO_KINDS


def address_of(dev: Mapping[str, Any] | None) -> str:
    return str((dev or {}).get("address") or "").strip()


def name_of(dev: Mapping[str, Any] | None) -> str:
    return str((dev or {}).get("name") or "").strip()


def display_name(dev: Mapping[str, Any] | None) -> str:
    """Name if present, otherwise the address (drawn dimmed by the renderer)."""
    return name_of(dev) or address_of(dev) or "unnamed device"


def has_name(dev: Mapping[str, Any] | None) -> bool:
    return bool(name_of(dev))


def error_message(code: str) -> str:
    return ERROR_COPY.get(str(code or "").strip(), "pairing failed")


def format_passkey(raw: Any) -> str:
    """The passkey as shown on the prompt page. Six digits get a middle space."""
    text = str(raw or "").strip()
    if text.isdigit() and len(text) == 6:
        return f"{text[:3]} {text[3:]}"
    return text


def _sort_key(dev: Mapping[str, Any]) -> tuple:
    return (0 if has_name(dev) else 1, display_name(dev).casefold(), address_of(dev))


def ordered_devices(
    paired: list | None,
    scan: list | None,
    connected: list | None = None,
) -> tuple[list[dict], list[dict]]:
    """(my devices, other devices). Connected paired devices come first."""
    connected_addrs = {str(a).strip().lower() for a in (connected or []) if a}
    mine: list[dict] = []
    seen: set[str] = set()
    for dev in paired or []:
        item = dict(dev or {})
        addr = address_of(item).lower()
        if not addr or addr in seen:
            continue
        if "connected" not in item:
            item["connected"] = addr in connected_addrs
        elif item.get("connected"):
            connected_addrs.add(addr)
        mine.append(item)
        seen.add(addr)
    mine.sort(key=lambda d: (0 if d.get("connected") else 1, *_sort_key(d)))
    others: list[dict] = []
    for dev in scan or []:
        item = dict(dev or {})
        addr = address_of(item).lower()
        if not addr or addr in seen:
            continue
        if item.get("paired"):
            continue
        others.append(item)
        seen.add(addr)
    others.sort(key=_sort_key)
    return mine, others
