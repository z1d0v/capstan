-- SPDX-License-Identifier: MIT
-- Minimal Omarchy-Mobile-style start for the NW-WM1AM2 (5" 720x1280 ST7703, portrait like Sony's UI).
-- Lean: no blur, shadows or animations (rendering is software/llvmpipe on this kernel). Hyprland 0.57 Lua config.
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1.5 })
hl.env("XCURSOR_SIZE", "24")
hl.env("LANG", "en_US.UTF-8")
hl.config({
    general    = { gaps_in = 4, gaps_out = 6, border_size = 2, layout = "master" },
    decoration = { rounding = 8, shadow = { enabled = false }, blur = { enabled = false } },
    animations = { enabled = false },
    misc       = { disable_hyprland_logo = true, disable_splash_rendering = true, force_default_wallpaper = 0, background_color = "rgb(000000)", disable_watchdog_warning = true },
    input      = { follow_mouse = 1 },
})
local mod = "SUPER"
hl.bind(mod .. " + Return", hl.dsp.exec_cmd("foot"))
hl.bind(mod .. " + Q", hl.dsp.window.close())
hl.bind(mod .. " + SHIFT + E", hl.dsp.exit())
-- No terminal at start: the home screen is capstan-widgets (SUPER+Return still opens foot).

-- Player/widget binds (capstan-player).
local capstanp = os.getenv("HOME") .. "/.config/hypr/capstan-player.lua"
local fh = io.open(capstanp, "r")
if fh then
  fh:close()
  dofile(capstanp)
end

-- Active Capstan theme (colours, rounding, cursor). `capstan-theme set`
-- points ~/.config/capstan/theme/current at the resolved theme. Missing
-- file is ignored, so this config still runs before a theme is installed.
local themep = os.getenv("HOME") .. "/.config/capstan/theme/current/hyprland.lua"
fh = io.open(themep, "r")
if fh then
  fh:close()
  dofile(themep)
end
-- Always keep the compositor lean on this panel (llvmpipe), even if a
-- ported theme file tries to turn blur, shadows or animations on.
-- The Walkman is a touchscreen: never draw a pointer. wvkbd and the
-- OSD still get touch events; this only hides the cursor image.
-- cursor:invisible exists since Hyprland 0.51 (this session is 0.57).
hl.config({
    decoration = { shadow = { enabled = false }, blur = { enabled = false } },
    animations = { enabled = false },
    cursor     = { invisible = true, hide_on_touch = true },
    -- capstan-hyprland.service already supervises the compositor. Our
    -- capstan-start-hyprland execs Hyprland without --watchdog-fd (a real
    -- watchdog would fight systemd Restart=). Silence the red 15s
    -- banner: "Hyprland was started without start-hyprland. This is
    -- strongly discouraged unless you are in a debugging environment."
    misc       = { disable_watchdog_warning = true },
})

-- Start session units only after Hyprland is up and the Wayland socket
-- is serving. Never run systemctl at config-load time: capstan-shell is
-- Type=dbus and needs Wayland/Gtk, so a blocking
-- `systemctl --user start capstan-session.target` here deadlocks the
-- compositor until the start times out (hyprctl hangs, Gtk cannot init).
-- graphical-session.target has RefuseManualStart=yes — do not start it.
-- XDG_SESSION_TYPE may be missing from the process environment, so set
-- the session identity explicitly, then import, then start the session
-- and wallpaper units with --no-block.
-- capstan-player.lua still starts player and widgets from its own
-- hyprland.start hook (see that file; do not edit the player-dev tree).
local capstan_env = "WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE HYPRLAND_INSTANCE_SIGNATURE DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS"
-- One hl.exec_cmd line, same style as capstan-player.lua. A nested
-- /bin/sh -c with a multi-line quoted script did not actually start
-- the session or wallpaper units after the 20261115-4 restart.
hl.on("hyprland.start", function()
    hl.exec_cmd(
        "XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland "
        .. "systemctl --user set-environment XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland "
        .. "&& XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland "
        .. "systemctl --user import-environment " .. capstan_env .. " "
        .. "&& { command -v dbus-update-activation-environment >/dev/null 2>&1 "
        .. "&& XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland "
        .. "dbus-update-activation-environment --systemd " .. capstan_env .. " || true; } "
        .. "&& systemctl --user --no-block start capstan-session.target "
        .. "&& systemctl --user --no-block start capstan-wallpaper.service capstan-wallpaper.path capstan-wallpaper-wayland.path"
    )
end)

-- Source capstan-shell's hook if present. Prefer the Lua snippet (this
-- session is Hyprland 0.57 Lua). The dofile of capstan-shell.lua stays;
-- Sony player dev owns that file and (from m3) declares native
-- hl.layer_rule at config load. Do not read capstan-shell.conf or apply
-- layerrules from this hook. Never call hyprctl or os.execute from this
-- file: a synchronous hyprctl from Lua runs on the compositor main loop
-- and deadlocks IPC. Paths are the ones the shell package /
-- install-user.sh already install; this package does not ship a copy.
local function first_readable(paths)
    for _, p in ipairs(paths) do
        local f = io.open(p, "r")
        if f then
            f:close()
            return p
        end
    end
    return nil
end
local home = os.getenv("HOME") or ""
local shell_lua = first_readable({
    home .. "/.local/share/capstan-shell/hyprland/capstan-shell.lua",
    "/usr/share/capstan-shell/hyprland/capstan-shell.lua",
})
if shell_lua then
    dofile(shell_lua)
end
