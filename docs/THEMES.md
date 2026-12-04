# Capstan themes

Capstan can switch looks without rebuilding the player or widgets. A theme
is more than a palette: it can also swap icons, layout tokens (corner
radius, spacing, button style), the wallpaper, the cursor, optional UI
sounds, optional per-screen assets and its own boot splash art (`splash/`,
shown from the next boot; see Boot splash below).

The layout follows Omarchy (`basecamp/omarchy`) closely enough that an
Omarchy theme can be dropped in and then filled out with Capstan keys.

Shipped themes:

| id                       | role                                                         |
|--------------------------|--------------------------------------------------------------|
| `midnight-gold`          | Optional (the default until 0.7.0). Gold-lit night: deep navy, gold accents, cream text and brushed-silver details, painted vinyl and tape motifs glowing on navy, from a tonearm to record-groove dunes; full width like Modern. Five painted wallpapers; Tonearm is the default. |
| `tokyo-night`            | Second theme. The Tokyo Night palette from Omarchy: indigo night, soft neon accents and painted rainy Tokyo scenes, from a neon skyline to a lamplit listening bar; full width like Modern. Also the base fallback when a key or file is missing. |
| `modern`                 | Default (0.8.0). Pure black pages, thin Inter type and no boxes: the cover art and the music do the work, with a muted gold for small accents; dark-only, sentence case, list-style settings pages, and the full-width layout template every theme shares. Self-contained (no `inherits`, does not need `tokyo-night`). Packaged as `capstan-theme-modern`. |
| `atlas-liner`            | Optional (0.8.0, replaces Retro 82). Retro analog homage: petrol night, copper accent, limestone text, Josefin Sans, full width like Modern, and five painted wallpapers (Skyline is the default). Self-contained (no `inherits`, no other theme package needed). Packaged as `capstan-theme-atlas-liner`. |
| `sage-bureau`            | Optional (0.8.0). Art deco homage: warm khaki paper, olive-brown ink, one sage-green accent, IBM Plex Sans, the full-width home and five painted deco street scenes (Record shop is the default). Self-contained. Packaged as `capstan-theme-sage-bureau`. |
| `washi`                  | Optional (0.8.0). Homage to Japan: washi paper, sumi ink, one crimson accent, Zen Kaku Gothic New with Shippori Mincho titles (full character sets, so Japanese metadata renders), the full-width home and five painted ink landscapes (Spring Fuji is the default). Self-contained. Packaged as `capstan-theme-washi`. |

```bash
capstan-theme list
capstan-theme list --json
capstan-theme current
capstan-theme current --json
capstan-theme set modern          # default
capstan-theme set midnight-gold   # also accepts "Midnight Gold"
capstan-theme set tokyo-night     # also accepts "Tokyo Night"
capstan-theme asset play          # resolved path, with fallback (prefers SVG)
capstan-theme metrics             # live panel JSON: width, height, dpi, scale, orientation
capstan-theme path
```

`capstan-theme set <id>` retargets `~/.config/capstan/theme/current` and
`current.name`, rewrites the reload stamp `~/.config/capstan/theme/reload`
as `<id> <unix-time>`, and (unless `--quiet`) reloads the compositor (sway or Hyprland, through
`capstan-compositor reload`), refreshes
the wallpaper unit, and sends SIGUSR1 to listening apps. There is no D-Bus
API. Unknown ids exit nonzero.

### `list --json` / `current --json`

`list --json` prints an array of theme records. `current --json` prints
one record, the active theme, with the same keys. `preview` is the
absolute path of the shipped 360x640 `preview.png`, or `null` if that
file is missing.

```json
[
  {
    "id": "midnight-gold",
    "name": "Midnight Gold",
    "description": "Gold-lit night: deep navy, gold accents, cream text and brushed-silver details, painted vinyl and tape motifs glowing on navy, from a tonearm to record-groove dunes; full width like Modern.",
    "author": "Capstan",
    "license": "CC0 1.0",
    "version": "2",
    "path": "/usr/share/capstan/themes/midnight-gold",
    "preview": "/usr/share/capstan/themes/midnight-gold/preview.png",
    "current": true
  }
]
```

