"""Help-sheet texts for the settings pages (sentence case paragraphs)."""
from __future__ import annotations

from typing import Any, Mapping


def _dim_level() -> int:
    try:
        from capstan_shell.displayctl import DEFAULT_DIM_LEVEL

        return int(DEFAULT_DIM_LEVEL)
    except Exception:
        return 20


def help_title(topic: str) -> str:
    if topic.startswith("licence:"):
        return topic.split(":", 1)[1]
    return {"always-on": "always-on screen", "battery-care": "battery care",
            "direct-dc": "Direct DC",
            "lowpower": "low-power audio",
            "home-library": "library stats", "home-nowplaying": "audio player",
            "boot-to-player": "open player at startup",
            "wifi": "wi-fi", "bluetooth": "bluetooth", "country": "country",
            "auto-join": "auto-join", "stream-dsee": "DSEE Ultimate", "cover-match": "match background to cover"}.get(topic, "")


def help_body(topic: str, about: Mapping[str, Any] | None = None, *, wifi_join: bool = False, bt_pair: bool = False) -> str:
    if topic == "always-on":
        return (
            f"When the screen timeout passes while a track is playing, the screen dims to {_dim_level()}% "
            "instead of turning off. It shows the clock, the track and its progress, and the clock "
            "moves a few pixels each minute to protect the screen.\n\n"
            "The screen turns off when playback stops or is paused. Any touch or button wakes it."
        )
    if topic == "cover-match":
        return ("The player's background takes a colour from the album cover, with contrasting "
                "text and controls. The colour is worked out on the player the first time a cover "
                "plays, then remembered. It changes only when the cover changes.\n\n"
                "Grey or black-and-white covers keep the usual background. Other pages are not "
                "changed.")
    if topic == "battery-care":
        return (
            "Battery care stops charging at about 4.21 V instead of 4.32 V, so a full charge holds a "
            "little less but the battery ages more slowly. Expect about 10% less playback time per "
            "charge.\n\n"
            "Turn it off before a long trip when you need the most playback time. The change applies "
            "at once, without a restart."
        )
    if topic == "direct-dc":
        return (
            "Direct DC runs this device directly from USB power without charging the battery, keeping "
            "the battery idle as a backup. Ideal for desktop or USB DAC listening.\n\n"
            "If the battery ever drops to 40% while plugged in, Capstan automatically tops it up to "
            "60% and then returns to Direct DC."
        )
    if topic == "lowpower":
        return (
            "Plays plain stereo PCM (44.1 to 192 kHz) through this device's low-power Cortex-M7 core "
            "while the screen is off. Between refills of its 32-second audio buffer, the main processors "
            "enter light sleep on battery for longer playback time.\n\n"
            "Switches happen cleanly at the next track boundary and never alter DSD, streaming, "
            "Bluetooth, or active sound effects."
        )
    if topic == "home-library":
        return ("The library tile shows album, track and artist counts on the home screen. "
                "A tap opens the library.")
    if topic == "home-nowplaying":
        return ("Now playing shows the current track and artwork at the top of the home screen. The play "
                "button starts or pauses playback; a tap elsewhere opens the player.")
    if topic == "boot-to-player":
        return ("When this is on, the player opens by itself after this device starts, the same as "
                "tapping Library on the home screen. Swipe up from the bottom still goes home. "
                "If the player cannot open, the home screen is shown instead.")
    if topic == "wifi":
        if wifi_join:
            return ("Turns the Wi-Fi radio on or off. When it is on, nearby networks are listed "
                    "with their signal. Tap a network to join it, or open a known network to "
                    "change auto-join or forget it.")
        return ("Turns the Wi-Fi radio on or off. When it is on, nearby networks are listed with "
                "their signal.")
    if topic == "stream-dsee":
        return ("DSEE Ultimate restores detail in TIDAL and Qobuz tracks at 44.1 or 48 kHz. Hi-res "
                "tracks are never changed and stay bit-perfect.\n\n"
                "A change applies from the next track. Streams use this switch, not the DSEE switch "
                "on the Sound page, which is for your own tracks.")
    if topic == "auto-join":
        return "When this is on, the player rejoins the network when it is in range"
    if topic == "bluetooth":
        if bt_pair:
            return ("Turns Bluetooth on or off. When it is on, paired devices are listed "
                    "first, then others nearby. Tap a device to pair it, or open a paired "
                    "device to connect, disconnect or forget it.")
        return ("Turns Bluetooth on or off. When it is on, nearby devices are listed.")
    if topic == "country":
        return ("The country sets which Wi-Fi channels and transmit power may be used. "
                "Auto uses the country for this device's time zone, or the world rules "
                "if there isn't one. World is the default on a fresh install.")
    if topic.startswith("licence:"):
        pkg = topic.split(":", 1)[1]
        for lic in (about or {}).get("licences") or []:
            if lic.get("package") == pkg:
                return str(lic.get("text") or "")
    return ""
