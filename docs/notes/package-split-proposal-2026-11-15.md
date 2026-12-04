# Capstan package architecture

> **Engineering note, kept for history.** Written during development on 15 Nov 2026; paths, package versions and
> "current state" describe the device at that time, before the repository layout in [../ARCHITECTURE.md](../ARCHITECTURE.md).


Proposal for splitting system-wide shell and theme pieces from the music
player and home tiles. Written 15 Nov 2026 (UTC) after a
read-only audit of the running NW-WM1AM2 and the sources on the
development box. Nothing on the device was changed, installed or
restarted, and the UI's source was not edited.

The goal is that system-wide things live in the
right packages, as part of the window-manager/shell or the theme (for
example the settings page and the top status bar), and that apps (the
music player, the home widgets/tiles) stay separate.

Related contracts already in this tree: [SYSTEM.md](../SYSTEM.md),
[INPUT.md](../INPUT.md), [AUDIO.md](../AUDIO.md), [THEMES.md](../THEMES.md).

## 1. Current inventory

On the device, only two Capstan names are pacman packages. Everything
else is either a rootfs overlay under `/usr/local` and `/etc`, or a
user install under `/home/<user>/.local` from the UI's
tarballs (the UI tree, now `ui/`).

### 1.1 Pacman packages

| Package | Version (device) | What it installs | Role |
|---|---|---|---|
| `capstan-mpd` | 0.24.19-2 (15 Nov 2026, 01:00) | `/usr/bin/mpd`, `/etc/mpd.conf`, system and user `mpd.service` / `mpd.socket`, sysusers + tmpfiles. Provides/conflicts/replaces Arch `mpd`. Slim local-library / ALSA-only build. | Music daemon |
| `capstan-wvkbd` | 0.21-1 (15 Nov 2026, 00:14) | `/usr/bin/wvkbd-mobintl`, `/usr/bin/capstan-osk` (show/hide toggle). | On-screen keyboard |

Built from `packages/` and installed by
`capstan-pkgs.sh` in the image. `player-deps` is a stash of upstream
ALARM packages (GTK3, gtk-layer-shell, python-gobject, grim, …), not a
Capstan package.

### 1.2 Overlay / unpackaged system (plumbing maintainers)

These live in the rootfs overlay (since moved into `packages/`) and are installed as loose files, not pacman
packages.

| Binary / unit | Path | Role |
|---|---|---|
| `capstan-sys` | `/usr/bin/capstan-sys`, `capstan-sys.service` (system, enabled) | Battery, charger, backlight, screen timeout, power actions. Socket + `/run/capstan/system.json`. |
| `capstan-input` | `/usr/bin/capstan-input`, `capstan-input.service` (system, enabled), `/etc/capstan/input.conf` | Power key, hold switch, volume keys via `capstan-audio-route`, screen on/off, top/bottom edge gestures (`OpenShade` / `GoHome`). |
| `capstan-audio-route` | `/usr/bin/capstan-audio-route`, `capstan-audio-route.service` (system, enabled) | Jack detection, volume, mute, route. `/run/capstan/audio.json`, `/run/capstan/osd.event`. |
| `capstan-dac-tables` | `/usr/bin/capstan-dac-tables`, `capstan-dac-tables.service` | Load CXD3778GF volume/tone tables. |
| `capstan-splash` | `/usr/bin/capstan-splash`, `capstan-splash.service` + `capstan-splash-timings.service` | Boot splash (initramfs + late milestone). Art also under `/usr/share/capstan/splash/`. |
| `capstan-theme` | `/usr/bin/capstan-theme` | Theme engine CLI (`list` / `current` / `set` / `asset` / `metrics`). |
| `capstan-wallpaper` | `/usr/bin/capstan-wallpaper`, user units `capstan-wallpaper.service` + `.path` + `capstan-wallpaper-wayland.path` + `capstan-wallpaper-refresh.service` | swaybg; follows `~/.config/capstan/theme/background`. |
| `start-hyprland` | `/usr/bin/start-hyprland`, `capstan-hyprland.service` (system, enabled), user unit `capstan-session.target` | Session: Hyprland 0.57.2 Lua as the session user. Packaged as `capstan-session`. |
| `capstan-display` | `/usr/bin/capstan-display`, `capstan-display.service` | Bind ST7703 panel to imx-drm. |
| Other bring-up | `capstan-usb-gadget`, `capstan-growroot`, `capstan-boot-success`, `capstan-bootlog` | USB NCM/ACM, first-boot growroot, A/B success, boot logs. |

Themes, also packaged as `capstan-theme-*`:

- `/usr/share/capstan/themes/midnight-gold` (default; `/usr/share/capstan/themes/DEFAULT` points here)
- `/usr/share/capstan/themes/tokyo-night` (fallback)
- Contract: `/usr/share/capstan/THEMES.md` (copy of [THEMES.md](../THEMES.md))

Active on the device (15 Nov 2026): `midnight-gold`.
`~/.config/capstan/theme/current` →
`~/.local/state/capstan/theme/applied`.