Nothing here flashes the device. Applying a theme rewrites user-level
symlinks, reloads the compositor if it is running, and signals apps.

## Layout

| Path | Purpose |
|------|---------|
| `/usr/share/capstan/themes/<name>/` | System themes (one `capstan-theme-<id>` package each). Never edit in place; updates replace them. |
| `~/.config/capstan/themes/<name>/` | User themes. A directory with the same slug as a system theme is overlaid on top of it (user files win), the same way Omarchy does. |
| `~/.config/capstan/theme/current` | Symlink to the **resolved** active theme (assembled under `~/.local/state/capstan/theme/applied`). This is what apps should read. |
| `~/.config/capstan/theme/current.name` | Active theme id, one line. |
| `~/.config/capstan/theme/background` | Symlink to the active wallpaper file. |
| `~/.config/capstan/theme/reload` | Stamp file (`<id> <unix-time>`). `capstan-theme set` rewrites and `utime`s it. Watch this, or the `current` symlink, to reload. |
| `~/.config/foot/theme.ini` | Symlink to the active `foot.ini`. The skel `foot.ini` has `include=theme.ini`. |
| `~/.config/capstan/hooks/theme-set` | Optional executable hook; the theme id is `$1`. Extra hooks may be named `theme-set.*`. |

`/usr/share/capstan/themes/DEFAULT` contains `modern` (0.8.0; `midnight-gold` before). That is the
shipped *active* theme for new images and for `capstan-theme` when
nothing is set. Missing keys or files, after the inherit chain, still
fall back to `tokyo-night`, so decorations unique to one theme do not
leak into other themes.

`capstan-theme` seeds `/etc/skel` with the default theme, so a new user already has the symlink
and the foot include. The image build then applies `CAPSTAN_THEME` for the session user
(`image/setup-in-chroot.sh`).

## What we reused from Omarchy

- Theme directories under `/usr/share/<distro>/themes/<name>/`, with optional
  user themes under `~/.config/<distro>/themes/<name>/`.
- A user directory of the same name overlays the system theme.
- `colors.toml` as the canonical palette. Keys include both the current
  semantic set (`mode`, `accent`, `background`, `foreground`, `muted`,
  `selection`, `dark_background`, …) and the older ANSI set (`color0`–`color15`,
  `cursor`, `selection_background`). An Omarchy `colors.toml` is enough to
  generate `foot.ini`, `hyprland.lua` and `sway.conf`.
- `backgrounds/` for wallpapers, plus `icons.theme` and `keyboard.rgb` as
  optional compatibility files.
- `omarchy theme list|set|current`, including "Tokyo Night" → `tokyo-night`.
- Staging the applied theme, then swapping it in, so readers of `current`
  never see a half-written directory.
- A `theme-set` hook after the switch.

What we did not copy, on purpose:

- Omarchy's current active path is `~/.local/state/omarchy/current/theme`.
  Capstan keeps the shorter `~/.config/capstan/theme/current` symlink asked
  for here; the staged files still live under `~/.local/state/capstan/`.
- Template rendering with `yq` (`default/themed/*.tpl`). Capstan themes
  ship `foot.ini`, `hyprland.lua` and `sway.conf` already rendered, and `capstan-theme set`
  will generate them from `colors.toml` when a ported theme omits them.
- Omarchy-only extras we do not ship (neovim, vscode, chromium, hyprlock,
  waybar, unlock art). A theme may still include them; Capstan ignores them.
- Hyprland blur, shadows, animations and heavy fonts. The panel is
  720×1280 portrait, Sitronix ST7703, composited in software (sway's pixman
  renderer; [COMPOSITOR.md](COMPOSITOR.md)). sway has none of these; under the
  Hyprland fallback the session `hyprland.lua` re-asserts `blur`, `shadow` and
  `animations` off after the theme file is loaded.

## A theme directory

