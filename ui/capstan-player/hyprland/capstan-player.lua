-- capstan-player.lua: capstan-player / capstan-widgets / capstan-player-ui binds for the
-- NW-WM1AM2 on Capstan (Hyprland 0.57 Lua config).
-- Loaded through the compat shim ~/.config/hypr/am2-player.lua, which Sony
-- Hacker's hyprland.lua already dofile()s.
-- Hardware keys (evdev codes, from capstan-input notes): 115 vol up, 114 vol down,
-- 164 play/pause, 163 next, 165 previous. Hyprland matches them as XF86 keysyms
-- (xkb "code:" values are evdev + 8: 123, 122, 172, 171, 173).
-- Controls go to capstan-player's MPRIS name org.mpris.MediaPlayer2.capstan with
-- dbus-send (no extra dependency; playerctl -p capstan works too). locked = true so the keys still work
-- when the screen is off; the hold switch grabs the keys itself.

local mpris = "dbus-send --session --type=method_call --dest=org.mpris.MediaPlayer2.capstan "
    .. "/org/mpris/MediaPlayer2 org.mpris.MediaPlayer2.Player."

hl.bind("XF86AudioPlay",  hl.dsp.exec_cmd(mpris .. "PlayPause"), { locked = true, desc = "play/pause" })
hl.bind("XF86AudioPause", hl.dsp.exec_cmd(mpris .. "PlayPause"), { locked = true, desc = "play/pause" })
hl.bind("XF86AudioNext",  hl.dsp.exec_cmd(mpris .. "Next"),      { locked = true, desc = "next track" })
hl.bind("XF86AudioPrev",  hl.dsp.exec_cmd(mpris .. "Previous"),  { locked = true, desc = "previous track" })

-- Volume keys: left off on purpose. capstan-player has no volume command of its own
-- yet (MPRIS Volume passes straight to MPD's hardware mixer, master 0 to 120,
-- about 0.5 dB per step), and output/amp changes must be wrapped in
-- "analog playback mute". Enable once capstan-player ships a safe stepped volume command.
-- hl.bind("XF86AudioRaiseVolume", hl.dsp.exec_cmd("capstan-player-volume +1"), { locked = true, repeating = true })
-- hl.bind("XF86AudioLowerVolume", hl.dsp.exec_cmd("capstan-player-volume -1"), { locked = true, repeating = true })

-- Startup: capstan-widgets is the home screen on every boot. Hyprland owns the
-- lifecycle: the units are started (never enabled), so nothing runs outside a
-- Hyprland session. One shell line so the env import finishes before the start.
-- capstan-player.service pulls in mpd.service (Wants=), which reads
-- ~/.config/mpd/mpd.conf, which includes /usr/share/capstan/mpd/outputs.conf
-- (outputs named bitperfect and dsp) and optionally
-- /var/lib/capstan/mpd/replaygain.conf. capstan-player never autoplays.
-- capstan-shell (bar, shade, OSD, lock) is started by the session
-- (capstan-session.target / hyprland.lua), not from this file.
local capstan_env = "WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS HYPRLAND_INSTANCE_SIGNATURE"
hl.on("hyprland.start", function()
    hl.exec_cmd("systemctl --user import-environment " .. capstan_env
        .. " && systemctl --user start capstan-player.service capstan-widgets.service")
end)
-- Layers (gtk-layer-shell): wallpaper on background, widgets ("capstan-widgets") on bottom,
-- status bar ("capstan-bar") on top; shade ("capstan-shade"), button OSD ("capstan-osd") and lock on overlay.
-- Layer rules (no_anim) are declared in capstan-shell.lua with hl.layer_rule.
-- Do not apply them here with os.execute, io.popen, or a blocking hyprctl call.

-- Full-screen player (capstan-player-ui): opened by a tap on the audio player
-- tile (capstan-player-open player -> OpenView). It is a normal fullscreen
-- window; there is no hardware back key on the AM2 (gpio-keys has only
-- volume, previous, play/pause, next; power belongs to capstan-input), so it
-- closes with a swipe down on the cover or Escape. Nothing to bind here.
