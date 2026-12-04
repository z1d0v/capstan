"""Settings pages, deep-link paths and the navigation stack.

OpenView(path) takes a page path such as "display" or "display/timeout".
"appearance" stays an alias for "theme" (old OpenView and CLI callers).
"display/always-on" and "battery/care" open their page and flash one row.
Sound is not a settings page: the hub's sound row opens the player.
"""

from __future__ import annotations

import os

HUB = "hub"
PAGES = (
    HUB,
    "display",
    "display/timeout",
    "home",
    "wireless",
    "wireless/wifi",
    "wireless/wifi/country",
    "wireless/wifi/join",
    "wireless/wifi/detail",
    "wireless/wifi/other",
    "wireless/wifi/forget",
    "wireless/bluetooth",
    "wireless/bluetooth/pair",
    "wireless/bluetooth/detail",
    "wireless/bluetooth/forget",
    "usb",
    "theme",
    "theme/options",
    "theme/wallpaper",
    "battery",
    "storage",
    "about",
    "about/licences",
    "streaming",
    "streaming/tidal/sign-in",
    "streaming/tidal/quality",
    "streaming/tidal/sign-out",
    "streaming/qobuz/sign-in",
    "streaming/qobuz/quality",
    "streaming/qobuz/sign-out",
)
DEFAULT_PAGE = HUB
# Per-theme look options (dark/bright, match background to cover), behind the
# theme page's options button; screen and global settings stay in Display.
THEME_OPTIONS_PAGE = "theme/options"
# Wallpaper picker (0.8.0): only reachable for a theme that ships 2+ wallpapers
# ([wallpaper] options); the choice applies at once, like a theme change.
WALLPAPER_PAGE = "theme/wallpaper"
# Old OpenView and CLI callers still use these names.
PAGE_ALIASES = {
    "appearance": "theme", "settings": HUB, "home-screen": "home",
    "wifi": "wireless/wifi", "wi-fi": "wireless/wifi",
    "bluetooth": "wireless/bluetooth", "bt": "wireless/bluetooth",
    "usb-data": "usb", "usb_data": "usb",
    "usb-dac": "usb", "usb_dac": "usb",
}
# Kept so older callers still import it. Wireless is visible by default;
# CAPSTAN_RADIO_SETTINGS=0 still hides it.
RADIO_FLAG_ENV = "CAPSTAN_RADIO_SETTINGS"
RADIO_PAGES = ("wireless", "wireless/wifi", "wireless/wifi/country", "wireless/wifi/join", "wireless/wifi/detail", "wireless/wifi/other", "wireless/wifi/forget", "wireless/bluetooth", "wireless/bluetooth/pair", "wireless/bluetooth/detail", "wireless/bluetooth/forget")
RADIO_ALIASES = {
    "wifi": "wireless/wifi",
    "wi-fi": "wireless/wifi",
    "bluetooth": "wireless/bluetooth",
    "bt": "wireless/bluetooth",
}


def radio_settings_enabled() -> bool:
    """Wireless settings are on unless CAPSTAN_RADIO_SETTINGS is explicitly off."""
    raw = os.environ.get(RADIO_FLAG_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}
# Paths that open a page and briefly highlight one of its rows.
FLASH_LINKS = {
    "display/always-on": ("display", "always-on"),
    "battery/care": ("battery", "battery-care"),
    "battery/direct-dc": ("battery", "direct-dc"),
}
TITLES = {
    HUB: "settings",
    "display": "display",
    "display/timeout": "screen timeout",
    "home": "home screen",
    "theme": "theme",
    "theme/options": "options",
    "theme/wallpaper": "wallpaper",
    "battery": "battery",
    "storage": "storage",
    "about": "about",
    "about/licences": "licences",
    "wireless": "wireless",
    "wireless/wifi": "wi-fi",
    "wireless/wifi/country": "country",
    "wireless/wifi/join": "wi-fi",
    "wireless/wifi/detail": "wi-fi",
    "wireless/wifi/other": "other network",
    "wireless/wifi/forget": "forget",
    "wireless/bluetooth": "bluetooth",
    "wireless/bluetooth/pair": "bluetooth",
    "wireless/bluetooth/detail": "bluetooth",
    "wireless/bluetooth/forget": "forget",
    "usb": "usb",
    "streaming": "streaming",
    "streaming/tidal/sign-in": "TIDAL",
    "streaming/tidal/quality": "TIDAL quality",
    "streaming/tidal/sign-out": "sign out",
    "streaming/qobuz/sign-in": "Qobuz",
    "streaming/qobuz/quality": "Qobuz quality",
    "streaming/qobuz/sign-out": "sign out",
}
# Back always walks toward the hub, never to the calling app.
PARENT = {
    "display": HUB,
    "display/timeout": "display",
    "home": HUB,
    "theme": HUB,
    "theme/options": "theme",
    "theme/wallpaper": "theme/options",
    "battery": HUB,
    "storage": HUB,
    "about": HUB,
    "about/licences": "about",
    "wireless": HUB,
    "wireless/wifi": "wireless",
    "wireless/wifi/country": "wireless/wifi",
    "wireless/wifi/join": "wireless/wifi",
    "wireless/wifi/detail": "wireless/wifi",
    "wireless/wifi/other": "wireless/wifi",
    "wireless/wifi/forget": "wireless/wifi",
    "wireless/bluetooth": "wireless",
    "wireless/bluetooth/pair": "wireless/bluetooth",
    "wireless/bluetooth/detail": "wireless/bluetooth",
    "wireless/bluetooth/forget": "wireless/bluetooth",
    "usb": HUB,
    "streaming": HUB,
    "streaming/tidal/sign-in": "streaming",
    "streaming/tidal/quality": "streaming",
    "streaming/tidal/sign-out": "streaming",
    "streaming/qobuz/sign-in": "streaming",
    "streaming/qobuz/quality": "streaming",
    "streaming/qobuz/sign-out": "streaming",
}
MAX_DEPTH = 4