```
/usr/share/capstan/themes/tokyo-night/
  theme.toml          manifest (Capstan): fonts, layout, icons, assets, cursor
  colors.toml         palette (Omarchy + Capstan `chrome`)
  colors.json         the same palette, for loaders that prefer JSON
  hyprland.lua        colours, rounding, cursor only (Hyprland fallback)
  sway.conf           window colours and cursor only (sway session)
  foot.ini            foot colours, Omarchy/foot `[colors-dark]` layout
  icons.theme         optional, Omarchy-compat (GTK icon theme name)
  keyboard.rgb        optional, Omarchy-compat (six hex digits, no #)
  LICENSE
  README.md
  preview.png         360x640 portrait picker preview (shipped with every theme)
  icons/play.svg      SVG source, one file per logical name
  icons/play.png      96px RGBA raster of the same icon
  backgrounds/01-panel.svg                vector wallpaper (preferred)
  backgrounds/01-panel-portrait.svg       portrait composition
  backgrounds/01-panel-landscape.svg      landscape composition
  backgrounds/01-panel-portrait-720x1280.png
  backgrounds/01-panel-landscape-1280x720.png
  backgrounds/01-panel.png                portrait raster, kept for compatibility
  assets/…                     optional per-screen art (none shipped today)
  sounds/                      optional UI sounds (none shipped yet)
  metrics.json                 written into the *applied* theme by capstan-theme set
  resolved.json                dp and px/logical lengths for the live panel
```

Only `colors.toml` is required to *port* an Omarchy theme. A Capstan theme
that the player and widgets can fully restyle should also ship `theme.toml`
and the icons it wants to override.

### `theme.toml`

```toml
[theme]
id = "midnight-gold"
name = "Midnight Gold"
description = "…"
author = "Capstan"
version = "1"
license = "CC0 1.0"
inherits = "tokyo-night"   # optional; missing keys then fall back here, then to DEFAULT

# Font sizes and [layout] lengths are dp (1 dp = 1 px at 160 dpi).
[fonts]
# Optional UI typeface and weights. When family is set, the player,
# widgets, shell and settings use it (and a live theme switch picks it
# up). body_weight is Regular pad/button labels; title_weight is
# titles/headers (Medium); content_weight is Light values and content.
# Defaults: the mono role, body 400, title 700, content = body. Gold
# pad themes set IBM Plex Sans with Light/Regular/Medium and ship the
# files in fonts/.
family = "IBM Plex Sans"
body_weight = 400
title_weight = 500
content_weight = 300
ui = "IBM Plex Sans"
ui_size = 12
ui_weight = 400
mono = "DejaVu Sans Mono"
mono_size = 11
mono_weight = 400
display = "IBM Plex Sans"
display_size = 18
display_weight = 500

[layout]
radius = 8
radius_small = 4
radius_large = 16
gap = 8
gap_tight = 4
gap_loose = 16
pad = 12
pad_tight = 8
border_size = 2
button_style = "rounded"     # rounded | square | pill | bezel
control_style = "toggle"     # toggle | pads (default toggle)
text_size = "small"          # small | medium: named type scale (capstan_ui.typography)
button_height = 48
icon_size = 24
icon_size_sm = 16
icon_size_lg = 32
progress_height = 3
tile_cols = 3
tile_rows = 3
min_touch = 48              # minimum touch target, in dp
min_touch_px = 48           # historical alias, also dp

[wallpaper]
file = "backgrounds/01-panel"  # logical stem; SVG or best-fit raster is chosen
mode = "fill"

[cursor]
theme = "Adwaita"
size = 24

[icons]
play = "icons/play.svg"
# …every logical name listed below; a 96px PNG sits next to each SVG

[assets]
# optional per-screen art; none of the shipped themes declare any today

[sounds]
# click = "sounds/click.wav"       # reserved; omitted or missing file → fallback
```

Paths in the manifest are relative to that theme directory.

### `colors.toml` / `colors.json`

Canonical colour keys. Hex values with a leading `#`. `colors.json` is a
flat object of the same keys.

