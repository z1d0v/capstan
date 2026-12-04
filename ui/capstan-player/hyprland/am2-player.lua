-- Compat shim (Capstan migration). The session hyprland.lua dofile()s this
-- path; the real binds now live in capstan-player.lua next to it.
-- Do not add binds here.
local f = os.getenv("HOME") .. "/.config/hypr/capstan-player.lua"
local h = io.open(f, "r")
if h ~= nil then
    h:close()
    dofile(f)
end