### 1.3 User-installed player / widgets (the UI maintainers)

Not packaged with pacman on the device. Installed under
`/home/<user>/.local` (bins, `python3.14/site-packages`, share files,
user units). The UI tree (now `ui/`) has PKGBUILDs that
exist but have not been `pacman -U`'d). The running copy was
`capstan-player-20261115e`, files dated 15 Nov 2026, 10:28 UTC.

| Process / unit | Entry | What it actually is |
|---|---|---|
| `capstan-player.service` | `~/.local/bin/capstan-player-service` | MPD client, library index, MPRIS (`org.mpris.MediaPlayer2.capstan`) and `org.capstan.Player`. GTK-free. |
| `capstan-widgets.service` | `~/.local/bin/capstan-widgets` | Three home tiles (library stats, now playing, sound). Layer namespace `capstan-widgets`. |
| `capstan-osd.service` | `~/.local/bin/capstan-osd` → `capstan_widgets.chrome` | **System chrome in the widgets package:** status bar, quick-settings shade, button/volume OSD, power menu, lock screen. Owns `org.capstan.Osd`. |
| `capstan-player-ui.service` | `~/.local/bin/capstan-player-ui` → `capstan_ui` | Full-screen player, library, EQ, search. GTK app id / bus `org.capstan.PlayerUI`. Lives in the *widgets* source tree so the player service stays GTK-free. On demand (never enabled). |

User units are started from Hyprland, not enabled at login:

- `~/.config/hypr/hyprland.lua` (plumbing maintainers) imports the compositor
  environment, starts `capstan-wallpaper.service` and the wallpaper
  path units, and `dofile()`s `capstan-player.lua` plus the active
  theme's `hyprland.lua`.
- `~/.config/hypr/capstan-player.lua` (the UI maintainers) on
  `hyprland.start` starts `capstan-player`, `capstan-widgets`, then
  `capstan-osd`.

`capstan-player.service` is `WantedBy=default.target` in its unit file
but is not enabled on the device; Hyprland starts it. `mpd.service`
(user) is pulled in with `Wants=` and is running, with a drop-in
`~/.config/systemd/user/mpd.service.d/am2.conf`.

### 1.4 D-Bus names (session bus, 15 Nov 2026)

| Name | Owner process | Object / interface | Methods / notes |
|---|---|---|---|
| `org.capstan.Osd` | `capstan-osd` (chrome) | `/org/capstan/Osd`, iface `org.capstan.Osd` | `OpenShade`, `CloseShade`, `ShowPowerMenu`, `ShowLock`, `HideLock`, `GoHome`, `IsLocked()`; property `LockActive`. |
| `org.capstan.PlayerUI` | `capstan-player-ui` | `/org/capstan/PlayerUI` | `Hide`. GTK application id `org.capstan.PlayerUI`. |
| `org.mpris.MediaPlayer2.capstan` | `capstan-player-service` | `/org/mpris/MediaPlayer2` | Standard MPRIS plus `org.capstan.Player` (quality, `OpenView`, queue, library, favourites, lyrics, …). |

There is no separate `org.capstan.Player` bus name; that interface
lives on the MPRIS name. There is no settings-app bus name, and no
notification daemon.

### 1.5 Layer-shell namespaces

Lowest to highest, from `capstan_widgets/layers.py` and chrome:

| Namespace | Layer | Process | Exclusive zone |
|---|---|---|---|
| (swaybg, no gtk namespace) | `background` | `capstan-wallpaper` | — |
| `capstan-widgets` | `bottom` | `capstan-widgets` | no |
| `capstan-bar` | `top` | `capstan-osd` | 38 logical px (bar) |
| `capstan-shade` | `overlay` | `capstan-osd` | `-1` (covers the bar at y=0) |
| `capstan-osd` | `overlay` | `capstan-osd` | no (click-through) |
| `capstan-power` | `overlay` | `capstan-osd` | power menu |
| `capstan-lock` | `overlay` | `capstan-osd` | `-1` (full screen, swallows touch) |

The full-screen player is a normal Hyprland window, not a layer
surface. It covers the bar, so it draws its own clock and battery.
The iOS-style home indicator is drawn *inside* player-ui, not by the
shell.

Hyprland `layerrule = noanim` is set for all of the namespaces above
(in player-dev's snippet; the session already disables animations
globally).

### 1.6 Config and theme files

| Path | Purpose |
|---|---|
| `/usr/share/capstan/themes/<id>/` | System themes (overlay). |
| `~/.config/capstan/themes/<id>/` | User theme overlays (none on the device today). |
| `~/.config/capstan/theme/current` | Symlink to the resolved applied theme. |
| `~/.config/capstan/theme/current.name` | Active id (`midnight-gold`). |
| `~/.config/capstan/theme/background` | Wallpaper symlink. |
| `~/.config/capstan/theme/reload` | Stamp; apps reload on change (and SIGUSR1). |
| `~/.config/capstan-player/sound.json` | EQ / remaster / normalizer (app). |
| `~/.config/mpd/mpd.conf` | User MPD (null output; routing is `capstan-audio-route`). |
| `/etc/capstan/input.conf` | Input daemon. |
| `/etc/skel/.config/hypr/hyprland.lua`, `/etc/skel/.config/capstan/theme/` | New-user seed. |
| `capstan_widgets/theme_default/` | Bundled copy of midnight-gold keys inside the widgets package, used as last-resort fallback. |

