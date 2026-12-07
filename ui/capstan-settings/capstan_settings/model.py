"""Row models for the settings pages. Pure functions: no I/O, no GTK.

A row whose backend field is missing (or null) is not built at all, so the
page simply has no row for it. The one exception is an 802.1X or WEP network
on the Wi-Fi join list, which is drawn greyed with a 'not supported' note.
Labels are lowercase; values that are user choices are marked `selected`
(drawn gold).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .pages import HUB, radio_settings_enabled
from .pages import NO_HOME_NOTE as NO_HOME_NOTE  # re-exported: home_rows callers and tests

TIMEOUT_CHOICES = (30, 60, 120, 300, 600, 0)


@dataclass(frozen=True)
class Row:
    id: str
    label: str
    kind: str = "value"          # value | nav | toggle | slider | choice | section
    value: str = ""
    on: bool = False
    selected: bool = False
    help: str = ""               # help topic, '' = no '?'
    target: str = ""             # page id, or "link:sound", "licence:<pkg>"
    pct: int = 0
    detail: str = ""             # dim help line under the label; not a help sheet
    footer: str = ""            # extra dim lines under a USB group (unplug note)
    status: str = ""            # in-pad / under-label link state; empty if off or unknown
    disabled: bool = False      # 802.1X / WEP rows; drawn dim, not tappable
    dimmed: bool = False        # same disabled look, still tappable (auto turn-off while the radio is off)

    @property
    def chevron(self) -> bool:
        if self.disabled:
            return False
        if self.kind in ("nav", "brand"):
            return True
        if self.kind == "wifi-net" and self.target == "wireless/wifi/detail":
            return True
        return self.kind == "bt-dev" and self.target == "wireless/bluetooth/detail"


def section(rid: str, title: str) -> Row:
    return Row(rid, title, kind="section")


def _has(src: Mapping[str, Any], key: str) -> bool:
    return key in src and src[key] is not None


# --- formatting ------------------------------------------------------------

def timeout_text(seconds: int) -> str:
    s = int(seconds)
    if s <= 0:
        return "never"
    if s < 60:
        return f"{s} s"
    if s % 60 == 0:
        return f"{s // 60} min"
    return f"{s} s"


def minutes_text(minutes: int) -> str:
    m = max(0, int(minutes))
    if m >= 600:
        return f"about {round(m / 60)} h"
    h, mins = divmod(m, 60)
    if h and mins:
        return f"about {h} h {mins} min"
    if h:
        return f"about {h} h"
    return f"about {mins} min"


def mah_text(uah: int) -> str:
    return f"{int(round(int(uah) / 1000)):,} mAh"


def gb_text(n: int) -> str:
    return f"{n / 1e9:.1f} GB"


def pct_text(used: int, total: int) -> str:
    return f"{int(round(100 * used / total))}% used" if total else ""


def brightness_pct(sys: Mapping[str, Any]) -> int:
    try:
        b, m = int(sys["brightness"]), int(sys.get("brightness_max") or 255)
    except (KeyError, TypeError, ValueError):
        return 0
    return int(round(100 * max(0, b) / max(1, m)))


def battery_state_text(sys: Mapping[str, Any]) -> str | None:
    status = str(sys.get("battery_status") or "").strip().lower()
    if not status:
        return None
    if status == "not charging" and sys.get("plugged"):
        return "plugged in, not charging"
    return status


def timeout_selected(sys: Mapping[str, Any]) -> int | None:
    if not _has(sys, "screen_timeout_s"):
        return None
    if sys.get("screen_timeout_enabled") is False:
        return 0
    try:
        return max(0, int(sys["screen_timeout_s"]))
    except (TypeError, ValueError):
        return None




ISO3166_TAB = Path("/usr/share/zoneinfo/iso3166.tab")
_COUNTRY_NAMES: dict[str, str] | None = None
_FALLBACK_COUNTRIES = {
    "AU": "Australia", "AT": "Austria", "BE": "Belgium", "BR": "Brazil",
    "CA": "Canada", "CN": "China", "CZ": "Czech Republic", "DK": "Denmark",
    "FI": "Finland", "FR": "France", "DE": "Germany", "GR": "Greece",
    "HK": "Hong Kong", "HU": "Hungary", "IN": "India", "IE": "Ireland",
    "IL": "Israel", "IT": "Italy", "JP": "Japan", "KR": "Korea (South)",
    "MX": "Mexico", "NL": "Netherlands", "NZ": "New Zealand", "NO": "Norway",
    "PL": "Poland", "PT": "Portugal", "SG": "Singapore", "ES": "Spain",
    "SE": "Sweden", "CH": "Switzerland", "TW": "Taiwan", "TH": "Thailand",
    "TR": "Turkey", "GB": "United Kingdom", "US": "United States",
    "ZA": "South Africa",
}


def load_countries() -> dict[str, str]:
    """ISO 3166 alpha-2 names, same table capstan-sys checks, sorted by name."""
    global _COUNTRY_NAMES
    if _COUNTRY_NAMES is not None:
        return _COUNTRY_NAMES
    names: dict[str, str] = {}
    try:
        for line in ISO3166_TAB.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            code, _, label = line.partition("\t")
            code, label = code.strip().upper(), label.strip()
            if len(code) == 2 and code.isalpha() and label:
                names[code] = label
    except OSError:
        names = dict(_FALLBACK_COUNTRIES)
    if not names:
        names = dict(_FALLBACK_COUNTRIES)
    _COUNTRY_NAMES = dict(sorted(names.items(), key=lambda kv: kv[1].casefold()))
    return _COUNTRY_NAMES


def country_code(raw: Any) -> str:
    """Normalise a capstan-sys country value: '00' (world), 'auto', or a CC."""
    text = str(raw or "").strip()
    if not text or text.lower() in {"world"}:
        return "00"
    if text.lower() == "auto":
        return "auto"
    return text.upper()


def country_name(code: Any, *, names: Mapping[str, str] | None = None) -> str:
    cc = country_code(code)
    if cc in {"00", "AUTO", "auto"}:
        return "world"
    table = names if names is not None else load_countries()
    return table.get(cc, cc)


def country_row_value(wifi: Mapping[str, Any] | None) -> str:
    return country_name((wifi or {}).get("country"))


def signal_bars(dbm: float | int | None) -> int:
    """Map dBm (Wi-Fi signal or BT RSSI) to 0–4 bars."""
    if dbm is None:
        return 0
    try:
        n = float(dbm)
    except (TypeError, ValueError):
        return 0
    if n >= -50:
        return 4
    if n >= -60:
        return 3
    if n >= -70:
        return 2
    if n >= -80:
        return 1
    return 0


def network_label(ssid: str | None) -> str:
    name = (ssid or "").strip()
    return name if name else "hidden network"


def device_label(name: str | None, address: str | None) -> str:
    text = (name or "").strip()
    if text:
        return text
    addr = (address or "").strip()
    return addr if addr else "unnamed device"


def radio_state_text(block: Mapping[str, Any] | None) -> str:
    """Short status for a nav row or a turning-on note."""
    st = str((block or {}).get("state") or "off").strip().lower()
    if st == "connected":
        return "connected"
    if st == "turning-on":
        return "turning on"
    if st == "partial":
        return "needs reset"
    if st in ("on", "ready", "disconnected", "scanning", "connecting", "failed"):
        return "on"
    if (block or {}).get("enabled"):
        # Remembered on, but the radio is not up yet (or just flipped).
        return "on" if st != "off" else "off"
    return "off"


def wireless_summary(radio: Mapping[str, Any] | None) -> str:
    from capstan_ui.device import has_radio
    from .wifi_join import connected_ssid

    radio = radio or {}
    wifi_block = radio.get("wifi") or {}
    wifi = radio_state_text(wifi_block) if has_radio("wifi") else ""
    bt = radio_state_text(radio.get("bluetooth") or {}) if has_radio("bluetooth") else ""
    parts = []
    if wifi in ("on", "connected", "needs reset", "turning on"):
        ssid = connected_ssid(wifi_block) if wifi == "connected" else ""
        if ssid:
            parts.append(ssid)
        else:
            parts.append("connected" if wifi == "connected" and bt in ("off", "") else "wi-fi")
    if bt in ("on", "needs reset", "turning on"):
        parts.append("bluetooth")
    return ", ".join(parts) if parts else "off"


def usb_summary(usb: Mapping[str, Any] | None) -> str:
    """Hub value: 'off', 'data', 'DAC', or 'data, DAC'."""
    usb = usb or {}
    parts = []
    if usb.get("data"):
        parts.append("data")
    if usb.get("dac"):
        parts.append("DAC")
    return ", ".join(parts) if parts else "off"


def usb_available(usb: Mapping[str, Any] | None) -> bool:
    """True when at least one USB verb/field is available to show."""
    usb = usb or {}
    return bool(usb.get("data_available") or usb.get("dac_available"))


USB_DATA_DETAIL = "USB data: a computer link for SSH and logs"
USB_DAC_DETAIL = "USB DAC: the player plays the computer's audio"
USB_HELP_LEADS = ("USB data:", "USB DAC:")


def usb_help_lead(text: str) -> tuple[str, str]:
    """Split a USB help paragraph into the bright lead-in title and the rest."""
    raw = text or ""
    for lead in USB_HELP_LEADS:
        if raw.startswith(lead):
            return lead, raw[len(lead):]
    return "", raw


def usb_link_status(usb: Mapping[str, Any] | None) -> str:
    """Link state for the armed USB mode. Empty when both are off or cable is unknown."""
    usb = usb or {}
    armed = bool(usb.get("data") or usb.get("dac"))
    if not armed:
        return ""
    if "cable" not in usb or usb.get("cable") is None:
        return ""
    active = bool(
        (usb.get("data") and usb.get("data_active"))
        or (usb.get("dac") and usb.get("dac_active"))
        or usb.get("connected")
    )
    if active:
        return "connected"
    if usb.get("cable") is False:
        return "plug in a cable"
    return "waiting for computer"


def usb_row_status(usb: Mapping[str, Any] | None, target: str) -> str:
    """Status shown on one control. Off or unknown modes stay blank."""
    usb = usb or {}
    if not usb.get(target):
        return ""
    return usb_link_status(usb)


def usb_footer_text(usb: Mapping[str, Any] | None) -> str:
    """No under-help footer; link state lives on the on control."""
    return ""


def usb_rows(usb: Mapping[str, Any] | None) -> list[Row]:
    """USB page. Missing verbs (old capstan-sys) omit the row entirely."""
    usb = usb or {}
    rows: list[Row] = []
    if usb.get("data_available"):
        rows.append(Row(
            "usb-data", "usb data", kind="toggle",
            on=bool(usb.get("data")), detail=USB_DATA_DETAIL,
            status=usb_row_status(usb, "data"),
        ))
    if usb.get("dac_available"):
        rows.append(Row(
            "usb-dac", "usb dac", kind="toggle",
            on=bool(usb.get("dac")), detail=USB_DAC_DETAIL,
            status=usb_row_status(usb, "dac"),
        ))
    return rows


# --- pages -----------------------------------------------------------------

def hub_rows(
    sys: Mapping[str, Any],
    *,
    dsp: Mapping[str, Any] | None = None,
    theme_name: str | None = None,
    storage: Mapping[str, Any] | None = None,
    about: Mapping[str, Any] | None = None,
    radio: Mapping[str, Any] | None = None,
    usb: Mapping[str, Any] | None = None,
    stream: Mapping[str, Any] | None = None,
    home: Mapping[str, Any] | None = None,
) -> list[Row]:
    dsp = dsp or {}
    sound = ""
    if "bitperfect" in dsp:
        sound = "bit-perfect" if dsp.get("bitperfect") else "DSP on"
    # Best-practice DAP grouping: Audio & Streaming -> Connectivity (Wireless, USB) ->
    # Screen & Personalization (Display, Theme, Home screen) -> Device (Battery, Storage) -> About.
    rows = [
        Row("sound", "sound", kind="nav", value=sound, target="link:sound"),
    ]
    if stream and stream.get("available"):
        rows.append(Row("streaming", "streaming", kind="nav", value=streaming_summary(stream),
                        target="streaming"))
    if radio_settings_enabled():
        from capstan_ui.device import has_any_radio
        if has_any_radio():
            summary = wireless_summary(radio)
            rows.append(Row("wireless", "wireless", kind="nav", value=summary,
                            selected=(summary != "off"), target="wireless"))
    if usb_available(usb):
        summary = usb_summary(usb)
        rows.append(Row("usb", "usb", kind="nav", value=summary,
                        selected=(summary != "off"), target="usb"))
    boot_player = bool(isinstance(home, Mapping) and home.get("boot_to_player"))
    rows += [
        Row("display", "display", kind="nav", target="display"),
        Row("theme", "theme", kind="nav", value=theme_name or "", selected=bool(theme_name), target="theme"),
        Row("home", "home screen", kind="nav",
            value="starts in player" if boot_player else "", selected=boot_player, target="home"),
        Row("battery", "battery", kind="nav",
            value=f"{int(sys['battery_pct'])}%" if _has(sys, "battery_pct") else "", target="battery"),
    ]
    st = storage or {}
    vol = st.get("microsd") or st.get("internal")
    rows.append(Row("storage", "storage", kind="nav",
                    value=pct_text(vol["used"], vol["total"]) if vol else "", target="storage"))
    # About is its own last group: Capstan emblem, "<model> \u00b7 Capstan", grey version.
    a = about or {}
    ver = a.get("capstan")
    rows.append(Row("gap", "", kind="gap"))
    rows.append(Row("about", f"{a.get('model') or 'NW-WM1AM2'} \u00b7 Capstan", kind="brand",
                    value=f"Version {ver}" if ver else "", target="about"))
    return rows


def display_rows(
    sys: Mapping[str, Any],
    *,
    always_on: bool,
    display_available: bool | None,
    brightness_drag: int | None = None,
    cover_match: bool | None = None,
) -> list[Row]:
    rows: list[Row] = []
    if _has(sys, "brightness") and _has(sys, "brightness_max"):
        pct = brightness_pct(sys) if brightness_drag is None else int(brightness_drag)
        rows.append(Row("brightness", "brightness", kind="slider", value=f"{pct}%", pct=pct, selected=True))
    sel = timeout_selected(sys)
    if sel is not None:
        rows.append(Row("timeout", "screen timeout", kind="nav", value=timeout_text(sel),
                        selected=True, target="display/timeout"))
    if display_available:
        rows.append(Row("always-on", "always-on screen", kind="toggle", on=bool(always_on), help="always-on"))
    if cover_match is not None:  # only themes that offer it (modern): capstan_ui.playerprefs
        rows.append(Row("cover-match", "match background to cover", kind="toggle", on=bool(cover_match),
                        help="cover-match"))
    return rows


# A theme without a home screen (modern): the page says so (NO_HOME_NOTE, the subtitle, from
# pages) instead of showing a switch that is stuck on and greyed out (sh55: "doesn't look good").
# The library stats widget left the home in 0.8.0: its counts are on the home's Library
# row, which always shows, so the only hideable widget is the audio player (Now playing).
HOME_WIDGET_ROWS = (("nowplaying", "audio player"),)


def home_rows(home: Mapping[str, Any] | None) -> list[Row]:
    """Home screen page: hideable widgets, then the startup option.

    The Library / Streaming rows have no row: they are always on home so
    the player stays reachable. Missing keys read as the defaults (widgets on, boot
    to player off). A theme with no home screen gets a read-only startup row
    (the player always opens) and a link to the theme page instead."""
    home = home or {}
    widgets = home.get("widgets") or {}
    if home.get("has_home") is False:
        return [section("s-startup", "at startup:"),
                Row("boot-to-player", "opens at startup", value="player"),
                section("s-widgets", "home screen widgets:"),
                Row("home-theme", "pick a theme with a home screen", kind="nav", target="theme")]
    # Startup preference first so booting directly to the player is immediately visible.
    rows = [
        section("s-startup", "at startup:"),
        Row("boot-to-player", "open player at startup", kind="toggle",
            on=bool(home.get("boot_to_player", False)), help="boot-to-player"),
        section("s-widgets", "widgets visibility:"),
    ]
    for kind, label in HOME_WIDGET_ROWS:
        rows.append(Row(f"home-{kind}", label, kind="toggle", on=bool(widgets.get(kind, True)),
                        help=f"home-{kind}"))
    return rows


def timeout_rows(sys: Mapping[str, Any]) -> list[Row]:
    sel = timeout_selected(sys)
    if sel is None:
        return []
    choices = list(TIMEOUT_CHOICES)
    if sel not in choices:
        choices.insert(-1, sel)
        choices = sorted([c for c in choices if c], key=int) + [0]
    return [Row(f"timeout:{n}", timeout_text(n), kind="choice", selected=(n == sel)) for n in choices]


# Battery page state while Battery Care holds a plugged-in battery at its limit.
CARE_HELD_STATE = "charged (Battery Care)"
DIRECT_DC_STATE = "Direct DC (USB power)"
DIRECT_DC_TOPUP_STATE = "charging (Direct DC top-up)"


def battery_rows(sys: Mapping[str, Any], *, lowpower: Mapping[str, Any] | None = None,
                 drain: Mapping[str, Any] | None = None) -> list[Row]:
    status: list[Row] = []
    if _has(sys, "battery_pct"):
        status.append(Row("level", "level", value=f"{int(sys['battery_pct'])}%"))
    from capstan_ui import batterycare
    # Follows the Battery Care setting (battery_care; a pending toggle is already in
    # effective_system), the status bar's rule. Without the field, care_on from
    # sources.read_system carries the read-only care_mode fallback.
    care = batterycare.on(sys) if isinstance(sys.get("battery_care"), bool) else bool(sys.get("care_on"))
    direct_dc = sys.get("direct_dc") is True
    direct_dc_topup = bool(sys.get("direct_dc_topup"))
    direct_dc_active = bool(sys.get("direct_dc_active", direct_dc and not direct_dc_topup))
    plugged = sys.get("plugged") is not False
    state = battery_state_text(sys)
    held = state == "full" and care and plugged
    if direct_dc and plugged and direct_dc_topup:
        status.append(Row("state", "state", value=DIRECT_DC_TOPUP_STATE))
    elif direct_dc and plugged and direct_dc_active:
        status.append(Row("state", "state", value=DIRECT_DC_STATE))
    elif held:
        # Held at the care limit (4.208 V, about 88 % on the AM2's gauge): say so instead of
        # "Full 88%", which reads like a fault. No note under it.
        status.append(Row("state", "state", value=CARE_HELD_STATE))
    elif state:
        status.append(Row("state", "state", value=state))
    if care and not held and not (direct_dc and plugged):
        # Held at the limit, the state row already says it.
        status.append(Row("care-held", batterycare.TEXT))
    if sys.get("charging") and _has(sys, "time_to_full_min"):
        status.append(Row("time", "time to full", value=minutes_text(sys["time_to_full_min"])))
    elif not sys.get("charging") and _has(sys, "time_to_empty_min"):
        status.append(Row("time", "time left", value=minutes_text(sys["time_to_empty_min"])))
    charging: list[Row] = []
    # Missing field = capstan-sys has no battery care verb yet: unavailable, not off.
    # The verb itself is AM2-only (device id sony-nw-wm1am2).
    from capstan_ui.device import show_battery_care
    if show_battery_care() and isinstance(sys.get("battery_care"), bool):
        charging.append(Row("battery-care", "battery care", kind="toggle",
                            on=bool(sys["battery_care"]), help="battery-care"))
    if show_battery_care() and isinstance(sys.get("direct_dc"), bool):
        charging.append(Row("direct-dc", "Direct DC", kind="toggle",
                            on=bool(sys["direct_dc"]), help="direct-dc"))
    power_saving: list[Row] = []
    if isinstance(lowpower, Mapping) and lowpower.get("available") is True:
        lp_on = lowpower.get("mode") == "screen-off"
        sleep_s = int(lowpower.get("sleep_s") or 0)
        lp_detail = (
            "Cortex-M7 · screen-off + light sleep"
            if sleep_s > 0
            else "Cortex-M7 · screen-off PCM"
        )
        lp_status = ""
        if lp_on:
            reason = str(lowpower.get("reason") or "")
            if lowpower.get("active") is True:
                lp_status = "active"
            elif lowpower.get("pending") == "lowpower":
                lp_status = "next track"
            elif "DSP" in reason or "effect" in reason.lower():
                lp_status = "bypassed (effects)"
            elif reason == "DSD":
                lp_status = "bypassed (DSD)"
        power_saving.append(Row("lowpower", "low-power audio", kind="toggle",
                                on=lp_on, help="lowpower", detail=lp_detail,
                                status=lp_status))
    details: list[Row] = []
    if _has(sys, "charge_full_uah"):
        details.append(Row("full", "full capacity", value=mah_text(sys["charge_full_uah"])))
    if _has(sys, "charge_uah"):
        details.append(Row("remaining", "remaining", value=mah_text(sys["charge_uah"])))
    if _has(sys, "battery_health") and str(sys["battery_health"]).strip():
        details.append(Row("health", "health", value=str(sys["battery_health"]).strip().lower()))
    if _has(sys, "voltage_mv"):
        details.append(Row("voltage", "voltage", value=f"{int(sys['voltage_mv']) / 1000:.2f} V"))
    if _has(sys, "temp_c"):
        details.append(Row("temp", "temperature", value=f"{float(sys['temp_c']):.1f} °C"))
    drain_rows: list[Row] = []
    dis = drain.get("discharging") if isinstance(drain, Mapping) else None
    if isinstance(dis, Mapping) and int(dis.get("samples") or 0) > 0:
        if _has(dis, "avg_ma"):
            ma = float(dis["avg_ma"])
            if _has(dis, "avg_mw"):
                mw = float(dis["avg_mw"])
                val = f"{ma:.0f} mA · {mw / 1000:.2f} W"
            else:
                val = f"{ma:.0f} mA"
            drain_rows.append(Row("drain-avg", "average", value=val))
        if _has(dis, "pct_per_hour"):
            drain_rows.append(Row("drain-rate", "drain rate", value=f"{float(dis['pct_per_hour']):.1f}%/h"))
        if _has(dis, "screen_on_avg_ma"):
            drain_rows.append(Row("drain-screen-on", "screen on", value=f"{float(dis['screen_on_avg_ma']):.0f} mA"))
        if _has(dis, "screen_off_avg_ma"):
            drain_rows.append(Row("drain-screen-off", "screen off", value=f"{float(dis['screen_off_avg_ma']):.0f} mA"))
        if _has(dis, "lowpower_avg_ma"):
            drain_rows.append(Row("drain-lowpower", "screen off (M7)", value=f"{float(dis['lowpower_avg_ma']):.0f} mA"))
    rows: list[Row] = []
    for rid, title, group in (("s-status", "status:", status), ("s-charging", "charging:", charging),
                              ("s-power-saving", "power saving:", power_saving),
                              ("s-details", "details:", details), ("s-drain", "drain:", drain_rows)):
        if group:
            rows.append(section(rid, title))
            rows.extend(group)
    return rows


def storage_rows(storage: Mapping[str, Any] | None) -> list[Row]:
    rows: list[Row] = []
    for key, title in (("internal", "internal:"), ("microsd", "microSD:")):
        vol = (storage or {}).get(key)
        if not vol:
            continue
        rows.append(section(f"s-{key}", title))
        rows.append(Row(f"{key}-used", "used", value=gb_text(vol["used"])))
        rows.append(Row(f"{key}-free", "free", value=gb_text(vol["free"])))
        rows.append(Row(f"{key}-total", "total", value=gb_text(vol["total"])))
    return rows


def about_rows(
    about: Mapping[str, Any] | None,
    storage: Mapping[str, Any] | None = None,
    sys: Mapping[str, Any] | None = None,
) -> list[Row]:
    """One rounded group: model, Capstan version, kernel, storage (used / free with a
    thin bar), battery health, and the licences link as the last row."""
    about = about or {}
    rows: list[Row] = []
    for rid, label in (("vendor", "vendor"), ("model", "model"), ("capstan", "Capstan version"), ("kernel", "kernel")):
        if rid == "vendor" and str(about.get(rid) or "").lower() == "sony":
            continue            # the model line already identifies this device
        if about.get(rid):
            rows.append(Row(rid, label, value=str(about[rid])))
    st = storage or {}
    vol = st.get("microsd") or st.get("internal")
    if vol and vol.get("total"):
        rows.append(Row("storage", "storage", kind="meter",
                        value=f"{gb_text(vol['used'])} used \u00b7 {gb_text(vol['free'])} free",
                        pct=max(0, min(100, round(100.0 * vol["used"] / vol["total"])))))
    health = str((sys or {}).get("battery_health") or "").strip()
    if health:
        rows.append(Row("health", "battery health", value=health.lower() if health.isupper() else health))
    lic = about.get("licences") or []
    if lic:
        ids = sorted({x["id"] for x in lic})
        rows.append(Row("licences", "licences", kind="nav", value=", ".join(ids), target="about/licences"))
    return rows


def licence_rows(about: Mapping[str, Any] | None) -> list[Row]:
    return [Row(f"licence:{x['package']}", x["package"], kind="nav", value=x["id"],
                target=f"licence:{x['package']}") for x in ((about or {}).get("licences") or [])]



def wireless_rows(radio: Mapping[str, Any] | None) -> list[Row]:
    from capstan_ui.device import has_radio
    from .wifi_join import connected_ssid

    radio = radio or {}
    rows: list[Row] = []
    if has_radio("wifi"):
        wifi = radio.get("wifi") or {}
        wv = radio_state_text(wifi)
        wval = connected_ssid(wifi) if wv == "connected" else ""
        rows.append(Row("wifi", "wi-fi", kind="nav", value=wval or wv, selected=wv not in ("off", ""), target="wireless/wifi"))
    if has_radio("bluetooth"):
        bt = radio.get("bluetooth") or {}
        bv = radio_state_text(bt)
        rows.append(Row("bluetooth", "bluetooth", kind="nav", value=bv, selected=bv not in ("off", ""), target="wireless/bluetooth"))
    return rows


WIFI_RADIO_UP = frozenset({
    "on", "connected", "partial", "ready", "turning-on",
    "disconnected", "scanning", "connecting", "failed",
})


def _radio_on(block: Mapping[str, Any]) -> bool:
    return str(block.get("state") or "off").lower() in WIFI_RADIO_UP


def _scan_status_note(scanning: bool, count: int, empty: str) -> Row | None:
    if scanning and count == 0:
        return Row("scanning", "scanning", kind="note")
    if scanning:
        return Row("scanning", "scanning", kind="note")
    if count == 0:
        return Row("empty", empty, kind="note")
    return None


def _country_nav(wifi: Mapping[str, Any]) -> Row | None:
    """Country row only when radio.json (or a status reply) includes the field."""
    if "country" not in wifi:
        return None
    current = country_code(wifi.get("country"))
    return Row("country", "country", kind="nav", value=country_row_value(wifi),
               selected=current not in {"", "00"}, target="wireless/wifi/country", help="country")



def _join_available(st: Any = None, join_available: bool | None = None, join_denied: bool = False) -> tuple[bool, bool]:
    if join_available is None and st is not None:
        join_available = bool(getattr(st, "wifi_join_available", False))
        join_denied = bool(getattr(st, "wifi_join_denied", False))
    return bool(join_available), bool(join_denied)


def _signal_pct(net) -> int:
    dbm = (net or {}).get("signal_dbm")
    if dbm is None or dbm == "":
        return -1
    from .wifi_join import signal_level
    return signal_level(dbm)


def _wifi_net_row(prefix: str, net: Mapping[str, Any], *, connected: bool = False, known: bool = False) -> Row:
    from .wifi_join import is_secured, is_unsupported, security_of, ssid_of

    name = ssid_of(net)
    sec = security_of(net)
    unsupported = is_unsupported(sec)
    rid = f"{prefix}:{name}"
    detail = ""
    if connected:
        detail = "connected"
        rid = "wifi-connected"
    elif unsupported:
        detail = "not supported"
    kind = "wifi-net"
    target = "wireless/wifi/detail" if (connected or known) and not unsupported else ""
    return Row(
        rid, name, kind=kind, detail=detail,
        on=is_secured(sec), pct=_signal_pct(net),
        selected=connected, target=target, disabled=unsupported,
    )


AUTOOFF_IDS = {"wifi": "wifi-autooff", "bluetooth": "bt-autooff"}


def autooff_detail(radio: str, minutes: int) -> str:
    """One line under the switch (two wrap out of the modern card). Same text for both radios."""
    return f"Off after {int(minutes)} minutes without use"


def autooff_row(radio: str, autooff: Mapping[str, Any] | None, *, radio_on: bool = True) -> Row | None:
    """The auto turn-off switch (capstan-radio-autooff); omitted when the package's status file is missing.

    While the radio is off the row is drawn dim (the same disabled colours and
    0.45 alpha used elsewhere) but stays tappable: the saved choice applies
    when the radio is next turned on.
    """
    a = autooff or {}
    if not a.get("available") or not isinstance(a.get(radio), bool):
        return None
    return Row(AUTOOFF_IDS[radio], "auto turn-off", kind="toggle", on=bool(a[radio]),
               detail=autooff_detail(radio, int(a.get("idle_min") or 10)),
               dimmed=not bool(radio_on))


def wifi_rows(radio: Mapping[str, Any] | None, *, scanning: bool = False,
              join_available: bool = False, join_denied: bool = False,
              known: list | None = None,
              join_phase: str = "", join_error: str = "",
              autooff: Mapping[str, Any] | None = None) -> list[Row]:
    from capstan_ui.device import has_radio
    from .wifi_join import error_message, ordered_networks

    if not has_radio("wifi"):
        return []
    wifi = (radio or {}).get("wifi") or {}
    state = str(wifi.get("state") or "off").lower()
    rows: list[Row] = [Row("wifi", "wi-fi", kind="toggle", on=_radio_on(wifi), help="wifi")]
    country = _country_nav(wifi)
    if country is not None:
        rows.append(country)
    auto = autooff_row("wifi", autooff, radio_on=_radio_on(wifi))
    if auto is not None:
        rows.append(auto)
    if state == "turning-on":
        rows.append(Row("wifi-note", "turning on", kind="note"))
        return rows
    if state in ("off", ""):
        rows.append(Row("wifi-note", "turn wi-fi on to see networks", kind="note"))
        return rows
    if state == "partial":
        rows.append(Row("wifi-note", "something went wrong. turn wi-fi off and on again.", kind="note"))
        return rows
    can_join = bool(join_available) and not join_denied
    rows.append(section("s-networks", "networks:"))
    if not can_join:
        # Today's non-tappable list (join is not wired in this build).
        from .wifi_join import connected_ssid, is_connected_state, ssid_of

        nets = [n for n in (wifi.get("scan") or []) if isinstance(n, Mapping)]
        on_name = connected_ssid(wifi, nets)
        # The network we are on sorts first and is drawn selected (accent).
        nets.sort(key=lambda n: 0 if on_name and ssid_of(n) == on_name else 1)
        if is_connected_state(wifi) and not any(on_name and ssid_of(n) == on_name for n in nets):
            rows.append(Row("wifi-connected", "connected", kind="value", value=on_name, selected=True))
        for i, net in enumerate(nets):
            here = bool(on_name) and ssid_of(net) == on_name
            rows.append(Row(
                "net:connected" if here else f"net:{net.get('bssid') or i}", network_label(net.get("ssid")),
                kind="scan", on=bool(net.get("secure")), pct=signal_bars(net.get("signal_dbm")),
                selected=here, detail="connected" if here else "",
            ))
        extra = _scan_status_note(scanning, len(nets), "no networks found")
        if extra:
            rows.append(extra)
        if join_denied:
            rows.append(Row("wifi-join", "no permission", kind="note"))
        return rows

    connected, known_rows, others = ordered_networks(wifi, known)
    if connected is not None:
        rows.append(_wifi_net_row("wifi-connected", connected, connected=True, known=True))
    for net in known_rows:
        rows.append(_wifi_net_row("wifi-known", net, known=True))
    for net in others:
        rows.append(_wifi_net_row("wifi-net", net))
    count = int(connected is not None) + len(known_rows) + len(others)
    extra = _scan_status_note(scanning or state == "scanning", count, "no networks found")
    if extra:
        rows.append(extra)
    if join_phase == "connecting":
        rows.append(Row("wifi-status", "connecting", kind="note"))
    elif join_error:
        rows.append(Row("wifi-status", error_message(join_error), kind="note"))
    rows.append(Row("wifi-other", "other network", kind="nav", target="wireless/wifi/other"))
    return rows


def wifi_join_rows(st: Any) -> list[Row]:
    from .wifi_join import error_message, needs_passphrase, security_of

    target = getattr(st, "wifi_target", None) or {}
    phase = getattr(st, "wifi_join_phase", "") or ""
    err = getattr(st, "wifi_join_error", "") or ""
    sec = security_of(target)
    rows: list[Row] = []
    if needs_passphrase(sec) or not sec:
        rows.append(Row("wifi-psk", "password", kind="field"))
    if phase == "connecting":
        rows.append(Row("wifi-status", "connecting", kind="note"))
    elif err:
        rows.append(Row("wifi-status", error_message(err), kind="note"))
    joining = phase == "connecting"
    rows.append(Row("wifi-join", "join", kind="action", selected=not joining, disabled=joining))
    return rows


def wifi_other_rows(st: Any) -> list[Row]:
    from .wifi_join import error_message, needs_passphrase

    sec = str(getattr(st, "wifi_other_security", "psk") or "psk")
    phase = getattr(st, "wifi_join_phase", "") or ""
    err = getattr(st, "wifi_join_error", "") or ""
    rows: list[Row] = [
        Row("wifi-ssid", "name", kind="field"),
        section("s-security", "security:"),
        Row("wifi-sec-open", "open", kind="choice", selected=(sec == "open")),
        Row("wifi-sec-psk", "WPA", kind="choice", selected=(sec == "psk")),
        Row("wifi-sec-sae", "WPA3", kind="choice", selected=(sec == "sae")),
    ]
    if needs_passphrase(sec):
        rows.append(Row("wifi-psk", "password", kind="field"))
    if phase == "connecting":
        rows.append(Row("wifi-status", "connecting", kind="note"))
    elif err:
        rows.append(Row("wifi-status", error_message(err), kind="note"))
    joining = phase == "connecting"
    rows.append(Row("wifi-join", "join", kind="action", selected=not joining, disabled=joining))
    return rows


def wifi_detail_rows(st: Any) -> list[Row]:
    from .wifi_join import (
        band_text, error_message, is_connected_state, security_label, security_of, signal_text, ssid_of,
    )

    target = dict(getattr(st, "wifi_target", None) or {})
    wifi = ((getattr(st, "radio", None) or {}).get("wifi") or {})
    on_here = bool(target.get("connected")) or (
        bool(ssid_of(target)) and ssid_of(wifi) == ssid_of(target) and is_connected_state(wifi)
    )
    if on_here:
        for key in ("signal_dbm", "freq_mhz", "ip", "security", "bssid"):
            if target.get(key) in (None, "") and wifi.get(key) not in (None, ""):
                target[key] = wifi[key]
    rows: list[Row] = [section("s-network", "network:")]
    sig = signal_text(target.get("signal_dbm"))
    if sig:
        rows.append(Row("wifi-signal", "signal", kind="value", value=sig))
    band = band_text(target.get("freq_mhz"))
    if band:
        rows.append(Row("wifi-band", "band", kind="value", value=band))
    ip = str(target.get("ip") or (wifi.get("ip") if on_here else "") or "").strip()
    if ip:
        rows.append(Row("wifi-ip", "ip", kind="value", value=ip))
    sec = security_of(target)
    rows.append(Row("wifi-security", "security", kind="value", value=security_label(sec)))
    auto = bool(target.get("autoconnect", True))
    rows.append(Row("wifi-autojoin", "auto-join", kind="toggle", on=auto, help="auto-join"))
    phase = getattr(st, "wifi_join_phase", "") or ""
    err = getattr(st, "wifi_join_error", "") or ""
    if not on_here:
        if phase == "connecting":
            rows.append(Row("wifi-status", "connecting", kind="note"))
        elif err:
            rows.append(Row("wifi-status", error_message(err), kind="note"))
    rows.append(Row("wifi-forget", "forget", kind="action"))
    if not on_here:
        joining = phase == "connecting"
        rows.append(Row("wifi-connect", "connect", kind="action", selected=not joining, disabled=joining))
    return rows


def wifi_forget_rows(st: Any) -> list[Row]:
    name = str((getattr(st, "wifi_target", None) or {}).get("ssid") or "").strip()
    label = f"forget {name}?" if name else "forget this network?"
    return [
        Row("wifi-forget-q", label, kind="note"),
        Row("wifi-forget-cancel", "cancel", kind="action"),
        Row("wifi-forget", "forget", kind="action", selected=True),
    ]


def _bt_dev_row(dev: Mapping[str, Any], *, paired: bool = False) -> Row:
    from .bt_pair import address_of, display_name, has_name, kind_of

    addr = address_of(dev)
    connected = bool(dev.get("connected"))
    return Row(
        f"bt-dev:{addr}", display_name(dev), kind="bt-dev",
        value=kind_of(dev),
        detail="connected" if connected else "",
        status="" if has_name(dev) else "unnamed",
        selected=connected,
        target="wireless/bluetooth/detail" if paired else "",
    )


def bluetooth_rows(radio: Mapping[str, Any] | None, *, scanning: bool = False,
                   pair_available: bool = False, pair_denied: bool = False,
                   paired: list | None = None, scan: list | None = None,
                   pair_phase: str = "", pair_error: str = "",
                   autooff: Mapping[str, Any] | None = None) -> list[Row]:
    from capstan_ui.device import has_radio
    from .bt_pair import (
        SCAN_AGAIN, SEARCHING, error_message, ordered_devices,
    )

    if not has_radio("bluetooth"):
        return []
    bt = (radio or {}).get("bluetooth") or {}
    state = str(bt.get("state") or "off").lower()
    rows: list[Row] = [Row("bluetooth", "bluetooth", kind="toggle", on=_radio_on(bt), help="bluetooth")]
    auto = autooff_row("bluetooth", autooff, radio_on=_radio_on(bt))
    if auto is not None:
        rows.append(auto)
    if state == "turning-on":
        rows.append(Row("bt-note", "turning on", kind="note"))
        return rows
    if state in ("off", ""):
        rows.append(Row("bt-note", "turn bluetooth on to see devices", kind="note"))
        return rows
    if state == "partial":
        rows.append(Row("bt-note", "something went wrong. turn bluetooth off and on again.", kind="note"))
        return rows
    can_pair = bool(pair_available) and not pair_denied
    discovering = bool(scanning or bt.get("discovering") or state == "scanning")
    if not can_pair:
        rows.append(section("s-devices", "devices:"))
        devs = list(bt.get("scan") or [])
        for i, dev in enumerate(devs):
            rows.append(Row(
                f"dev:{dev.get('address') or i}", device_label(dev.get("name"), dev.get("address")),
                kind="scan", pct=signal_bars(dev.get("rssi")),
            ))
        extra = _scan_status_note(discovering, len(devs), "no devices found")
        if extra:
            rows.append(extra)
        if pair_denied:
            rows.append(Row("bt-pair", "no permission", kind="note"))
        return rows

    mine, others = ordered_devices(paired, scan if scan is not None else bt.get("scan"), bt.get("connected"))
    rows.append(section("s-my-devices", "my devices"))
    if mine:
        for dev in mine:
            rows.append(_bt_dev_row(dev, paired=True))
    else:
        rows.append(Row("bt-empty-paired", "no paired devices", kind="note"))
    rows.append(section("s-other-devices", "other devices"))
    for dev in others:
        rows.append(_bt_dev_row(dev, paired=False))
    if discovering:
        rows.append(Row("bt-searching", SEARCHING, kind="note"))
    elif not others and not mine:
        rows.append(Row("bt-empty", "no devices found", kind="note"))
    elif not others:
        rows.append(Row("bt-empty-scan", "no other devices", kind="note"))
    if pair_phase == "pairing":
        rows.append(Row("bt-status", "pairing", kind="note"))
    elif pair_error:
        rows.append(Row("bt-status", error_message(pair_error), kind="note"))
    rows.append(Row("bt-scan-again", SCAN_AGAIN, kind="action", disabled=discovering))
    return rows


def bluetooth_pair_rows(st: Any) -> list[Row]:
    from .bt_pair import CONFIRM_PROMPT, DISPLAY_PROMPT, PAIRING_NOTE, error_message, format_passkey

    phase = str(getattr(st, "bt_phase", "") or "")
    err = str(getattr(st, "bt_error", "") or "")
    passkey = format_passkey(getattr(st, "bt_passkey", "") or "")
    rows: list[Row] = []
    if phase == "pairing" and not err:
        rows.append(Row("bt-status", PAIRING_NOTE, kind="note"))
        rows.append(Row("bt-cancel", "cancel", kind="action"))
        return rows
    if err:
        rows.append(Row("bt-status", error_message(err), kind="note"))
        rows.append(Row("bt-cancel", "cancel", kind="action"))
        return rows
    if phase == "confirm":
        rows.append(Row("bt-prompt", CONFIRM_PROMPT, kind="prompt"))
        if passkey:
            rows.append(Row("bt-passkey", passkey, kind="passkey"))
        rows.append(Row("bt-cancel", "cancel", kind="action"))
        rows.append(Row("bt-pair", "pair", kind="action", selected=True))
        return rows
    if phase == "pin":
        rows.append(Row("bt-pin", "PIN", kind="field"))
        rows.append(Row("bt-cancel", "cancel", kind="action"))
        rows.append(Row("bt-pair", "pair", kind="action", selected=True))
        return rows
    if phase == "display":
        rows.append(Row("bt-prompt", DISPLAY_PROMPT, kind="prompt"))
        if passkey:
            rows.append(Row("bt-passkey", passkey, kind="passkey"))
        rows.append(Row("bt-cancel", "cancel", kind="action"))
        return rows
    rows.append(Row("bt-status", PAIRING_NOTE, kind="note"))
    rows.append(Row("bt-cancel", "cancel", kind="action"))
    return rows


def bluetooth_detail_rows(st: Any) -> list[Row]:
    from .bt_pair import AUDIO_LATER, address_of, is_audio_kind, kind_label, kind_of

    target = dict(getattr(st, "bt_target", None) or {})
    kind = kind_of(target)
    addr = address_of(target)
    connected = bool(target.get("connected"))
    rows: list[Row] = [
        Row("bt-kind", "kind", kind="value", value=kind_label(kind)),
        Row("bt-address", "address", kind="value", value=addr),
    ]
    if is_audio_kind(kind):
        rows.append(Row("bt-audio-later", AUDIO_LATER, kind="note"))
    if connected:
        rows.append(Row("bt-disconnect", "disconnect", kind="action"))
    else:
        rows.append(Row("bt-connect", "connect", kind="action", selected=True))
    rows.append(Row("bt-forget", "forget", kind="action"))
    return rows


def bluetooth_forget_rows(st: Any) -> list[Row]:
    from .bt_pair import address_of, display_name

    target = getattr(st, "bt_target", None) or {}
    name = display_name(target)
    label = f"forget {name}?" if name and name != "unnamed device" else (
        "forget this device?" if not address_of(target) else f"forget {address_of(target)}?"
    )
    return [
        Row("bt-forget-q", label, kind="note"),
        Row("bt-forget-cancel", "cancel", kind="action"),
        Row("bt-forget", "forget", kind="action", selected=True),
    ]



def country_rows(radio: Mapping[str, Any] | None, *,
                 suggested_country: str | None = None,
                 query: str = "") -> list[Row]:
    """Country picker: auto (with the timezone suggestion), world, then countries.

    The saved country is marked. 'auto' is an action (capstan-sys wifi country auto)
    and is not itself a saved value, so it is never the marked current row.
    With a search query, auto and world are not pinned: they appear only when
    the query matches "auto" / "world" (not the suggested country name).
    """
    from .country_search import matches

    wifi = (radio or {}).get("wifi") or {}
    current = country_code(wifi.get("country")) if "country" in wifi else "00"
    suggested = country_code(suggested_country or wifi.get("suggested_country"))
    sug_name = country_name(suggested) if suggested and suggested != "00" else "world"
    names = load_countries()
    q = (query or "").strip()
    auto = Row("country:auto", f"auto  ·  {sug_name}", kind="choice", selected=False)
    world = Row("country:00", "world", kind="choice", selected=(current == "00"))
    if not q:
        rows: list[Row] = [auto, world, section("s-countries", "countries:")]
        for code, name in names.items():
            rows.append(Row(f"country:{code}", name, kind="choice", selected=(current == code)))
        return rows
    rows = []
    if matches("auto", "auto", q):
        rows.append(auto)
    if matches("00", "world", q):
        rows.append(world)
    hits = [(code, name) for code, name in names.items() if matches(code, name, q)]
    for code, name in hits:
        rows.append(Row(f"country:{code}", name, kind="choice", selected=(current == code)))
    if not rows:
        rows.append(Row("empty", "no matches", kind="note"))
    return rows


def theme_options_rows(st: Any) -> list[Row]:
    """The options page of the centred theme: only the look options it
    supports, previewed (theme_draft). Apply is not a row: it is a page-level
    pad (layout.theme_apply_rect), never inside a group card."""
    if st is None:
        return []
    rec = st.focused_theme()
    opts = st.theme_options(rec)
    rows: list[Row] = []
    if "mode" in opts or "wallpaper" in opts:
        rows.append(section("s-appearance", "appearance"))
    if "mode" in opts:
        cur = st.draft_mode(rec)
        for name in rec.modes:
            rows.append(Row(f"theme-mode:{name}", name, kind="choice", selected=(name == cur)))
    if "wallpaper" in opts:
        # 2+ wallpapers open the picker (applies at once); a single wallpaper
        # still shows its name, grayed out and non-interactive.
        options, chosen = st.wallpaper_choices(rec)
        name = next((o.name for o in options if o.id == chosen), "")
        if len(options) >= 2:
            rows.append(Row("theme-wallpaper", "wallpaper", kind="nav", value=name, target="theme/wallpaper"))
        elif len(options) == 1:
            rows.append(Row("theme-wallpaper", "wallpaper", kind="nav", value=name, disabled=True))
    if "cover-match" in opts:
        rows.append(section("s-player", "player"))
        rows.append(Row("theme-cover", "match background to cover", kind="toggle",
                        on=bool(st.draft_cover(rec)), help="cover-match"))
    return rows


# --- streaming (capstan-stream) ---------------------------------------------
# Service names are plain text, as the services write them (no brand logos).

def _stream_view(st: Any) -> dict:
    fn = getattr(st, "stream_view", None)
    try:
        return dict(fn()) if callable(fn) else {}
    except Exception:  # noqa: BLE001  a half-built test state: no streaming rows
        return {}


def streaming_summary(view: Mapping[str, Any]) -> str:
    """Hub value: the signed-in services ("TIDAL  ·  Qobuz"), "not signed in", or "" while unknown."""
    from . import stream as S

    srv = view.get("services")
    if srv is None or not getattr(srv, "known", False):
        return ""
    names = [name for key, name in S.SERVICES if key in srv.signed_in]
    return "  \u00b7  ".join(names) if names else "not signed in"


def service_status_text(state: Any) -> str:
    if state is None:
        return "not signed in"
    if state.error == "auth_expired":
        return "sign-in expired"
    if state.signed_in and state.offline:
        return "signed in, offline"
    if state.signed_in:
        return "signed in"
    if state.error == "config":
        return "not set up"
    return "not signed in"


def streaming_rows(view: Mapping[str, Any]) -> list[Row]:
    """One section per service, then capstan-stream's own DSEE setting when the
    daemon has it (>= 0.8.0-3; an older daemon: no Sound section).

    With the account call (>= 0.8.0-4) a service shows "Signed in as <name>",
    its quality, Sign out, and for TIDAL a Sign in (device code). Without it
    (older daemon) only the sign-in state from the services call, as 0.8.0-2."""
    from . import stream as S
    from .state_stream import DSEE_ACTIVE, DSEE_DETAIL, DSEE_LABEL

    rows: list[Row] = []
    srv = view.get("services")
    account = view.get("account")
    if srv is None or not getattr(srv, "known", False):
        reason = getattr(srv, "reason", S.REASON_PENDING)
        text = "checking streaming" if reason == S.REASON_PENDING else "streaming is not running"
        rows.append(Row("stream-state", text, kind="note"))
    elif account is not None:
        for key, name in S.SERVICES:
            rows.append(section(f"s-{key}", name))
            rows.extend(_account_rows(key, account.get(key), view))
    else:
        for key, name in S.SERVICES:
            rows.append(section(f"s-{key}", name))
            rows.append(Row(f"stream-{key}", service_status_text(srv.get(key)), kind="value"))
    if view.get("settings_known"):
        rows.append(section("s-stream-sound", "sound"))
        rows.append(Row("stream-dsee", DSEE_LABEL, kind="toggle", on=bool(view.get("dsee")),
                        help="stream-dsee", detail=DSEE_DETAIL,
                        status=DSEE_ACTIVE if view.get("dsee_active") else ""))
    return rows


def quality_label(q: str) -> str:
    from . import stream as S

    return dict(S.QUALITIES).get(q, "")


def _account_rows(key: str, acct: Any, view: Mapping[str, Any]) -> list[Row]:
    """One service with the account call: who is signed in, quality, sign in / out
    (TIDAL: device code; Qobuz: e-mail and password form)."""
    from .state_stream import quality_page

    rows: list[Row] = []
    signed = bool(acct is not None and acct.signed_in)
    expired = bool(acct is not None and acct.error == "auth_expired")
    login = acct.login if acct is not None else None
    signing = bool(login is not None and login.active)
    name = acct.display_name if acct is not None else ""
    if signed and name and not expired:
        label = "signed in as" if not acct.offline else "signed in as (offline)"
        rows.append(Row(f"stream-{key}", label, kind="value", value=name))
    elif signing and not signed:
        rows.append(Row(f"stream-{key}", "signing in", kind="value"))
    else:
        rows.append(Row(f"stream-{key}", service_status_text(acct), kind="value",
                        value=name if expired else ""))
    q = (view.get("quality") or {}).get(key, "")
    if signed and q:
        rows.append(Row(f"stream-quality-{key}", "quality", kind="nav", value=quality_label(q),
                        target=quality_page(key)))
    if (not signed or expired) and not (acct is not None and acct.error == "config"):
        rows.append(Row(f"stream-signin-{key}", "sign in", kind="action", selected=not signed))
    if signed or expired:
        rows.append(Row(f"stream-signout-{key}", "sign out", kind="action"))
    return rows


# What each quality means, as the services describe their tiers.
QUALITY_DETAILS = {
    "tidal": {"hi_res": "up to 24-bit 192 kHz", "cd": "16-bit 44.1 kHz", "lossy": "AAC 320 kbps"},
    "qobuz": {"hi_res": "up to 24-bit 192 kHz", "cd": "16-bit 44.1 kHz", "lossy": "MP3 320 kbps"},
}


def stream_quality_rows(service: str, view: Mapping[str, Any]) -> list[Row]:
    from . import stream as S

    current = (view.get("quality") or {}).get(service, "")
    if not current:
        return [Row("stream-q-none", "quality is not available", kind="note")]
    details = QUALITY_DETAILS.get(service, {})
    return [Row(f"stream-q:{service}:{q}", f"{label}  \u00b7  {details.get(q, '')}".rstrip(" \u00b7"),
                kind="choice", selected=(q == current))
            for q, label in S.QUALITIES]


SIGN_IN_ERRORS = {
    "expired": "the code expired. Try again for a new one.",
    "denied": "the sign-in was declined",
    "auth": "TIDAL did not accept the sign-in",
    "network": "no connection to TIDAL. Check Wi-Fi and try again.",
    "unavailable": "TIDAL is not answering. Try again later.",
    "config": "TIDAL sign-in is not set up on this player",
}


def countdown_text(seconds: int | None) -> str:
    if seconds is None:
        return "enter this code there"
    m, s = divmod(max(0, int(seconds)), 60)
    return f"enter this code there. It expires in {m}:{s:02d}."


def stream_sign_in_rows(view: Mapping[str, Any]) -> list[Row]:
    """TIDAL's device-code screen: the code to type on the phone, a countdown and
    Cancel; then signing in, or what went wrong with Try again."""
    sv = view.get("sign_in") or {}
    phase = sv.get("phase", "idle")
    cancel = Row("stream-login-cancel", "cancel", kind="action")
    retry = Row("stream-login-retry", "try again", kind="action", selected=True)
    if phase == "waiting":
        uri = sv.get("uri") or "the TIDAL link page"
        qr_url = (sv.get("uri_complete") or "").strip()
        if qr_url and "://" not in qr_url:
            qr_url = "https://" + qr_url
        rows = [Row("stream-login-prompt", f"on your phone, scan or open {uri}" if qr_url else f"on your phone, open {uri}", kind="prompt")]
        if qr_url:
            rows.append(Row("stream-login-qr", "", kind="qr", value=qr_url))
        rows.append(Row("stream-login-code", sv.get("user_code", ""), kind="passkey"))
        rows.append(Row("stream-login-time", countdown_text(sv.get("remaining")), kind="note"))
        rows.append(cancel)
        return rows
    if phase == "starting":
        return [Row("stream-login-state", "getting a code", kind="note"), cancel]
    if phase == "signing_in":
        return [Row("stream-login-state", "signing in", kind="note"), cancel]
    if phase == "signed_in":
        return [Row("stream-login-state", "signed in", kind="note"),
                Row("stream-login-close", "done", kind="action", selected=True)]
    if phase == "expired":
        return [Row("stream-login-state", SIGN_IN_ERRORS["expired"], kind="prompt"), cancel, retry]
    if phase == "failed":
        text = SIGN_IN_ERRORS.get(sv.get("error", ""), "the sign-in did not finish")
        return [Row("stream-login-state", text, kind="prompt"), cancel, retry]
    if phase == "cancelled":
        return [Row("stream-login-state", "the sign-in was cancelled", kind="note"), cancel, retry]
    if phase == "refused":
        return [Row("stream-login-state", sv.get("note", ""), kind="prompt"),
                Row("stream-login-close", "close", kind="action", selected=True)]
    if phase == "unreachable":
        return [Row("stream-login-state", sv.get("note", ""), kind="prompt"), cancel, retry]
    return [Row("stream-login-state", "not signed in", kind="note"), cancel,
            Row("stream-login-retry", "sign in", kind="action", selected=True)]


QOBUZ_ERRORS = {
    "auth": "Qobuz did not accept this email and password",
    "network": "no connection to Qobuz. Check Wi-Fi and try again.",
    "unavailable": "Qobuz is not answering. Try again later.",
    "config": "Qobuz sign-in is not set up on this player",
}


def qobuz_sign_in_rows(view: Mapping[str, Any]) -> list[Row]:
    """Qobuz's form: e-mail and a masked password (on-screen keyboard), Sign in and
    Cancel; while the daemon signs in, only its state and Cancel. The typed text is
    drawn from the state by the renderer, never put into a row."""
    sv = view.get("sign_in_qobuz") or {}
    phase = sv.get("phase", "idle")
    cancel = Row("stream-login-cancel", "cancel", kind="action")
    if phase in ("starting", "waiting", "signing_in"):
        return [Row("stream-login-state", "signing in", kind="note"), cancel]
    if phase == "signed_in":
        return [Row("stream-login-state", "signed in", kind="note"),
                Row("stream-login-close", "done", kind="action", selected=True)]
    message = ""
    if phase == "failed":
        message = QOBUZ_ERRORS.get(sv.get("error", ""), "the sign-in did not finish")
    elif phase == "cancelled":
        message = "the sign-in was cancelled"
    elif phase in ("refused", "unreachable"):
        message = sv.get("note", "")
    if sv.get("hint"):
        message = sv["hint"]
    rows = [Row("qobuz-email", "email", kind="field"), Row("qobuz-password", "password", kind="field")]
    if message:
        rows.append(Row("stream-login-state", message, kind="prompt"))
    rows.append(Row("qobuz-signin-submit", "sign in", kind="action", selected=True))
    rows.append(cancel)
    return rows


def stream_sign_out_rows(service: str, view: Mapping[str, Any]) -> list[Row]:
    from . import stream as S

    name = dict(S.SERVICES).get(service, service)
    return [
        Row("stream-signout-q", f"sign out of {name}? This removes its sign-in from the player.", kind="prompt"),
        Row("stream-signout-cancel", "cancel", kind="action"),
        Row(f"stream-signout-confirm-{service}", "sign out", kind="action", selected=True),
    ]


def rows_for(page: str, st: Any) -> list[Row]:
    """Rows for a page from a SettingsState-like object (system already has
    optimistic overrides applied)."""
    sys = st.effective_system()
    radio = getattr(st, "radio", None)
    scanning = getattr(st, "scanning", {}) or {}
    if page == HUB:
        return hub_rows(sys, dsp=st.dsp, theme_name=st.current_theme_name(), storage=st.storage,
                        about=st.about, radio=radio, usb=getattr(st, "effective_usb", lambda: {})(),
                        stream=_stream_view(st), home=getattr(st, "home_prefs", None))
    if page == "streaming":
        return streaming_rows(_stream_view(st))
    if page == "streaming/tidal/sign-in":
        return stream_sign_in_rows(_stream_view(st))
    if page == "streaming/qobuz/sign-in":
        return qobuz_sign_in_rows(_stream_view(st))
    if page.startswith("streaming/") and page.endswith("/quality"):
        return stream_quality_rows(page.split("/")[1], _stream_view(st))
    if page.startswith("streaming/") and page.endswith("/sign-out"):
        return stream_sign_out_rows(page.split("/")[1], _stream_view(st))
    if page == "display":
        return display_rows(sys, always_on=st.always_on_screen, display_available=st.display_available,
                            brightness_drag=st.brightness_drag, cover_match=getattr(st, "cover_match", None))
    if page == "display/timeout":
        return timeout_rows(sys)
    if page == "theme/options":
        return theme_options_rows(getattr(st, "theme_st", None))
    if page == "home":
        return home_rows(getattr(st, "home_prefs", None))
    if page == "wireless":
        return wireless_rows(radio)
    if page == "wireless/wifi":
        return wifi_rows(
            radio, scanning=bool(scanning.get("wifi")),
            join_available=bool(getattr(st, "wifi_join_available", False)),
            join_denied=bool(getattr(st, "wifi_join_denied", False)),
            known=list(getattr(st, "wifi_known", None) or []),
            join_phase=str(getattr(st, "wifi_join_phase", "") or ""),
            join_error=str(getattr(st, "wifi_join_error", "") or ""),
            autooff=getattr(st, "radio_autooff", None),
        )
    if page == "wireless/wifi/join":
        return wifi_join_rows(st)
    if page == "wireless/wifi/detail":
        return wifi_detail_rows(st)
    if page == "wireless/wifi/other":
        return wifi_other_rows(st)
    if page == "wireless/wifi/forget":
        return wifi_forget_rows(st)
    if page == "wireless/wifi/country":
        info = getattr(st, "country_info", None) or {}
        suggested = info.get("suggested_country") if isinstance(info, dict) else None
        query = getattr(st, "search_query", "") or ""
        return country_rows(radio, suggested_country=suggested, query=query)
    if page == "wireless/bluetooth":
        return bluetooth_rows(
            radio, scanning=bool(scanning.get("bluetooth")),
            pair_available=bool(getattr(st, "bt_pair_available", False)),
            pair_denied=bool(getattr(st, "bt_pair_denied", False)),
            paired=list(getattr(st, "bt_paired", None) or []),
            scan=list(getattr(st, "bt_scan", None) or []),
            pair_phase=str(getattr(st, "bt_phase", "") or ""),
            pair_error=str(getattr(st, "bt_error", "") or ""),
            autooff=getattr(st, "radio_autooff", None),
        )
    if page == "wireless/bluetooth/pair":
        return bluetooth_pair_rows(st)
    if page == "wireless/bluetooth/detail":
        return bluetooth_detail_rows(st)
    if page == "wireless/bluetooth/forget":
        return bluetooth_forget_rows(st)
    if page == "usb":
        return usb_rows(getattr(st, "effective_usb", lambda: {})())
    if page == "battery":
        lp = st.effective_lowpower() if hasattr(st, "effective_lowpower") else getattr(st, "lowpower", None)
        return battery_rows(sys, lowpower=lp, drain=getattr(st, "battery_drain", None))
    if page == "storage":
        return storage_rows(st.storage)
    if page == "about":
        return about_rows(st.about, st.storage, sys)
    if page == "about/licences":
        return licence_rows(st.about)
    return []
