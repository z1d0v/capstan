-- capstan-shell.lua: session hook snippet for the system chrome.
-- Owned with the shell package; the session sources this from
-- hyprland.lua (or equivalent) so the bar starts even if the player
-- package is absent. Do not load this from capstan-player.lua.
--
-- capstan-input in the same release must call org.capstan.Shell at
-- /org/capstan/Shell (OpenShade, GoHome, IsLocked, LockActive). There
-- is no org.capstan.Osd compatibility name.

local capstan_env = "WAYLAND_DISPLAY DISPLAY XDG_RUNTIME_DIR DBUS_SESSION_BUS_ADDRESS HYPRLAND_INSTANCE_SIGNATURE"
hl.on("hyprland.start", function()
    hl.exec_cmd("systemctl --user import-environment " .. capstan_env
        .. " && systemctl --user start capstan-shell.service")
end)

-- Layers (gtk-layer-shell): wallpaper on background, widgets ("capstan-widgets") on bottom,
-- status bar ("capstan-bar") on top; shade ("capstan-shade"), button OSD ("capstan-osd") and lock on overlay.
-- Layer rules use Hyprland 0.57's hl.layer_rule at config-load time. Do not
-- apply them with a blocking os.execute/io.popen/hyprctl call from a
-- hyprland.start callback: that deadlocks the compositor (callbacks run
-- on Hyprland's main loop). no_anim matches the no-animation policy on
-- this panel (llvmpipe, no GPU). Do not enable blur.
hl.layer_rule({ match = { namespace = "capstan-osd" }, no_anim = true })
hl.layer_rule({ match = { namespace = "capstan-bar" }, no_anim = true })
hl.layer_rule({ match = { namespace = "capstan-shade" }, no_anim = true })
hl.layer_rule({ match = { namespace = "capstan-power" }, no_anim = true })
hl.layer_rule({ match = { namespace = "capstan-lock" }, no_anim = true })
hl.layer_rule({ match = { namespace = "capstan-widgets" }, no_anim = true })