| Key | Role |
|-----|------|
| `mode` | `"dark"` or `"light"` |
| `accent` | Primary accent (links, play, progress, active border) |
| `selection` | Selection / highlight well |
| `muted` | De-emphasized text, tracks, dividers (ANSI `color8` fallback) |
| `chrome` | Capstan extension: metal / frame (silver on midnight-gold, grey-blue on Tokyo Night) |
| `background` | Primary surface |
| `dark_background` | Recessed surface, status well |
| `darker_background` | Page / wallpaper fallback |
| `lighter_background` | Raised surface, tiles, icon wells |
| `foreground` | Body text |
| `dark_foreground` | Secondary / disabled text |
| `light_foreground` | Emphasized body text |
| `bright_foreground` | Titles, icons |
| `cursor` | Caret / pointer ink |
| `selection_foreground` / `selection_background` | Selected text |
| `red` `green` `yellow` `blue` `magenta` `cyan` `orange` | Named hues (`red` is also the urgent / mute colour) |
| `spectrum_bar` | Capstan extension (0.8.0): spectrum page lines and peaks. Optional; every shipped theme sets it |
| `color0`–`color15` | ANSI terminal colours, as in Omarchy |

There is no `urgent` key; use `red`. Apps that already hard-code gold
`#E8B730` should read `accent` instead.

## App contract

`capstan-player` and `capstan-widgets` should treat
`~/.config/capstan/theme/current` as the active theme root.

### Load

1. Read `current/theme.toml` (optional sections may be absent). Lengths
   and font sizes are in dp.
2. Read `current/colors.toml` or `current/colors.json`.
3. Read `current/metrics.json` and `current/resolved.json` for the live
   panel scale and pre-converted px / compositor-logical values.
   `capstan-theme metrics` prints the same metrics JSON.
4. Read `current/sway.conf` / `current/hyprland.lua` only from the compositor itself (already hooked).
5. Resolve each icon, asset, wallpaper or sound by **logical name**, not by
   a hard-coded path (see below). Prefer SVG; rasters are picked by
   orientation and best fit.
6. On change: inotify `~/.config/capstan/theme/reload` (or the `current`
   symlink), and also handle `SIGUSR1`. `capstan-theme set` writes both by
   rename, so a directory monitor sees a move *to* `reload` / `current`.
   It sends `SIGUSR1` to the main process of `capstan-player`,
   `capstan-widgets`, `capstan-player-ui`, `capstan-settings` and
   `capstan-shell` (user units; only when the process has a SIGUSR1
   handler, so an app still starting is not ended by it) and to `foot`,
   and runs `capstan-compositor reload` when a compositor is up.

Python 3.11+ can use `tomllib`. Prefer the files under `current/`, not the
system tree, so a user overlay is honoured.

### Fallback

For every key and every file:

1. Active theme (`current/`), as declared in its `theme.toml` or as a
   conventional path (`icons/<name>.svg`, `icons/<name>.png`,
   `assets/<name>.png`, …).
