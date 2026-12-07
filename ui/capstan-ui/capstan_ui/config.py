"""Environment knobs: one table of every CAPSTAN_* variable, and the one reader.

Every read of a CAPSTAN_* variable goes through get(), so the full list and the
defaults are in KNOBS and in docs/CONFIG.md (python -m capstan_ui.config prints
it). get() looks at os.environ on every call, so tests can patch it freely.

Groups: player (library and MPD), status (runtime status files under the run
dir), ui (toolkit and player UI), settings, shell, widgets, dev (preview probes).
"""
from __future__ import annotations

import os
from typing import NamedTuple, overload


class Knob(NamedTuple):
    name: str
    group: str
    default: str   # what applies when the variable is unset ("built-in default": see the reading module)
    doc: str


@overload
def get(name: str) -> str | None: ...
@overload
def get(name: str, default: str) -> str: ...


def get(name: str, default: str | None = None) -> str | None:
    """os.environ.get(name, default) for a CAPSTAN_* variable."""
    return os.environ.get(name, default)


KNOBS: tuple[Knob, ...] = (
    Knob('CAPSTAN_ALBUMS', 'player', 'built-in default',
         'Directory of per-album notes'),
    Knob('CAPSTAN_ART_CACHE', 'player', 'built-in default',
         'Cover-art thumbnail cache directory'),
    Knob('CAPSTAN_AUDIO_SOCK', 'status', '$CAPSTAN_RUN_DIR/audio.sock',
         'Audio route control socket'),
    Knob('CAPSTAN_AUDIO_STATUS', 'status', 'built-in default',
         'Audio route status file'),
    Knob('CAPSTAN_BACKLIGHT_DIR', 'status', 'built-in default',
         'Backlight sysfs root (tests)'),
    Knob('CAPSTAN_BATTERY_CARE_ICON', 'ui', 'built-in default',
         'Status-bar icon for Battery Care, supplied by the device overlay'),
    Knob('CAPSTAN_BATTERY_CARE_MODE', 'ui', 'built-in default',
         'Battery Care mode file (tests, dev)'),
    Knob('CAPSTAN_BATTERY_CHARGER_STATUS', 'ui', 'built-in default',
         'Charger status file (tests, dev)'),
    Knob('CAPSTAN_BIOS', 'player', 'built-in default',
         'Directory of artist bios'),
    Knob('CAPSTAN_BLUETOOTH_STATUS', 'status', 'built-in default',
         'Bluetooth status file'),
    Knob('CAPSTAN_BT_PAIR', 'settings', 'on',
         'off disables the in-app Bluetooth pairing flow'),
    Knob('CAPSTAN_CACHE_DIR', 'ui', 'built-in default',
         'Cache directory for derived colours'),
    Knob('CAPSTAN_COMPOSITOR', 'ui', 'built-in default',
         'Force the compositor backend: sway or hyprland'),
    Knob('CAPSTAN_COMPOSITOR_PY', 'ui', 'built-in default',
         'Path of the compositor helper script (tests)'),
    Knob('CAPSTAN_DEVICE_JSON', 'ui', 'built-in default',
         'Device description file'),
    Knob('CAPSTAN_DISPLAY_CONF', 'shell', 'built-in default',
         'Display timeouts file'),
    Knob('CAPSTAN_DISPLAY_TRIM', 'ui', 'on',
         '0, off or no turns off title trimming'),
    Knob('CAPSTAN_DRM_DIR', 'status', 'built-in default',
         'DRM sysfs root (tests)'),
    Knob('CAPSTAN_DSP_DIR', 'settings', '/run/user/<uid>/capstan-dsp',
         'Directory of DSP presets'),
    Knob('CAPSTAN_FASTBOOT', 'ui', 'on',
         '0, off or no disables the cached-PNG fast-boot path in capstan-player-ui'),
    Knob('CAPSTAN_HOLD_STATE', 'status', 'built-in default',
         'Hold-key state file'),
    Knob('CAPSTAN_HOME_PREFS', 'ui', '~/.config/capstan-player/home.json',
         'Home screen preferences file'),
    Knob('CAPSTAN_HYPRCTL', 'ui', 'hyprctl',
         'hyprctl binary (tests)'),
    Knob('CAPSTAN_LAST_STATE', 'ui', 'built-in default',
         'Last player screen file'),
    Knob('CAPSTAN_LIBRARY_CONF', 'player', 'built-in default',
         'Library roots file'),
    Knob('CAPSTAN_LIBRARY_DB', 'player', 'built-in default',
         'Library index database'),
    Knob('CAPSTAN_LIBRARY_ROOTS', 'player', 'built-in default',
         'Colon-separated library roots'),
    Knob('CAPSTAN_MINI_ALIGN', 'dev', 'total-center',
         'Mini player button alignment: right or total-center'),
    Knob('CAPSTAN_MPD_HOST', 'player', 'built-in default',
         'MPD host'),
    Knob('CAPSTAN_MPD_PORT', 'player', '6600',
         'MPD port'),
    Knob('CAPSTAN_MPD_SOCKET', 'player', 'built-in default',
         'MPD unix socket'),
    Knob('CAPSTAN_MPRIS_BUS_NAME', 'player', 'built-in default',
         'D-Bus name used for MPRIS and the open-view call (tests)'),
    Knob('CAPSTAN_MUSIC_CARD', 'player', 'built-in default',
         'UUID or path of the music storage card'),
    Knob('CAPSTAN_MUSIC_DIR', 'player', 'built-in default',
         'Music root used to resolve queue paths'),
    Knob('CAPSTAN_OPEN_VIEW_EXEC', 'player', 'built-in default',
         'Command run instead of the open-view D-Bus call (tests, dev)'),
    Knob('CAPSTAN_OSD_EVENT', 'status', '$CAPSTAN_RUN_DIR/osd-event',
         'OSD event file'),
    Knob('CAPSTAN_OSK', 'ui', 'built-in default',
         'Force the on-screen keyboard on or off'),
    Knob('CAPSTAN_OSK_BIN', 'ui', 'built-in default',
         'On-screen keyboard wrapper binary'),
    Knob('CAPSTAN_OSK_BIN_REAL', 'ui', 'built-in default',
         'On-screen keyboard binary the wrapper starts'),
    Knob('CAPSTAN_OSK_HEIGHT', 'ui', 'built-in default',
         'Keyboard strip height in logical px'),
    Knob('CAPSTAN_OUTPUTSCALE_REEXEC', 'ui', 'unset',
         'Internal: set when the process re-executed itself after a scale change'),
    Knob('CAPSTAN_OUTPUTSCALE_SWAY', 'ui', 'on',
         '0 turns off sway output-scale tracking'),
    Knob('CAPSTAN_PATH_CONF', 'player', 'built-in default',
         'Storage path file'),
    Knob('CAPSTAN_PLAYER_MODE_FILE', 'ui', '$XDG_RUNTIME_DIR/capstan/player-mode.json',
         'Shared library vs streaming player mode file'),
    Knob('CAPSTAN_PLAYER_PREFS', 'ui', '~/.config/capstan-player/player.json',
         'Player preferences file'),
    Knob('CAPSTAN_RADIO_SETTINGS', 'settings', 'on',
         '0 hides the wireless settings pages'),
    Knob('CAPSTAN_RADIO_STATUS', 'status', 'built-in default',
         'Wi-Fi and Bluetooth radio status file'),
    Knob('CAPSTAN_REEXEC_HELD_BUS_FD', 'ui', 'unset',
         'Internal: D-Bus connection fd passed across a re-exec'),
    Knob('CAPSTAN_REPLAYGAIN', 'player', 'built-in default',
         'ReplayGain state file'),
    Knob('CAPSTAN_RUN_DIR', 'status', 'built-in default',
         'Directory of the runtime status files'),
    Knob('CAPSTAN_SCREEN_STATE', 'status', 'built-in default',
         'Screen on/off file'),
    Knob('CAPSTAN_SETTINGS_EXEC', 'settings', 'built-in default',
         'Command that opens Settings (tests, dev)'),
    Knob('CAPSTAN_SHADE_MOTION_SCRIM', 'shell', 'off',
         '1 shows the motion scrim while the shade moves'),
    Knob('CAPSTAN_SHADE_PULL_SOCK', 'shell', 'built-in default',
         'Shade pull socket; 0 or off disables it'),
    Knob('CAPSTAN_SOUND', 'player', 'built-in default',
         "Sound settings file (`sound.json`) of the player's Sound page and the shade"),
    Knob('CAPSTAN_STATE_DIR', 'ui', 'built-in default',
         'Player UI state directory'),
    Knob('CAPSTAN_STATS', 'player', 'built-in default',
         'Library stats file read by the home widgets'),
    Knob('CAPSTAN_STREAM_CACHE', 'ui', '~/.cache/capstan-player/stream',
         'Browse snapshot and cover cache for in-player streaming mode'),
    Knob('CAPSTAN_STREAM_RUN_DIR', 'status', '$XDG_RUNTIME_DIR/capstan-stream',
         'Runtime directory of the optional capstan-stream daemon'),
    Knob('CAPSTAN_STREAM_SOCK', 'status', '$CAPSTAN_STREAM_RUN_DIR/stream.sock',
         'capstan-stream control socket (optional package)'),
    Knob('CAPSTAN_STREAM_STATUS', 'status', '$CAPSTAN_STREAM_RUN_DIR/stream.json',
         'capstan-stream status file (optional package)'),
    Knob('CAPSTAN_STRICT_TEXT', 'ui', 'off',
         '1 makes the no-ellipsis text rule raise (tests)'),
    Knob('CAPSTAN_SWAYMSG', 'ui', 'swaymsg',
         'swaymsg binary (tests)'),
    Knob('CAPSTAN_SYS_SOCK', 'status', 'built-in default',
         'System-control socket'),
    Knob('CAPSTAN_SYS_STATUS', 'status', 'built-in default',
         'System status file'),
    Knob('CAPSTAN_THEMES_DIR', 'ui', '/usr/share/capstan/themes',
         'Directory of installed themes'),
    Knob('CAPSTAN_THEME_CACHE', 'ui', 'on',
         '0 turns off the parsed-theme cache'),
    Knob('CAPSTAN_THEME_CLI', 'settings', 'built-in default',
         'Theme command used by Settings'),
    Knob('CAPSTAN_THEME_DIR', 'ui', 'built-in default',
         'Use this theme directory (previews, tests)'),
    Knob('CAPSTAN_THEME_MODE', 'ui', 'built-in default',
         'dark or bright (previews, tests)'),
    Knob('CAPSTAN_THEME_RELOAD', 'status', 'built-in default',
         'Theme-reload stamp file'),
    Knob('CAPSTAN_THEME_THUMBS', 'settings', 'built-in default',
         'Theme thumbnail cache directory'),
    Knob('CAPSTAN_THEME_WALLPAPER', 'ui', 'built-in default',
         'Wallpaper option id of the active theme (previews, tests)'),
    Knob('CAPSTAN_TOP_SWIPE', 'ui', 'on',
         '0 turns off the automatic top-zone swipe down to quick settings (capstan_ui.topswipe)'),
    Knob('CAPSTAN_TRACE', 'ui', 'off',
         '1 logs frame timings'),
    Knob('CAPSTAN_UI_EXEC', 'player', 'built-in default',
         'Command that starts the player UI instead of the unit (tests, dev)'),
    Knob('CAPSTAN_UI_FADE', 'ui', 'on',
         '0, off or no turns off the player fade'),
    Knob('CAPSTAN_UI_OPAQUE', 'ui', 'on',
         '0, off, no or false turns off opaque-region hints'),
    Knob('CAPSTAN_UI_SCALE', 'ui', 'built-in default',
         'Force the UI scale'),
    Knob('CAPSTAN_UI_TILES', 'ui', 'on',
         '0, off or no turns off the cached list tiles'),
    Knob('CAPSTAN_UI_WINDOWED', 'ui', 'off',
         'Run as normal windows (no layer-shell) for previews'),
    Knob('CAPSTAN_USB_PREFS', 'shell', '~/.config/capstan-shell/usb.json',
         'USB warning preferences file'),
    Knob('CAPSTAN_VINYL', 'widgets', 'built-in default',
         '1 forces the vinyl page available (previews)'),
    Knob('CAPSTAN_WIFI_JOIN', 'settings', 'on',
         'off disables the in-app Wi-Fi join flow'),
)

BY_NAME: dict[str, Knob] = {k.name: k for k in KNOBS}


def markdown() -> str:
    """The table in docs/CONFIG.md."""
    out = ["| Variable | Group | Default | What it does |", "|---|---|---|---|"]
    for k in KNOBS:
        out.append(f"| `{k.name}` | {k.group} | {k.default} | {k.doc} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(markdown(), end="")