## 2. Classification of what exists today

| Component | Class | Where it lives today |
|---|---|---|
| Status bar | System shell | `capstan-widgets` (`chrome` / `statusbar`, unit `capstan-osd`) |
| Quick-settings shade | System shell | `capstan-widgets` (`shade.py`) |
| Volume / button OSD | System shell | `capstan-widgets` (`osd.py`) |
| Power menu | System shell | `capstan-widgets` (`capstan-power`) |
| Lock screen | System shell | `capstan-widgets` (`lockscreen.py`) |
| Home indicator | System shell (drawn by an app) | `capstan_ui` (player-ui only) |
| `org.capstan.Osd` (GoHome, IsLocked, OpenShade, …) | System shell API | `capstan-widgets` chrome |
| Notifications | System shell | **Missing** |
| Settings app | Settings | **Missing** (the shade is quick settings only: brightness, power, timeout-related tiles) |
| Type scale / typography | Theme / toolkit | `capstan_widgets.typography`, overridable from theme `[type]` |
| Theme loader (`theme.py`) | Theme / toolkit | `capstan_widgets.theme` (implements THEMES.md) |
| Tokens, palettes, fonts, icons, wallpapers, splash art, sounds | Theme | `/usr/share/capstan/themes/*` + `capstan-theme` |
| `capstan-input`, `capstan-sys`, `capstan-audio-route`, splash, wallpaper | Input / system services | Overlay |
| Hyprland session (`capstan-hyprland`, `start-hyprland`, skel `hyprland.lua`, `capstan-session.target`) | Compositor / session | `capstan-session` |
| On-screen keyboard | Input (separate from the shell) | `capstan-wvkbd` (already its own package); player-ui calls `capstan-osk` |
| Home tiles (library, now playing, sound) | App | `capstan-widgets` |
| Full-screen player, library, EQ, search | App | `capstan_ui` inside `capstan-widgets` |
| Player service, library index, MPRIS | App (backend) | `capstan-player` |
| MPD | App (daemon) | `capstan-mpd` |

## 3. Lessons from comparable systems

These are the patterns the proposed Capstan layout is meant to follow,
not features to copy wholesale. The Walkman has no GPU (llvmpipe), a
slow CPU, and no cellular stack; the lesson is the *package and API
boundary*, not the implementation.

### 3.1 Omarchy (desktop) and Omarchy Mobile

Desktop Omarchy 3 was a constellation of tools (Waybar, Walker, Mako,
SwayOSD, hyprlock, swaybg, polkit-gnome). Omarchy 4 replaced that with
**one long-running shell process** (Quickshell) that owns the bar,
launcher, menus, notifications, OSDs, control panels, lock screen and
polkit agent, with a plugin architecture and an IPC surface. Themes
stay a first-class, switchable tree: system themes under
`/usr/share/omarchy/themes/<name>/`, user overlays under
`~/.config/omarchy/themes/<name>/`, applied atomically under state,
then a `theme-set` hook and retint of running apps. The project builds
two main packages: `omarchy` (binaries, migrations, themes, shell) and
`omarchy-settings` (system defaults, `/etc/skel`, boot/snapshot). User
overrides live in `~/.config`; `/usr/share/omarchy` is not edited in
place. The menu and control panels are part of the shell; they are not
a music-player feature.