def _clean(page: str | None) -> str:
    return (page or "").strip().lower().strip("/")


def resolve_link(page: str | None) -> tuple[str, str | None] | None:
    """(page id, row to flash or None), or None for an unknown path."""
    name = _clean(page)
    radio_name = RADIO_ALIASES.get(name, name)
    if radio_name in RADIO_PAGES and not radio_settings_enabled():
        return None
    if name in PAGES:
        return name, None
    if name in PAGE_ALIASES:
        return PAGE_ALIASES[name], None
    if name in FLASH_LINKS:
        return FLASH_LINKS[name]
    return None


def normalize_page(page: str | None) -> str | None:
    """Return a known page id, or None if the name is not a settings page."""
    hit = resolve_link(page)
    return hit[0] if hit else None


def stack_for(page: str) -> list[str]:
    """Hub-rooted stack for a page: display/timeout -> [hub, display, display/timeout]."""
    out = [page]
    while out[0] != HUB and out[0] in PARENT:
        out.insert(0, PARENT[out[0]])
    if out[0] != HUB:
        out.insert(0, HUB)
    return out[-MAX_DEPTH:] if len(out) > MAX_DEPTH else out


WIFI_SSID_TITLE_PAGES = (
    "wireless/wifi/join", "wireless/wifi/detail", "wireless/wifi/forget",
)
BT_NAME_TITLE_PAGES = (
    "wireless/bluetooth/pair", "wireless/bluetooth/detail", "wireless/bluetooth/forget",
)


def title_for(page: str, state: object | None = None) -> str:
    if page in WIFI_SSID_TITLE_PAGES and state is not None:
        target = getattr(state, "wifi_target", None) or {}
        ssid = str(target.get("ssid") or "").strip()
        if ssid:
            return ssid
    if page in BT_NAME_TITLE_PAGES and state is not None:
        from .bt_pair import display_name

        target = getattr(state, "bt_target", None) or {}
        name = display_name(target)
        if name and name != "unnamed device":
            return name
    return TITLES.get(page, page)


# One-line grey descriptions under the big title (list style, sentence case).
# Single sentence: no trailing full stop. More than one sentence: full stops stay.
DESCRIPTIONS = {
    HUB: "Make the player and the device yours",
    "display": "Brightness and how long the screen stays on",
    "display/timeout": "Choose when the screen turns off",
    "home": "Startup screen and home screen widgets",
    "theme": "Swipe to preview a theme, then apply",
    "theme/options": "How this theme looks. Nothing changes until apply.",
    "theme/wallpaper": "Tap a wallpaper to use it",
    "battery": "Charge level and battery care",
    "storage": "What is using space on this device",
    "about": "Version and device details",
    "about/licences": "Open-source software in this player",
    "wireless": "Wi-Fi and Bluetooth connections",
    "wireless/wifi": "Connect to a network",
    "wireless/wifi/country": "Sets the Wi-Fi channels you may use",
    "wireless/wifi/join": "Enter the network details",
    "wireless/wifi/detail": "Details of this network",
    "wireless/wifi/other": "Join a hidden network",
    "wireless/wifi/forget": "Remove this network from the device",
    "wireless/bluetooth": "Pair and manage headphones and speakers",
    "wireless/bluetooth/pair": "Confirm the pairing",
    "wireless/bluetooth/detail": "Details of this device",
    "wireless/bluetooth/forget": "Remove this device",
    "usb": "How the USB port is used",
    "streaming": "Your TIDAL and Qobuz accounts and how they play",
    "streaming/tidal/sign-in": "Sign in with your phone",
    "streaming/tidal/quality": "Applies from the next track",
    "streaming/tidal/sign-out": "Remove this account from the player",
    "streaming/qobuz/sign-in": "Sign in with your Qobuz account",
    "streaming/qobuz/quality": "Applies from the next track",
    "streaming/qobuz/sign-out": "Remove this account from the player",
}


# About page, below the info group: the Capstan wordmark and this one sentence
# (written as is in every theme, no trailing stop). No Sony or Walkman marks
# or model names — those are trademarks (see docs/TRADEMARKS.md).
ABOUT_INTRO_LINES = (
    "A lean, music-focused Linux distribution",
)
ABOUT_INTRO = " ".join(ABOUT_INTRO_LINES)
ABOUT_NOTICE_LINES = (
    "Independent open-source project.",
    "Not affiliated with Sony Group Corporation.",
)
ABOUT_NOTICE = " ".join(ABOUT_NOTICE_LINES)


# Settings > Home screen in a theme with no home screen (modern): the subtitle (sentence case).
NO_HOME_NOTE = "this theme has no home screen"


def description_for(page: str | None) -> str:
    if page == "home":
        try:
            from capstan_ui.homeprefs import theme_has_home

            if not theme_has_home():
                return NO_HOME_NOTE[:1].upper() + NO_HOME_NOTE[1:]
        except Exception:
            pass
    return DESCRIPTIONS.get(page or "", "")