2. The `theme.inherits` parent, if any (then that parent's parent).
3. The base fallback, `/usr/share/capstan/themes/tokyo-night/`.

`capstan-theme asset <name>` performs this lookup and prints the path.
A missing declaration is not an error; a missing file after the full chain
is. Never crash the UI if an optional sound or decorative asset is absent.

### Icon names

These logical names are the contract. Each shipped theme provides all of
them as `icons/<name>.svg` plus `icons/<name>.png` (96px). Prefer the SVG
when you can render it; otherwise use the PNG. Tint or colour as you need;
every shipped set uses the same line glyphs, already painted in that
theme's ink and accent.

**Transport:** `play` `pause` `play_pause` `stop` `next` `previous`
`seek_forward` `seek_back` `shuffle` `repeat` `repeat_one`

**Volume:** `volume` `volume_low` `volume_high` `volume_mute`

**Status:** `battery` `battery_charging` `battery_low` `battery_full`
`hold` `hold_off` `power`

**Jacks:** `jack` `jack_3_5` `jack_4_4` `jack_unplugged`

**Quality:** `hires` `dsd` `bitperfect`

**Navigation:** `back` `menu` `settings` `home` `search` `library` `eq` `sound`

**Library:** `folder` `album` `artist` `track` `playlist`
`favorite` `favorite_off` `more`

**Actions:** `add` `check` `lock` `chevron_right` `forward`

`chevron_right` is the small disclosure chevron for list rows and
"opens a submenu" hints; `forward` is the full-width arrow that pairs
with `back`. `check` is drawn in the accent colour (confirm / selected),
`lock` carries an accent keyhole. Names use underscores like every
other logical name (there is no `chevron-right` spelling).

### Named assets

`[assets]` is a free-form map of logical name → relative path. Apps should
look up names they understand and ignore the rest.

| Name | Used for | Shipped in |
|------|----------|------------|
No named decorative assets ship today. `[assets]` is still available
for a theme that wants one; a missing key or file must not crash the UI.

A theme that does not declare an optional asset does not inherit one
from the active default: the file fallback is `tokyo-night`. The player
should then hide the decoration, not invent one.

### Fonts and layout

Use `[fonts]` family names and sizes. Sizes are in **dp** (density-
independent pixels: 1 dp = 1 px at 160 dpi). Optional `family`,
`body_weight`, `title_weight` and `content_weight` set the UI typeface
and the Regular (pad/button labels) / Medium (titles) / Light (values
and content) weights; a live theme switch must pick these up
(`layout_signature` includes them). The image currently installs
`ttf-dejavu` only; the three gold pad themes also ship IBM Plex Sans
(OFL) in `fonts/`. Do not assume Inter, JetBrains Mono or a Nerd Font
unless a later package adds them. Keep faces light.

Use `[layout]` for corner radius, gaps, padding, `button_style`,
`control_style` (`pads` or `toggle`; default `toggle`, independent of
`button_style`), `text_size` (`small` or `medium`: the named type scale
from `capstan_ui.typography.TYPE_SCALE_TABLE`; pad themes add 4 px to it, the
gold themes use `medium`, Tokyo Night `small`; a theme without
it falls back to `[type]` plus the older `type_offset` design-px bump), icon
sizes, progress thickness and the minimum 48 dp touch target (`min_touch`,
also accepted as the historical `min_touch_px`). Convert with
`px = round(dp * metrics.scale)` for framebuffer pixels, or
`logical = round(dp * metrics.scale_logical)` for Wayland / compositor
coordinates (that divides out the compositor's monitor scale).
`resolved.json` already has both. Do not enable compositor blur or
animation from the app side either.

### Wallpaper, cursor, sounds

- Wallpaper: `capstan-theme set` resolves a raster (PNG) for
  `~/.config/capstan/theme/background` so swaybg can paint it (SVG is
  still preferred by `capstan-theme asset wallpaper`). The
  `capstan-wallpaper` user unit runs swaybg and restarts when the
  theme reload stamp changes. The script waits for the Wayland socket and
  for `capstan-compositor wait` (sway or Hyprland IPC, bounded, about 15 s
  in all) and exits non-zero if the compositor never answers, so `Restart=on-failure` can try again.
  The upper part of the midnight-gold wallpaper is kept calm so the widget panels stay
  readable. The theme also sets `misc.background_color`.
- Boot splash: each shipped theme has its own. The theme package ships a
  720×1280 PNG in `splash/` (`splash-<id>.png`) with a progress line in the
  theme's accent. On every theme change the UI writes the splash
  id and `capstan-splash-hint` builds a splash pack on AM2FAT from that art;
  the next boot shows it. If the pack is missing, damaged or the theme has
  no splash art, the boot shows the built-in fallback, Modern's dark
  splash. Switching themes never touches the boot partition; there is no
  `[boot]` table and `capstan-theme asset` has no `splash` name. Details:
  [SPLASH.md](SPLASH.md).
- Cursor: `[cursor] theme` / `size` (size in dp) are applied through the
  theme's generated `sway.conf` (`seat * xcursor_theme NAME SIZE`, size in
  logical px: 21 for 24 dp at scale 2) and `hyprland.lua` (`XCURSOR_THEME`,
  `XCURSOR_SIZE` in physical pixels). The sway session hides the cursor
  anyway (touch only). The default is Adwaita at 24 dp. No extra cursor
  package is shipped.
- Sounds: `[sounds]` keys such as `click` or `insert` are reserved. No
  wav/ogg files ship yet. If a key or file is missing, stay silent.

## How to add a theme

A minimal community theme only needs a folder under `~/.config/capstan/themes/<id>/`
(or `/usr/share/capstan/themes/<id>/`), a 3–6 colour `colors.toml`, a short `theme.toml`,
and 1–5 wallpaper PNGs:

1. Create `~/.config/capstan/themes/<id>/` (`<id>`: 1–31 chars of `[a-z0-9-]`, not starting with `-`).
2. Add `colors.toml` with as few as three core colours (`background`, `foreground`, `accent`, plus optional `lighter_background`/`surface`, `dark_foreground`/`muted`, `chrome`, or a full Omarchy `colors.toml`). Any omitted UI shades (`surface`, `text_dim`, `frame`, `bar_track`, `white`, `spectrum_bar`) are derived automatically from your core colours, and dark vs bright mode is auto-detected from your palette and default wallpaper.
3. Add a minimal `theme.toml` (no `[icons]`, `[cursor]`, or boilerplate `[layout]` needed — layout, typography scale, covers-only album grid, near-full-width mini-player, and Modern's CC0 icons are provided automatically):

```toml
[theme]
id = "amber-paper"
name = "Amber paper"
description = "Warm paper, espresso ink, amber accent."
author = "You"
version = "1"
license = "CC0 1.0"

[wallpaper]
default = "linen"
file = "backgrounds/linen"
options = [
  { id = "linen", name = "Linen", file = "backgrounds/linen" },
]
```

4. Drop 1–5 wallpapers in `backgrounds/` (`<stem>-portrait-720x1280.png` or `<stem>.png`).
5. **Optional overrides** (only add what you want to customise):
   - `fonts/` + `[fonts]` table for custom typefaces (otherwise inherits Modern's Inter).
   - `icons/<name>.svg` (auto-discovered by logical name, no `[icons]` table required; missing icons fall back to Modern's CC0 set and are tinted from your palette).
   - `[layout]` shape overrides (`radius`, `radius_small`, `button_style`, `progress_height`).
   - `seal/seal.png` + `[look] seal = "seal/seal.png"` for the About page emblem.
   - `splash/splash-<id>.png` (or `splash/splash.png`): a 720×1280 PNG with a 240×3 progress bar at `x=240` in your `colors.toml` `accent` colour — picked up automatically by `capstan-splash-hint` and `capstan-splash-pack`.
6. Run `capstan-theme set <id>` (or select it in Settings → Theme).

To tweak a stock theme without forking it, put only the overridden files
in `~/.config/capstan/themes/<same-id>/` and set the theme again.

## Resolution independence

Themes must not assume the panel's 720×1280 portrait mode.
Another build, a future panel, or a landscape transform should keep
the same physical sizes.

`capstan-theme` measures the panel, preferring the live compositor's
outputs through `capstan-compositor outputs` (sway `get_outputs` or
`hyprctl monitors -j`: mode size, scale, transform; `DSI-1` or the focused
output) and filling gaps from DRM (`/sys/class/drm/card*-*`,
including EDID physical size when present). If neither is available it
falls back to the known NW-WM1AM2 / WM1ZM2 ST7703 figures: 720×1280
pixels, 65 mm × 117 mm, compositor scale 2 (the sway session).

```bash
capstan-theme metrics
```

writes nothing; it prints JSON like:

```json
{
  "width": 720,
  "height": 1280,
  "physical_width_mm": 65,
  "physical_height_mm": 117,
  "dpi": 278.74,
  "scale": 1.7421,
  "scale_logical": 0.871,
  "compositor_scale": 2.0,
  "orientation": "portrait",
  "transform": 0
}
```

`scale` is `dpi / 160` and converts dp to framebuffer pixels.
`scale_logical` is `scale / compositor_scale` and converts dp to
Wayland logical coordinates: 0.871 under sway at scale 2 (360×640 logical),
1.0888 under Hyprland at 1.6 (450×800). `orientation` is `portrait`
when height ≥ width, else `landscape`, after the current transform.
`capstan-theme set` writes the same object to
`~/.config/capstan/theme/current/metrics.json`, and a
`resolved.json` next to it with every layout and font length in dp,
px and logical pixels.

### Assets

`capstan-theme asset <name>` (and the wallpaper symlink) picks files
in this order:

1. An orientation-specific SVG (`01-panel-portrait.svg` or a
   `portrait/` subdirectory).
2. A generic SVG (`01-panel.svg`).
3. The best-fit raster for this orientation: the smallest file whose
   width and height cover the panel, otherwise the largest. Size is
   read from a `WIDTHxHEIGHT` suffix in the filename, or from the PNG
   / SVG itself.

A declared path in `theme.toml` is a logical stem. Extensions and
variant suffixes are added by the resolver, so
`file = "backgrounds/01-panel"` and `file = "backgrounds/01-panel.png"`
are equivalent.

## sway, Hyprland and foot

The sway session config (`/usr/share/capstan/sway/config`) includes
`~/.config/capstan/theme/current/sway.conf`; sway skips a missing include,
so the session still starts without a theme. `capstan-theme set` always
regenerates `sway.conf` for the live scale.

Under the Hyprland fallback, `~/.config/hypr/hyprland.lua` loads the theme with a guarded `dofile` of
`~/.config/capstan/theme/current/hyprland.lua` (same style as the
`capstan-player.lua` loader). If the file is missing, the session still
starts, with the existing black background. After the dofile, the session
config forces blur, shadows and animations off.

foot reads `include=theme.ini` from `~/.config/foot/foot.ini`. New
terminals pick up a theme change immediately. Running `foot` instances
are sent `SIGUSR1` (harmless if a given build ignores it).

## Licences

- `tokyo-night` palette: Tokyo Night by enkia and contributors, MIT,
  packaged as Omarchy's default theme. See
  `packages/capstan-theme-tokyo-night/LICENSE`.
- `atlas-liner`: wallpapers, icons (Modern's CC0 glyphs recoloured), palette and manifest CC0 1.0; Josefin
  Sans (unmodified upstream static TTFs) under the SIL OFL 1.1. See `packages/capstan-theme-atlas-liner/LICENSE`.
- `sage-bureau` and `washi`: wallpapers, badge/seal, splash art, icons (Modern's CC0 glyphs recoloured), palette and
  manifest CC0 1.0; IBM Plex Sans (Sage bureau), Zen Kaku Gothic New and Shippori Mincho (Washi), unmodified upstream
  TTFs, under the SIL OFL 1.1. See `packages/capstan-theme-sage-bureau/LICENSE` and `packages/capstan-theme-washi/LICENSE`.
  Their `splash/` art is the theme's boot splash (see Boot splash).
- Capstan wallpapers, icon sets, and the Capstan palettes
  (midnight-gold): original work, CC0 1.0.
- No theme uses third-party marks: Midnight Gold's five painted wallpapers, its splash art and its icons are
  Capstan's own work, with no maker's logo or wordmark (the typographic wallpaper lockup was retired in 0.8.0).
  The marks that still appear elsewhere in Capstan's artwork are listed in `docs/TRADEMARKS.md`.
- Previews: `python3 themes/generate.py` writes them to `build/theme-previews/`
  (`<id>.png` and `compare.png`).

## Status

`modern` is the default (0.8.0); `tokyo-night` is the base theme every other theme falls back to;
`midnight-gold`, `atlas-liner`, `sage-bureau` and `washi` are optional themes (Atlas liner replaces Retro 82 in 0.8.0). Applying a theme
is a compositor reload: no reboot. The theme's boot splash shows from the next boot.

### Layer order

Layer-shell levels (`hyprctl layers`, or sway's `get_tree`): level 0 background = `wallpaper` (swaybg), level 1
bottom = `capstan-widgets` (3 panels), level 2 top = `capstan-bar` (exclusive zone of 60 design px: 30 logical at
scale 2, 38 at 1.6), level 3 overlay = capstan-osd popups. `wvkbd` (capstan-osk), when shown, maps a 416-panel-px
strip on the overlay layer (208 logical at scale 2, 260 at 1.6), the same level as capstan-osd. swaybg always maps on the background layer, and layer levels order before creation time, so a
`capstan-wallpaper` restart after `capstan-theme set` can never cover the widgets.