Omarchy Mobile is the closest cousin (Arch Linux ARM, Hyprland, the
same theme machinery). The derekross/omamobile tree already splits
pacman packages the way this document proposes: `omamobile-shell` (the
phone profile for Omarchy's shell) is separate from `omamobile-apps`
(Camera, Maps, NFC and other apps desktop Omarchy lacks), and both are
separate from device packages (`omamobile-device-cheetah`, …),
`omamobile-audio`, sensors, modem, and so on. An earlier experimental
tree (Cube-Oakley) uses a touch-oriented Quickshell on Hyprland and a
theme bridge that *reads* Omarchy theme state and delegates `theme set`
to the real `omarchy` command, rather than inventing a second theme
system. A 2026 Omarchy discussion about splitting `shell/Ui` and
`shell/Commons` into a reusable QML module is the same pressure we
have: shared typography and colour must not be owned by one app.

Sources:

- [Omarchy 4.0.0 release notes](https://omarchylinux.org/releases/v4.0.0/)
- [Omarchy theming](https://github.com/basecamp/omarchy/blob/master/docs/theming.md)
- [Omarchy menu](https://github.com/basecamp/omarchy/blob/master/docs/menu.md)
- [Omarchy manual: dotfiles](https://omarchy.org/manual/dotfiles/)
- [Omarchy Mobile (derekross) README / package list](https://github.com/derekross/omarchy-mobile)
- [Omarchy Mobile news](https://omamobile.org/news/)
- [Cube-Oakley/omarchy-mobile](https://github.com/Cube-Oakley/omarchy-mobile)
- [Discussion #11088: reusable shell UI module](https://github.com/omacom/omarchy/discussions/11088)

**Map to Capstan:** one shell package and process for bar, shade, OSD,
lock, power menu and (later) notifications; themes stay a separate
engine plus per-theme packages, already close to Omarchy's layout in
[THEMES.md](../THEMES.md); apps (player, tiles, future apps) are not in
the shell package. Do not go back to one-daemon-per-chrome-piece
(Waybar + SwayOSD + hyprlock). The present `capstan-osd` process is
already the right *shape*; it is in the wrong *package*.

### 3.2 Android: SystemUI, Settings, apps, theming

AOSP describes SystemUI as “everything you see in Android that's not an
app”: a persistent privileged process, *outside* `system_server`, that
owns the status bar, notification shade, quick settings, lock screen
(Keyguard), volume dialog, and the power/global-actions menu. The
Settings app is a different package (`packages/apps/Settings`). Regular
apps do not draw the status bar or the shade; they talk to the system
through public framework APIs (`NotificationManager`,
`StatusBarManager`, `WallpaperManager`, and, for third-party quick
settings, `TileService` with `BIND_QUICK_SETTINGS_TILE`). SystemUI
talks to the platform over privileged APIs (`IStatusBar` / CommandQueue)
that apps never see.

Theming is also a system service, not an app concern. Material You
extracts a source colour from the wallpaper and expands it into a
fixed set of colour attributes; SystemUI's `ThemeOverlayController`
applies fabricated runtime resource overlays (RROs) so SystemUI *and*
apps pick up the same tokens. Apps consume the public colour APIs; they
do not ship the system theme.

Sources:

- [SystemUI README](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/packages/SystemUI/README.md) (“Everything you see in Android that's not an app”)
- [Quick Settings tiles](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/packages/SystemUI/docs/qs-tiles.md) (system tiles vs public `TileService`)
- [Keyguard](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/packages/SystemUI/docs/device-entry/keyguard.md)
- [Material You / dynamic colour](https://source.android.com/docs/core/display/material)
- [Settings app (AOSP internals overview)](https://aospbooks.github.io/aosp-internal-book/50-settings-app/)

**Map to Capstan:** `capstan-shell` is our SystemUI; `capstan-settings`
is our Settings app; `capstan-player` / `capstan-widgets` are regular
apps. `capstan-sys`, `capstan-input` and `capstan-audio-route` are the
privileged backends (closer to `system_server` than to SystemUI): they
must not start drawing UI. Apps call public session D-Bus methods and
read theme tokens; they do not import the shade or the lock screen.
`GoHome` must be a shell operation, not “call the music player's
Hide”. Third-party QS tiles are not needed now, but the shade should
stay extensible the way Android kept a public tile API.

### 3.3 postmarketOS, Phosh, Plasma Mobile

This is the closest *stack*: a Wayland compositor, a separate mobile
shell as a layer-shell client, a separate settings app, a separate
on-screen keyboard, and system daemons on D-Bus.

Phosh is explicit about the split. **phoc** is a minimal compositor
(rendering, input, outputs; wlroots). **phosh** is the graphical
shell: top panel, home/bottom bar, lock screen, overview, quick
settings, status. It is a Wayland client that uses wlr-layer-shell,
wlr-foreign-toplevel-management and wlr-output-management. Keeping the
shell off the compositor means the shell can be restarted without
killing apps. Phosh does *not* implement the OSK; that is
**stevia** (formerly squeekboard), another layer-shell client.
Settings live in GNOME Control Center / GNOME Settings, not in phosh.
Session services (UPower, gnome-settings-daemon, feedbackd) are
separate again. A typical session is `phoc` → `gnome-session` → phosh
+ OSK + GNOME services.

Plasma Mobile is the same idea on KDE: **KWin** is the compositor
(Plasma 6 even moved the task switcher *into* KWin); **plasma-mobile**
is the shell package (panels, containments, quick settings,
look-and-feel); **plasma-settings** is a separate app that loads KCMs;
Clock, Photos, and the rest are ordinary apps. The Folio homescreen
(pages, drawer, widgets) lives in the *shell*, because it is the
launcher, not a single app's UI.

Sources:

- [Phosh overview](https://phosh.mobi/posts/phosh-overview/)
- [Phosh getting started](https://world.pages.gitlab.gnome.org/Phosh/phosh/gettingstarted.html)
- [Phosh repository](https://github.com/PhoshMobi/phosh)
- [Phoc](https://world.pages.gitlab.gnome.org/Phosh/phoc/)
- [Plasma Mobile 6 announcement](https://plasma-mobile.org/2024/03/01/plasma-6/)
- [LWN: Plasma Mobile](https://lwn.net/Articles/986899/)

**Map to Capstan:** Hyprland is phoc/KWin and should stay that way
(input grabs and edge gestures in `capstan-input` are compositor-adjacent,
which is why they already live with plumbing maintainers). `capstan-shell` is
phosh / plasma-mobile. `capstan-settings` is gnome-control-center /
plasma-settings. `capstan-wvkbd` is already stevia/squeekboard — keep
it independent. The three music tiles are *app* UI (they talk to MPD
and `org.capstan.Player`), more like a first-party app than Folio, so
they stay in `capstan-widgets`, not in the shell. A future generic
app-launcher home would be shell; we do not have that yet.

## 4. Proposed package layout

### 4.1 Packages

| Package | Contents | Owner |
|---|---|---|
| `capstan-shell` | Status bar, shade, volume/button OSD, power menu, lock screen, later notifications and a shell-drawn home indicator. Binary `capstan-shell` (symlink `capstan-osd` during migration). User unit `capstan-shell.service` (alias `capstan-osd.service`). Owns `org.capstan.Shell` and keeps `org.capstan.Osd` as a compatible name. Hyprland layerrules for `capstan-bar` / `-shade` / `-osd` / `-power` / `-lock`. | System package. the UI maintainers wrote the current code and can keep landing UI there; plumbing maintainers owns the D-Bus contract, units, and integration with `capstan-input`. |
| `capstan-settings` | Full settings app (display, timeout, default headphone volume, theme picker, date/time, later Wi-Fi). Opened from the shade and from a future icon. Not the shade itself. | System package. Can be designed by the UI maintainers; owned as system by plumbing maintainers once it exists. *Not started until we have more than the shade.* |
| `capstan-ui` (toolkit) | Theme client, typography/type scale, text drawing, colour helpers, display-name trim, edge-band constants. Reads `~/.config/capstan/theme/current` and the reload stamp ([THEMES.md](../THEMES.md)). No GTK windows of its own. | Shared library, plumbing maintainers contract, used by shell and apps. Extracted from `capstan_widgets.theme` / `typography` / `style` / `text`. |
| `capstan-theme` | `capstan-theme` CLI, `capstan-wallpaper`, wallpaper user units, skel seed. No palettes. | plumbing maintainers |
| `capstan-theme-midnight-gold` | Default theme tree (today under `/usr/share/capstan/themes/midnight-gold`). | plumbing maintainers |
| `capstan-theme-tokyo-night` | Fallback / second theme. | plumbing maintainers |
| `capstan-sys` | Today's `capstan-sys` daemon, unit, sudoers, tmpfiles. | plumbing maintainers |
| `capstan-input` | Today's `capstan-input` (binary may keep the `capstan-input` name until a later rename). Edge gestures call the shell D-Bus API only. | plumbing maintainers |
| `capstan-audio` | `capstan-audio-route`, `capstan-dac-tables`, UCM/tables as needed. | plumbing maintainers |
| `capstan-splash` | Boot splash binary, unit, timings helper. Portrait art may be *provided* by the active theme (`[boot] splash` in theme.toml) with a packaged fallback. | plumbing maintainers |
| `capstan-session` | `start-hyprland` (`/usr/bin`), `capstan-hyprland.service`, skel `hyprland.lua`, user unit `capstan-session.target` (`BindsTo=` / `After=graphical-session.target`). The Hyprland hook starts the target. Display/USB/growroot stay overlay (or a later `capstan-device-am2` package). | plumbing maintainers |
| `capstan-wvkbd` | Unchanged. | plumbing maintainers (already packaged) |
| `capstan-mpd` | Unchanged. | plumbing maintainers (already packaged) |
| `capstan-player` | Library index, MPRIS, `org.capstan.Player`, and the full-screen UI (`capstan_ui`, unit `capstan-player-ui`). Depends on `capstan-ui` and `capstan-mpd`. Does not ship bar/shade/lock/theme fallbacks. | the UI maintainers |
| `capstan-widgets` | The three home tiles only. Depends on `capstan-player` (data) and `capstan-ui` (tokens). No `capstan-osd`, no lock, no shade. | the UI maintainers |

Wallpaper can stay a `capstan-theme` user unit (it already is). If the
shell later wants to draw the background itself, that is an internal
move and does not affect apps.

### 4.2 D-Bus interface ownership

**Shell** (`capstan-shell` process), session bus:

- Canonical: `org.capstan.Shell` at `/org/capstan/Shell`.
- Alias (required for one or two releases): keep owning
  `org.capstan.Osd` at `/org/capstan/Osd` with the same methods, so
  `capstan-input` and any existing callers do not change on day one.
- Methods stay: `OpenShade`, `CloseShade`, `ShowPowerMenu`, `ShowLock`,
  `HideLock`, `GoHome`, `IsLocked`; property `LockActive`.
- `GoHome` becomes generic: close the shade, then hide whatever
  full-screen app is on top (via `org.capstan.Shell.App` / a small
  “I am a Capstan app, here is Hide” interface that player-ui
  implements, or via Hyprland moving focus off the top tiled window
  and revealing the widgets layer). It must not hard-code
  `org.capstan.PlayerUI.Hide`. While the lock is active, `GoHome` stays
  a no-op.

**Player** (`capstan-player-service`):

- `org.mpris.MediaPlayer2.capstan` and `org.capstan.Player` (quality,
  `OpenView`, queue, library, …). Unchanged.

**Player UI:**

- `org.capstan.PlayerUI.Hide` remains, but it is an app method the
  shell *may* call as one of several hide targets, not the definition
  of Home.

**Theme:** no bus name. Apps and the shell watch
`~/.config/capstan/theme/reload` (and accept SIGUSR1), and read tokens
from `current/` through `capstan-ui`. That is already the THEMES.md
contract.

**Settings:** a future `org.capstan.Settings` (or a desktop file plus
`OpenView`-style method) to open a page from the shade. Not required
for the first split.

### 4.3 How apps get theme tokens

1. `capstan-theme set <id>` stages the theme under
   `~/.local/state/capstan/theme/applied`, flips
   `~/.config/capstan/theme/current`, writes `current.name` and the
   reload stamp, updates the wallpaper symlink, and runs `theme-set`
   hooks (already implemented).
2. Every UI process (shell, widgets, player-ui, settings) links
   `capstan-ui`, calls `load_theme()` / `Theme.current()`, and
   registers `on_change`.
3. Colours, `[layout]` lengths (dp → px via `metrics.json`), `[fonts]`,
   `[type]` (caption 16 / body 20 / title 24 / display 64 dp), and
   icon/asset lookups all come from the applied theme. Apps must not
   keep a private copy of midnight-gold except as a last-resort fallback
   inside `capstan-ui` itself.
4. Hyprland colours still come from `current/hyprland.lua` (dofile in
   the session config). Foot uses `~/.config/foot/theme.ini`.

### 4.4 Which unit starts what

**System (enabled, boot):** `capstan-display`, `capstan-hyprland`, `capstan-input`,
`capstan-sys`, `capstan-audio-route`, `capstan-dac-tables`,
`capstan-splash`, `capstan-splash-timings`, plus bring-up units.
None of these start GTK UI.

**User, from the Hyprland start hook** (after
`systemctl --user import-environment WAYLAND_DISPLAY …`):

1. `capstan-wallpaper.service` (already started from `hyprland.lua`).
2. `capstan-shell.service` (bar / shade / OSD / lock). This is the
   first chrome on screen; it must not depend on the player.
3. `capstan-player.service` (Wants `mpd.service`).
4. `capstan-widgets.service` (the home tiles; After/Wants the player).

`capstan-player-ui.service` stays on-demand (`OpenView` / tile tap),
never enabled. `capstan-settings` would be the same.

Do not `enable` shell or widgets on `default.target`: they need
`WAYLAND_DISPLAY`. The units stay `PartOf=graphical-session.target` so
a session teardown stops them.

The start hook should move from `capstan-player.lua` into the session
`hyprland.lua` (or a `capstan-shell` snippet the session sources), so
a player-only install cannot be what starts the system chrome.

## 5. Component map

| Component | Current package / place | Proposed package | Owner |
|---|---|---|---|
| Status bar | capstan-widgets (`capstan-osd`) | capstan-shell | Shell UI: the UI maintainers → Hacker contract |
| Quick-settings shade | capstan-widgets | capstan-shell | same |
| Volume / button OSD | capstan-widgets | capstan-shell | same |
| Power menu | capstan-widgets | capstan-shell | same |
| Lock screen | capstan-widgets | capstan-shell | same |
| `org.capstan.Osd` / GoHome / IsLocked | capstan-widgets | capstan-shell (`org.capstan.Shell` + Osd alias) | plumbing maintainers (contract), the UI maintainers (implementation) |
| Home indicator | capstan-player-ui (drawn in-app) | capstan-shell overlay, or a `capstan-ui` helper used by apps | Shell / toolkit |
| Notifications | — | capstan-shell (when needed) | plumbing maintainers + shell UI |
| Settings page / app | — (shade only) | capstan-settings | System; design may start with the UI maintainers |
| Type scale, theme client, text, trim | capstan-widgets (`theme.py`, `typography.py`, …) | capstan-ui | plumbing maintainers contract |
| Palettes, icons, wallpapers, splash art, sounds | overlay `/usr/share/capstan/themes/*` | capstan-theme-midnight-gold, capstan-theme-tokyo-night | plumbing maintainers |
| `capstan-theme` CLI + wallpaper | overlay `/usr/local/bin` | capstan-theme | plumbing maintainers |
| `capstan-sys` | overlay | capstan-sys | plumbing maintainers |
| `capstan-input` + edge gestures | overlay | capstan-input | plumbing maintainers |
| `capstan-audio-route` + tables | overlay | capstan-audio | plumbing maintainers |
| Boot splash | overlay + initramfs | capstan-splash | plumbing maintainers |
| Hyprland session | overlay | capstan-session (later) | plumbing maintainers |
| On-screen keyboard | capstan-wvkbd | capstan-wvkbd (unchanged) | plumbing maintainers |
| MPD | capstan-mpd | capstan-mpd (unchanged) | plumbing maintainers |
| Player service, library, MPRIS, `org.capstan.Player` | capstan-player (user install) | capstan-player | the UI maintainers |
| Full-screen player / library / EQ / search | capstan-widgets (`capstan_ui`) | capstan-player | the UI maintainers |
| Home tiles | capstan-widgets | capstan-widgets (tiles only) | the UI maintainers |
| Display, USB gadget, growroot, boot-success | overlay `am2-*` | overlay or capstan-device-am2 | plumbing maintainers |

## 6. Diagram

```mermaid
flowchart TB
  subgraph session ["Session (system)"]
    HL[Hyprland / start-hyprland]
    IN[capstan-input / capstan-input]
    SYS[capstan-sys]
    AUD[capstan-audio]
    WP[capstan-wallpaper]
    TH[capstan-theme engine]
  end

  subgraph shellpkg ["capstan-shell  (SystemUI / phosh)"]
    BAR[Status bar]
    SHADE[Quick settings shade]
    OSD[Volume and button OSD]
    LOCK[Lock screen]
    BUS["org.capstan.Shell\n(alias org.capstan.Osd)"]
  end

  subgraph theme ["Theme packages"]
    T1[capstan-theme-midnight-gold]
    T2[capstan-theme-tokyo-night]
  end

  subgraph toolkit ["capstan-ui toolkit"]
    TOK[Tokens, type scale, trim]
  end

  subgraph settingspkg ["capstan-settings"]
    SET[Settings app]
  end

  subgraph apps ["Apps (the UI maintainers)"]
    WID[capstan-widgets tiles]
    PUI[capstan-player-ui]
    PSVC[capstan-player service]
    MPD[capstan-mpd]
  end

  OSK[capstan-wvkbd]

  HL --> WP
  HL --> shellpkg
  HL --> WID
  HL --> PSVC
  IN -->|OpenShade / GoHome / lock| BUS
  SYS -->|system.json / brightness| BAR
  SYS --> SHADE
  AUD -->|audio.json / osd.event| OSD
  AUD --> BAR
  TH --> WP
  T1 --> TH
  T2 --> TH
  TH -->|current/ + reload stamp| TOK
  TOK --> shellpkg
  TOK --> SET
  TOK --> WID
  TOK --> PUI
  SHADE -->|open page| SET
  BUS -->|generic GoHome| PUI
  WID -->|OpenView| PSVC
  PUI -->|org.capstan.Player / MPRIS| PSVC
  PSVC --> MPD
  PUI -->|capstan-osk| OSK
  SET -->|capstan-osk| OSK
```

## 7. Coupling problems to unwind

These are the reasons the split is not just a rename.

1. **The system chrome lives inside `capstan-widgets`.** `capstan-osd`
   is a widgets binary; its unit description already says “status bar,
   quick settings, and on-screen display”. Installing or rolling back
   the player tarball restarts the bar, shade, lock and OSD. That is
   the same mistake as shipping SystemUI inside a music app.

2. **`org.capstan.Osd.GoHome` hard-codes the music player.** It closes
   the shade and calls `org.capstan.PlayerUI.Hide`. A second full-screen
   app (settings, later anything else) would be invisible to Home and
   to the bottom-edge gesture. Home has to be a shell operation.

3. **`capstan-input` already depends on a player-dev bus name** for
   system gestures (`OpenShade`, `GoHome`, and skip-while-locked via
   `IsLocked` / `LockActive`). The contract is right; the owner of the
   name is wrong. Keep the name as an alias when the shell package
   takes it.

4. **Theme and type scale are imported from `capstan_widgets`.**
   Player-ui, the tiles, the bar, the shade and the lock all use
   `capstan_widgets.theme` / `typography` / `style`. The widgets
   package also ships `theme_default/` (a copy of midnight-gold). A theme
   change or a typography fix should not require a widgets release,
   and the player should not be the source of system tokens.

5. **The full-screen player lives in the widgets tree** (`capstan_ui`)
   so the player *service* can stay GTK-free. That was a reasonable
   shortcut; after the split it belongs in `capstan-player` (or a
   `capstan-player-ui` subpackage that depends on `capstan-ui`, not on
   the tiles).

6. **Fullscreen windows cover the bar**, so player-ui redraws the
   clock and battery in its own chrome. That duplicates shell status
   and will drift. Mid-term options: a reserved exclusive zone the
   player respects, or a thin shell status overlay on the overlay
   layer. Do not have every app invent a status row.

7. **The home indicator is drawn by the app**, not by the shell. Edge
   *gestures* are correctly in `capstan-input`. The indicator should be a
   shell surface or a toolkit helper so settings and future apps get
   the same bar without copying Cairo code.

8. **The Hyprland start hook for the shell sits in
   `capstan-player.lua`.** The session config should start the shell
   even if the player package is absent. Wallpaper is already started
   from `hyprland.lua`; chrome should follow that pattern.

9. **System services themselves are unpackaged overlays.** That is
   fine during bring-up, but `capstan-sys`, `capstan-input`, audio, theme
   and splash should become real packages so they version, conflict
   and install like `capstan-mpd` / `capstan-wvkbd` already do.

10. **No settings app, no notification daemon.** The shade has started
    to accumulate what belongs in Settings (brightness, timeout,
    later default headphone volume). Keep the shade as quick toggles;
    put pages in `capstan-settings` when that work starts.

## 8. Migration plan (small, reversible steps)

Each step should be shippable on its own, with a tarball or package
rollback to the previous step. Prefer user-level installs first (the
path used today), then pacman packages.

1. **Agree this document.** Freeze the D-Bus names and layer
   namespaces. No behaviour change.

2. **Extract `capstan-ui`.** Move `theme.py`, `typography.py`, `style`,
   `text`, display-name trim and edge-band constants into a shared
   package. Leave `from capstan_widgets.theme import …` shims so
   current player and widgets tarballs keep working. Last-resort
   midnight-gold fallback moves with the toolkit, not with the tiles.
   Owner: plumbing maintainers contract, with the UI maintainers updating imports.

3. **Move chrome to `capstan-shell` in-tree**, still started as
   `capstan-osd`. Same process, same bus name, new package/module
   path. `capstan-osd.service` gains an `Alias=capstan-shell.service`
   (or the new unit aliases the old name). Widgets PKGBUILD stops
   installing the OSD binary and unit. Rollback: reinstall the
   previous widgets tarball.

   the UI maintainers moves the files (`chrome`, `osd`, `statusbar`,
   `shade`, `lockscreen`, `sysctl` as used by the shade). plumbing maintainers
   takes the unit, the Hyprland snippet, and the `capstan-input` docs
   update (still calling `org.capstan.Osd` at this step).

4. **Start the shell from the session hook**, not from
   `capstan-player.lua`. Player-dev's Lua starts only player +
   widgets. Confirm a widgets-only rollback still leaves the bar up
   once the shell tarball is installed independently.

5. **Generic `GoHome`.** Player-ui keeps `Hide`; the shell asks any
   registered full-screen app to hide, or uses Hyprland, and no longer
   special-cases the player. Bottom-edge swipe and the gold W both go
   through that path. Add a one-line test that Home works with the
   player *not* running.

6. **Move `capstan_ui` into `capstan-player`.** Widgets become tiles
   only. Player-ui depends on `capstan-ui` + `capstan-player`, not on
   the tiles package.

7. **Package the overlay tools** as `capstan-sys`, `capstan-input`,
   `capstan-audio`, `capstan-theme`, `capstan-splash`, then
   `capstan-theme-midnight-gold`, `capstan-theme-tokyo-night`, and the optional Walkman gold palettes. Files stay
   at the same paths (`/usr/local` can become `/usr` when packaged).
   Owner: plumbing maintainers.

8. **Add `org.capstan.Shell` as the canonical name**, keep
   `org.capstan.Osd` as an alias until `capstan-input` and any external
   callers have switched (a single `capstan-input` release).

9. **`capstan-settings` when there is a real page** (theme picker,
   default headphone volume after boot / on plug, timeout, later
   network). The shade grows a “Settings” affordance and otherwise
   stays quick toggles.

10. **Optional follow-ups:** shell-drawn status and home indicator so
    fullscreen apps can stop duplicating them; notifications in the
    shell; `capstan-session` / `capstan-device-am2` for the remaining
    overlay.

Out of scope for the split itself: audio routing, MPD config, the
music library, volume defaults (those stay on the to-do list and land
in `capstan-audio` / `capstan-settings` later), and any flash or
restart of the device.

## 9. What each owner does next

**the UI maintainers**

- Stop adding system chrome to `capstan-widgets` / `capstan-player`.
- In the next packages after this agreement: help extract `capstan-ui`
  shims, then move `chrome` / shade / bar / OSD / lock into
  `capstan-shell`, and move `capstan_ui` into `capstan-player`.
- Implement generic Hide for player-ui and drop the assumption that
  Home equals “close the player”.
- Keep owning tiles, player service, library, EQ, search.

**plumbing maintainers**

- Own this document, the shell D-Bus contract, session start hooks,
  and `capstan-input` integration.
- Package the overlay tools and the theme engine / theme packages.
- Take `capstan-shell` as a system package once the code has moved,
  still accepting UI changes from the UI maintainers.
- Do not flash, restart, or install anything for this split until
  the owner approves a specific step.
