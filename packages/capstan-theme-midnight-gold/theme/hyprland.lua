-- Capstan theme: Midnight Gold
-- Colours, rounding and cursor only. Do not enable blur, shadows or
-- animations — the device panel is composited with llvmpipe.
-- theme.toml lengths are dp; `capstan-theme set` rewrites the
-- applied copy in panel pixels. This shipped file keeps the dp
-- numbers as a fallback. The session re-asserts the lean lock.
hl.env("XCURSOR_THEME", "Adwaita")
hl.env("XCURSOR_SIZE", "24")
hl.env("HYPRCURSOR_SIZE", "24")
hl.config({
    general = {
        border_size = 2,
        col = {
            active_border   = "rgba(e8b730ee)",
            inactive_border = "rgba(c5ae84aa)",
        },
    },
    decoration = {
        rounding = 3,
        shadow = { enabled = false },
        blur   = { enabled = false },
    },
    animations = { enabled = false },
    misc = { background_color = "rgb(0b1c3a)" },
})
