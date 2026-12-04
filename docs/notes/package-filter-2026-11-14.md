> **Historical note (14 Nov 2026).** How the image's package lists were chosen from Omarchy's defaults. Names such as
> `am2-device` and `am2-base.packages` were later replaced by the capstan-* packages and `image/base.packages`;
> see [../PACKAGES.md](../PACKAGES.md) for the current state.

# AM2 package filter (Omarchy defaults → lean Walkman image)

Curated on 14 Nov 2026 (UTC) as a filter over official Omarchy's generic aarch64 default set. The image on the card is still official Arch Linux ARM plus our own packages, not an Omarchy install. This list is the target default set: only the minimum apps needed for a lean, fast, bit-perfect music player.

Nothing in this document has been installed, removed or flashed. It is a review list.

## Sources

Official Omarchy lists from [`omacom/omarchy`](https://github.com/omacom/omarchy), default branch `quattro`, commit [`d81c2e28b84b70175155bddbd742bd2a21bcb999`](https://github.com/omacom/omarchy/commit/d81c2e28b84b70175155bddbd742bd2a21bcb999) (14 Nov 2026, 16:45 UTC, "Update translations (#18919)").

The generic aarch64 default set is what `bin/omarchy-pkg-defaults aarch64` prints: `install/omarchy-base.packages` plus `install/omarchy-aarch64.packages`, minus `install/omarchy-x86_64-only.packages`.

| File | URL | Role |
|---|---|---|
| `omarchy-base.packages` | https://github.com/omacom/omarchy/blob/d81c2e28b84b70175155bddbd742bd2a21bcb999/install/omarchy-base.packages | Core defaults (168 names) |
| `omarchy-aarch64.packages` | https://github.com/omacom/omarchy/blob/d81c2e28b84b70175155bddbd742bd2a21bcb999/install/omarchy-aarch64.packages | Additions for every aarch64 platform: `zram-generator`, `pipewire-jack`, `gst-plugin-pipewire` |
| `omarchy-x86_64-only.packages` | https://github.com/omacom/omarchy/blob/d81c2e28b84b70175155bddbd742bd2a21bcb999/install/omarchy-x86_64-only.packages | Empty at this commit (comment only), so nothing was subtracted |
| `omarchy-pkg-defaults` | https://github.com/omacom/omarchy/blob/d81c2e28b84b70175155bddbd742bd2a21bcb999/bin/omarchy-pkg-defaults | Composition rules |

Not used as AM2 defaults (wrong hardware or ISO/optional only):

- `install/omarchy-other.packages` — ISO/hardware extras (NVIDIA, Surface, T2, PipeWire on the x86 ISO, etc.)
- `install/omarchy-aarch64-apple.packages`, `omarchy-aarch64-qualcomm.packages`, `omarchy-aarch64-n1x.packages`, `omarchy-aarch64-gb10.packages`

Package availability was checked against:

- Arch Linux ARM `core` / `extra` / `alarm` databases from `https://fl.us.mirror.archlinuxarm.org/aarch64/` on 14 Nov 2026
- Omarchy `https://pkgs.omarchy.org/stable/aarch64/omarchy.db` (221 packages) and `https://pkgs.omarchy.org/edge/aarch64/omarchy.db` (310 packages), same day

`omarchy-x86_64-only.packages` being empty does **not** mean every base name has an aarch64 build. A few do not; they are flagged below.

## Live player (read-only, 14 Nov 2026, UTC)

Inventory taken over SSH from the Mac with `pacman -Qqe` / `pacman -Qq` / `pacman -Qi` / `df -h`. No changes were made. Sync databases are not on the card (`pacman -Sy` was not run).

| Item | Value |
|---|---|
| Explicit packages (`pacman -Qqe`) | 17 |
| Total packages (`pacman -Qq`) | 281 |
| Installed size (`pacman -Qi`) | 1286.1 MiB |
| Disk | root `/dev/mmcblk1p2` 470G, 1.5G used, 469G free; AM2FAT 253M, 692K used; `/tmp` tmpfs 256M |
| Memory | 3597164 kB (~3.5 GiB) total, ~3.0 GiB available, no swap |
| Kernel | `5.4.233-g7b0072644ca0-ab68` |
| Networking | `systemd-networkd` and `systemd-resolved` enabled; `dhcpcd` disabled and inactive |
| `seatd` | 0.9.3-1, installed as a dependency of `aquamarine` (not explicit) |

Current explicit package list:

```
alsa-ucm-conf
alsa-utils
archlinuxarm-keyring
base
cloud-guest-utils
dhcpcd
dosfstools
ex-vi-compat
foot
hyprland
nano
net-tools
openssh
polkit
sudo
ttf-dejavu
which
```

## Counts

Of the **171** official Omarchy generic aarch64 defaults:

| Class | Count | Meaning |
|---|---|---|
| Keep | 16 | Install by default on the AM2 |
| Optional | 76 | Do not install by default; fine to add later if needed |
| Drop | 79 | Do not ship; wrong hardware, too heavy, or fights the audio/kernel limits |

AM2-only additions (not in the Omarchy default set) are listed after the three tables.

## Policy used

- Lean, fast, bit-perfect: music goes to raw ALSA `walkman_hires` (`hw:`), hardware `master volume` only. PipeWire, PulseAudio and `pamixer` stay off the music path. Desktop/notification sound, if any, already has a separate dmix on DAC input 1.
- No usable GPU: Hyprland already runs on llvmpipe. No animation-heavy shells (Quickshell), no video wallpapers, no GPU screen capture, no Qt Quick app suite as defaults.
- Kernel is Sony 5.4, systemd is pinned at 259.5. No USER_NS / Landlock (Chromium sandbox and most containers will not work). No pacman kernel package (`linux-aarch64` is in `IgnorePkg`).
- No microphone use, no camera, no cellular, no printer.
- The device package, the music player and the sound-effects library stay separate, as agreed.
- Type as little as possible on the panel, but keep an on-screen keyboard. A companion app on a Linux laptop will handle the awkward jobs later.
- Do not invent installable package names. Planned packages are commented, not listed as if `pacman` could install them.

## Keep (from Omarchy defaults)

| Package | Reason | Availability | Flags |
|---|---|---|---|
| `alsa-utils` | Bit-perfect ALSA tools and hardware volume (amixer) for the CXD3778 path. | ALARM extra 1.2.16-1 | — |
| `bash-completion` | Small, helps a lot when working over SSH. | ALARM extra 2.18.0-1 | — |
| `brightnessctl` | Tiny backlight helper if the panel exposes a sysfs backlight. | ALARM extra 0.5.1-3 | — |
| `dosfstools` | Needed for the AM2FAT log partition. | ALARM core 4.2-5 | — |
| `fontconfig` | Font stack; already pulled in, kept explicit. | ALARM extra 2:2.18.3-2 | — |
| `foot` | The lightweight terminal already on the image. | ALARM extra 1.28.0-2 | — |
| `hyprland` | The compositor already running (llvmpipe, no animations). | ALARM extra 0.57.2-1; omarchy-stable aarch64 0.56.2-7 | — |
| `hyprland-guiutils` | Required by the Hyprland 0.57 already on the player. | ALARM extra 0.2.2-6 | — |
| `jq` | Small JSON tool for scripts and logs. | ALARM extra 1.8.2-1 | — |
| `less` | Pager; not currently installed, and useful over SSH. | ALARM core 1:710-1 | — |
| `man-db` | Manual pages. | ALARM core 2.13.1-2 | — |
| `socat` | Small, useful for gadget and debug plumbing. | ALARM extra 1.8.1.3-2 | — |
| `unzip` | Archives. | ALARM extra 6.0-23 | — |
| `wireless-regdb` | Regulatory database needed when Wi-Fi is later enabled. | ALARM core 2026.09.03-1 | — |
| `wl-clipboard` | Wayland clipboard, light and useful. | ALARM extra 1:2.3.0-1 | — |
| `xdg-user-dirs` | Standard XDG paths (Music, etc.) for the player and companion app. | ALARM extra 0.20-1 | — |

## Optional (from Omarchy defaults)

Not installed by default.

| Package | Reason | Availability | Flags |
|---|---|---|---|
| `avahi` | mDNS helper; systemd-resolved already serves wm1am2.local. | ALARM extra 1:0.9rc5-2 | — |
| `base-devel` | Only if we build packages on the player; packages are normally cross-built in an aarch64 chroot. | ALARM core 1-2 | — |
| `bat` | Nicety for SSH; not needed at boot. | ALARM extra 0.26.1-3 | — |
| `bluez` | Bluetooth stack for later; firmware is present but untested, and not default. | ALARM extra 5.88-1 | — |
| `bluez-tools` | Bluetooth helpers, with bluez. | ALARM extra 0.2.0-6 | — |
| `bluez-utils` | Bluetooth utilities, with bluez. | ALARM extra 5.88-1 | — |
| `btop` | System monitor for SSH sessions. | ALARM extra 1.4.7-1 | — |
| `exfatprogs` | exFAT when USB storage is needed later. | ALARM extra 1.4.4-1 | — |
| `expac` | pacman query helper. | ALARM extra 10-13 | — |
| `eza` | ls nicety. | ALARM extra 0.23.5-2 | — |
| `fakeroot` | With base-devel, if we build on the player. | ALARM core 2:1.37.2-1 | — |
| `fastfetch` | System info nicety. | ALARM extra 2.71.0-1 | — |
| `fcitx5` | Input method framework; Portuguese does not need it day to day. | ALARM extra 5.1.23-1 | — |
| `fcitx5-chewing` | Chinese IME, only if needed. | ALARM extra 5.1.13-1 | — |
| `fcitx5-chinese-addons` | Chinese IME add-ons, only if needed. | ALARM extra 5.1.15-2 | — |
| `fcitx5-gtk` | fcitx5 GTK integration. | ALARM extra 5.1.7-1 | — |
| `fcitx5-hangul` | Korean IME, only if needed. | ALARM extra 5.1.11-1 | — |
| `fcitx5-mozc` | Japanese IME, only if needed. | ALARM extra 3.35.6354.2-1 | — |
| `fcitx5-qt` | fcitx5 Qt integration. | ALARM extra 5.1.16-2 | — |
| `fcitx5-table-extra` | Extra IME tables, only if needed. | ALARM extra 5.1.13-1 | — |
| `fd` | Find nicety. | ALARM extra 10.5.0-3 | — |
| `ffmpeg` | 43 MiB; likely a later player dependency, not a default app. | ALARM extra 2:9.0.2-3; omarchy-edge aarch64 only 2:9.0.2-2.1 | — |
| `ffmpegthumbnailer` | Thumbnails for a file manager we are not shipping by default. | ALARM extra 2.3.1-1 | — |
| `folio` | Omarchy file manager; only in omarchy-edge, not stable; keyboard-first. | omarchy-edge aarch64 only 0.4.0-3 | only in omarchy-edge, not stable |
| `fzf` | Fuzzy finder nicety. | ALARM extra 0.75.0-1 | — |
| `git` | Useful over SSH, but 49 MiB, so not default. | ALARM extra 2.56.1-1 | — |
| `gnome-keyring` | Secret store; maybe later for Wi-Fi passwords. | ALARM extra 1:51.1-1 | — |
| `grim` | Screenshots. | ALARM extra 1.5.0-2 | — |
| `gum` | TUI helper. | ALARM extra 2.0.2-1 | — |
| `gvfs-mtp` | MTP mounts, later if needed. | ALARM extra 1.62.0-3 | — |
| `gvfs-nfs` | NFS mounts, later if needed. | ALARM extra 1.62.0-3 | — |
| `gvfs-smb` | SMB mounts, later if needed. | ALARM extra 1.62.0-3 | — |
| `hyprpicker` | Colour picker; occasional use only. | ALARM extra 0.4.8-1 | — |
| `hyprsunset` | Night light; may be useful on the panel. | ALARM extra 0.4.0-3 | — |
| `imagemagick` | Image tools; the player will handle cover art itself. | ALARM extra 7.1.2.35-1 | — |
| `imv` | Light image viewer, if we want one besides the player. | ALARM extra 5.0.1-2 | — |
| `inetutils` | ftp/telnet/hostname extras; iputils already covers ping. | ALARM core 2.8-1 | — |
| `inotify-tools` | Directory watching; likely a later player dependency. | ALARM extra 4.26.275-1 | — |
| `inxi` | Hardware report helper. | ALARM extra 3.3.41.1-2 | — |
| `lazygit` | git TUI. | ALARM extra 0.66.3-1 | — |
| `libsecret` | Secret storage library, with gnome-keyring. | ALARM core 0.21.8.2-1 | — |
| `localsend` | LAN send; a companion app should replace this later. | omarchy-stable aarch64 1.18.2-1 | — |
| `mpv` | General video/audio player; slow on llvmpipe and must not be the music path. | ALARM extra 1:0.41.0-7 | — |
| `mpv-mpris` | MPRIS for mpv, only if mpv is installed. | ALARM extra 1.3-1 | — |
| `noto-fonts` | 107 MiB; ttf-dejavu already covers Latin. Add if coverage is lacking. | ALARM extra 1:2026.11.01-1 | heavy |
| `noto-fonts-cjk` | 299 MiB CJK fonts; only if needed. | ALARM extra 20240730-1 | heavy |
| `noto-fonts-emoji` | Emoji fonts, if the UI needs them. | ALARM extra 1:20260924-1 | — |
| `nss-mdns` | nss mDNS; systemd-resolved already provides it. | ALARM extra 0.15.1-3 | — |
| `nvim` | Editor nicety. Package name in Arch Linux ARM is neovim, not nvim. | no package named nvim; ALARM has neovim | package name does not match Arch Linux ARM |
| `omasnap` | Screenshot and annotation overlay. | omarchy-stable aarch64 1.25.0-1 | — |
| `pacman-contrib` | pacman extras (paccache, checkupdates). | ALARM extra 1.13.1-1 | — |
| `plocate` | File locate index; cost vs benefit on a 470 GB card is unclear. | ALARM extra 1.1.25-1 | — |
| `plymouth` | Graphical splash; our boot path is a custom boot.img, splash is a later design. | ALARM extra 26.134.222-3 | — |
| `python-gobject` | Python bindings; install as a dependency when something needs it. | ALARM extra 3.58.1-1 | — |
| `qrencode` | QR codes; maybe later for companion pairing. | ALARM extra 4.1.1-4 | — |
| `ripgrep` | Search nicety. | ALARM extra 15.2.0-1 | — |
| `slurp` | Region select, with grim. | ALARM extra 1.5.0-2 | — |
| `starship` | Prompt nicety. | ALARM extra 1.27.0-1 | — |
| `terminus-font` | Extra console font. | ALARM extra 4.49.1-8 | — |
| `tldr` | Short command help. | ALARM extra 3.4.4-1 | — |
| `tmux` | Useful over SSH, not needed on the panel. | ALARM extra 3.8-1 | — |
| `ttf-ia-writer` | Extra UI font. | omarchy-stable aarch64 20261002.r63-3 | — |
| `ttf-jetbrains-mono-nerd-basic` | Nerd font; only if a terminal theme needs it. | omarchy-stable aarch64 3.5.1-2 | — |
| `udiskie` | Automount USB storage later. | ALARM extra 2.7.0-2 | — |
| `ufw` | Firewall, worth it once Wi-Fi is on; not needed on USB-only NCM. | ALARM extra 0.36.2-7 | — |
| `uwsm` | Wayland session manager; we already have start-hyprland / capstan-hyprland.service. | ALARM extra 0.27.2-1 | — |
| `whois` | Tiny, rarely needed on the player. | ALARM extra 5.6.6-1 | — |
| `wtype` | Synthetic keypresses; the on-screen keyboard is the typing path. | ALARM extra 0.4-2 | — |
| `woff2-font-awesome` | Icon font, if a future UI needs it. | ALARM extra 7.3.1-1 | — |
| `xdg-desktop-portal-gtk` | Desktop portals, if a later app needs them. | ALARM extra 1.15.3-2 | — |
| `xdg-desktop-portal-hyprland` | Hyprland portal backend, with the gtk one. | ALARM extra 1.5.0-1 | — |
| `xdg-terminal-exec` | Terminal launcher helper. | ALARM extra 0.14.4-1 | — |
| `yay` | AUR helper; needed if we build wvkbd on the player, otherwise build it in the chroot. | omarchy-stable aarch64 13.0.1-1 | — |
| `yt-dlp` | Downloader; not a DAP default. | ALARM extra 2025.12.08-2; omarchy-stable aarch64 2026.10.26-1 | — |
| `zoxide` | cd nicety. | ALARM extra 0.10.0-1 | — |
| `zram-generator` | zram swap. The player has 3.5 GiB RAM and no swap today; optional, not urgent. | ALARM extra 1.2.1-1 | — |

## Drop (from Omarchy defaults)

| Package | Reason | Availability | Flags |
|---|---|---|---|
| `aether` | Theming app; we are keeping the UI plain and animation-free. | omarchy-stable aarch64 4.32.0-2 | GPU / llvmpipe-hostile |
| `asdcontrol` | Apple Studio / Pro Display brightness, wrong hardware. | omarchy-stable aarch64 1:0.6.0-2 | — |
| `bolt` | Thunderbolt 3 manager, wrong hardware. | ALARM extra 0.9.11-3 | — |
| `cliamp` | 71 MiB third-party music player; we are shipping our own, bit-perfect one. | omarchy-stable aarch64 2.4.1-1 | heavy |
| `cmake` | 117 MiB build tool; build it in the chroot, or use base-devel only when needed. | ALARM extra 4.5.0-1 | heavy |
| `crun` | Container runtime; no containers on the player, and USER_NS is missing. | ALARM extra 1.31-1 | needs kernel features this 5.4 tree lacks (e.g. USER_NS) |
| `cups` | Printing stack, no printer. | ALARM extra 2:2.4.20-1 | — |
| `cups-filters` | Printing filters, no printer. | ALARM extra 2.0.1-3 | — |
| `cups-pk-helper` | Printing PolicyKit helper, no printer. | ALARM extra 0.2.7-2 | — |
| `ddcutil` | External-monitor DDC, the panel is fixed 720x1280. | ALARM extra 3.0.2-1 | — |
| `disktree-bin` | 24 MiB disk-usage GUI, not needed on a music player. | omarchy-stable aarch64 0.11.0-3 | heavy |
| `docker` | Heavy, and the 5.4 kernel has no USER_NS, so containers are a poor fit. | ALARM extra 1:29.9.3-1 | heavy, needs kernel features this 5.4 tree lacks (e.g. USER_NS) |
| `docker-buildx` | Docker extra, same reason. | ALARM extra 0.39.0-1 | heavy, needs kernel features this 5.4 tree lacks (e.g. USER_NS) |
| `docker-compose` | Docker extra, same reason. | ALARM extra 5.7.1-1 | heavy, needs kernel features this 5.4 tree lacks (e.g. USER_NS) |
| `dotnet-runtime` | No aarch64 package found in Arch Linux ARM or Omarchy stable/edge; not needed. | not found in ALARM or Omarchy stable/edge | no aarch64 build found |
| `gliff` | Remote Hyprland desktop over SSH using GPU H.264; no usable GPU. | omarchy-stable aarch64 0.4.3-1 | GPU / llvmpipe-hostile |
| `gnome-themes-extra` | Desktop theming we are not using. | ALARM extra 1:3.28-1 | — |
| `google-chrome` | 443 MiB browser; the 5.4 kernel has no USER_NS, so the Chromium sandbox will not work. | omarchy-stable aarch64 157.0.8103.78-1 | heavy, needs kernel features this 5.4 tree lacks (e.g. USER_NS) |
| `gpu-screen-recorder` | Needs a GPU. | ALARM extra 6.1.7-1 | GPU / llvmpipe-hostile |
| `herdr` | 21 MiB AI-coding terminal workspace, not a DAP app. | omarchy-stable aarch64 0.9.5-1 | heavy |
| `hype` | Markdown slide editor (Qt Quick), sluggish on llvmpipe and unused here. | omarchy-stable aarch64 0.6.0-1 | GPU / llvmpipe-hostile |
| `hyprland-preview-share-picker` | Screen-share picker with previews; no use on a music player. | omarchy-stable aarch64 0.2.1-3 | GPU / llvmpipe-hostile |
| `networkmanager` | Heavier than our existing systemd-networkd setup; Wi-Fi later can use iwd with networkd. | ALARM extra 1.58.1-3 | — |
| `kernel-modules-hook` | Hooks for pacman kernel packages; this image does not ship linux-aarch64. | ALARM extra 0.1.7-3 | — |
| `libvips` | Image library for desktop apps we are not shipping. | ALARM extra 8.18.7-1 | — |
| `libyaml` | Dev library, not a default app. | ALARM extra 0.2.5-3 | — |
| `libreoffice-fresh` | 467 MiB office suite. | ALARM extra 26.8.2-2 | heavy |
| `lua51` | Neovim/dev dependency, not a default app. | ALARM extra 5.1.5-13 | — |
| `luarocks` | Lua package manager, not needed. | ALARM extra 3.13.0-5 | — |
| `mariadb-libs` | Database client libs, not needed. | ALARM extra 13.0.2-3 | — |
| `mise-bin` | 132 MiB dev-tools manager, not a DAP default. | omarchy-stable aarch64 2026.11.8-1 | heavy |
| `monologue` | Webcam recorder; this device has no camera. | omarchy-stable aarch64 0.3.1-1 | — |
| `gnome-disk-utility` | GNOME disk utility, not needed. | ALARM extra 46.1-3 | — |
| `obsidian` | 363 MiB Electron notes app. | omarchy-stable aarch64 1.15.1-1 | heavy |
| `omacalc` | Qt Quick calculator; sluggish on llvmpipe, type on the laptop instead. | omarchy-stable aarch64 0.3.1-1 | GPU / llvmpipe-hostile |
| `omacut` | Qt Quick video trimmer, not a DAP app. | omarchy-stable aarch64 0.7.2-1 | GPU / llvmpipe-hostile |
| `omawrite` | Qt Quick Markdown writer, not a DAP app. | omarchy-stable aarch64 0.7.2-1 | GPU / llvmpipe-hostile |
| `omarchy-nvim` | 56 MiB Neovim distro, not needed. | omarchy-stable aarch64 2026.9.21-5 | heavy |
| `omarchy-hyprland-titlebars` | Floating-desktop titlebars we are not using. | omarchy-stable aarch64 0.2.2-2 | GPU / llvmpipe-hostile |
| `omarchy-local-ai` | Local model runner; too heavy, and only in omarchy-edge, not stable. | omarchy-edge aarch64 only 0.6.4-1 | heavy, only in omarchy-edge, not stable |
| `omarchy-power-profiles-daemon` | Laptop power-profiles daemon; AM2 power handling belongs in am2-device. | omarchy-stable aarch64 0.30-3 | — |
| `omarchy-screensaver` | Omarchy screensaver; screen-off belongs in am2-device. Only in omarchy-edge, not stable. | omarchy-edge aarch64 only 1.3.1-1 | only in omarchy-edge, not stable |
| `owe` | Video/GIF wallpaper engine; needs GPU, wastes CPU on llvmpipe. | omarchy-stable aarch64 0.2.14-1 | GPU / llvmpipe-hostile |
| `pamixer` | PulseAudio/PipeWire mixer; volume on this device is the codec's hardware master volume via amixer. | ALARM extra 1.6-3 | — |
| `papers` | 19 MiB GNOME document viewer, not a DAP default. | ALARM extra 51.1-1 | — |
| `pinta` | Paint app, not needed. | omarchy-stable aarch64 3.1.2-1 | — |
| `plain` | Omarchy config editor; we already have nano and vim. Only in omarchy-edge, not stable. | omarchy-edge aarch64 only 0.3.3-1 | only in omarchy-edge, not stable |
| `podman` | Containers; same USER_NS / weight objections as Docker. | ALARM extra 6.2.0-1 | heavy, needs kernel features this 5.4 tree lacks (e.g. USER_NS) |
| `postgresql-libs` | Database client libs, not needed. | ALARM extra 18.6-5 | — |
| `python-poetry-core` | Python packaging tool, not a default app. | ALARM extra 2.5.0-1 | — |
| `qt6-base` | Do not pull the Qt stack until an app we actually ship needs it. | ALARM extra 6.12.0-5 | — |
| `qt6-declarative` | Qt Quick; the apps that need it are being dropped. | ALARM extra 6.12.0-4 | — |
| `qt6-multimedia` | Qt extra, same reason. | ALARM extra 6.12.0-1 | — |
| `qt6-svg` | Qt extra, same reason. | ALARM extra 6.12.0-1 | — |
| `qt6-wayland` | Qt extra, same reason. | ALARM extra 6.12.0-1 | — |
| `qtengine` | Qt theme engine; only in omarchy-edge, not stable, and we are not theming Qt apps. | omarchy-edge aarch64 only 0.2.4-5 | only in omarchy-edge, not stable |
| `ttfx` | Terminal visual effects, against the lean-UI rule. | omarchy-stable aarch64 0.5.0-3 | — |
| `qemu-user-static-binfmt` | x86 emulator binfmt; not needed on the player. | omarchy-stable aarch64 1:1.11.1.2+ds.3-1 | — |
| `qt6-imageformats` | Qt extra, same reason. | ALARM extra 6.12.0-1 | — |
| `quickshell` | Qt Quick desktop shell with animations; agreed to keep the UI simple on llvmpipe. | ALARM extra 0.3.2-1; omarchy-stable aarch64 0.3.2.r7.g2b4501a-1 | GPU / llvmpipe-hostile |
| `rtkit` | Realtime kit for PipeWire; no PipeWire on the music path. | ALARM extra 0.14-2 | — |
| `ruby` | Language runtime, not needed. | ALARM extra 3.4.12-2 | — |
| `sddm` | Display manager; we start Hyprland ourselves from capstan-hyprland.service. | ALARM extra 0.21.0-7 | — |
| `signed` | PDF form filler, not needed. | omarchy-stable aarch64 0.3.1-1 | GPU / llvmpipe-hostile |
| `superwhisper-bin` | 173 MiB voice dictation; no microphone use on this device. | omarchy-stable aarch64 1.3.1-1 | heavy |
| `system-config-printer` | Printer setup, no printer. | ALARM extra 1.5.18-7 | — |
| `tesseract` | OCR engine, not needed. | ALARM extra 5.5.4-1 | — |
| `tesseract-data-eng` | OCR data, not needed. | ALARM extra 2:4.1.0-5 | — |
| `tree-sitter-cli` | Dev tool for Neovim stacks, not needed. | ALARM extra 0.26.9-1 | — |
| `tobi-try` | Scratch directories for 'vibe coding', not a DAP app. | omarchy-stable aarch64 1.10.1-3 | — |
| `tzupdate` | Sets timezone from IP geolocation; this image is fixed at UTC. | omarchy-stable aarch64 3.1.0-2 | — |
| `ufw-docker` | Docker firewall helper; Docker is dropped. | omarchy-stable aarch64 251123-2 | — |
| `usage` | CLI specification tool, not needed. | ALARM extra 7.3.0-1 | — |
| `vi` | No package named vi in Arch Linux ARM; the image already has vim, nano and ex-vi-compat. | omarchy-edge aarch64 only 1:070224-9 | package name does not match Arch Linux ARM, no aarch64 build found, only in omarchy-edge, not stable |
| `wireplumber` | PipeWire session manager; must not sit on the bit-perfect music path. | ALARM extra 0.5.19-1 | heavy |
| `xorg-xrandr` | X11 RANDR on a fixed 720x1280 panel. | ALARM extra 1.5.4-1 | — |
| `zbar` | QR/barcode decoder, aimed at a camera we do not have. | ALARM extra 0.23.95-3 | — |
| `pipewire-jack` | PipeWire JACK provider; must not sit on the bit-perfect music path (walkman_hires is raw ALSA hw). | ALARM extra 1:1.6.11-1 | — |
| `gst-plugin-pipewire` | PipeWire GStreamer plugin; PipeWire must not sit on the bit-perfect music path. | ALARM extra 1:1.6.11-1 | — |

## AM2-only additions (not in Omarchy defaults)

### Install by default (verified in Arch Linux ARM)

| Package | Reason | Availability |
|---|---|---|
| `alsa-ucm-conf` | UCM2 profile for imx-audio-cxd3778gf; already on the image. | ALARM extra 1.2.16.1-1; omarchy-edge aarch64 only 1.2.16.1.r45.gd260eed-4 |
| `archlinuxarm-keyring` | ALARM packaging keys. | ALARM core 20240419-2 |
| `base` | Arch Linux ARM base metapackage. | ALARM core 3-3 |
| `cloud-guest-utils` | Provides growpart, used by capstan-growroot on first boot. | ALARM extra 0.34-1 |
| `nano` | Editor already on the ALARM image; keep for console/serial rescue. | ALARM core 9.3-1 |
| `openssh` | SSH over USB NCM, already in use. | ALARM core 10.6p2-1 |
| `polkit` | Already on the image; needed by the desktop session. | ALARM extra 128-1 |
| `sudo` | Already on the image. | ALARM core 1.9.17.p2-7 |
| `ttf-dejavu` | Latin UI/terminal font already on the image (instead of 107 MiB noto-fonts). | ALARM extra 2.37+18+g9b5d1b2f-8 |
| `which` | Tiny helper already on the ALARM image. | ALARM core 2.25-1 |
| `seatd` | Seat manager already installed as a Hyprland/aquamarine dependency; make it explicit and enabled. | ALARM extra 0.9.3-1 |
| `mpd` | Recommended bit-perfect music daemon (ALSA hw, no resample, hardware master volume). In Arch Linux ARM extra. | ALARM extra 0.24.19-1 |
| `mpc` | Tiny MPD command-line client, useful over SSH and for button mappings. | ALARM extra 0.35-1 |

`alsa-utils`, `dosfstools`, `foot` and `hyprland` are already in the Keep table above. The rows here are the extra AM2/ALARM names.

### On-screen keyboard (wanted, package not settled)

| Package | Reason | Availability |
|---|---|---|
| `wvkbd` | On-screen keyboard the project keeps. Not in Arch Linux ARM or Omarchy aarch64 repos (AUR only). Needs a local package, or use squeekboard (ALARM extra, 5.7 MiB) instead. | not in ALARM or Omarchy aarch64 stable/edge (AUR only, unverified as a binary) |
| `squeekboard` | Arch Linux ARM on-screen keyboard (5.7 MiB), the packaged alternative if we do not build wvkbd. | ALARM extra 1.43.1-6 |

See open decisions. Until that is chosen, `am2-base.packages` comments both names and does not install either.

### Audio and input extras (optional, not default)

| Package | Reason | Availability |
|---|---|---|
| `iwd` | Preferred lightweight Wi-Fi daemon to pair with systemd-networkd, once wlan.ko is un-blacklisted. Not an Omarchy default (they use NetworkManager). | ALARM extra 3.12-2 |
| `ncmpcpp` | ncurses MPD client for SSH; the panel UI is our own player. | ALARM extra 0.10.1-9 |

### Planned packages (not packaged yet — do not `pacman -S` these)

| Name | Status | Role |
|---|---|---|
| `am2-device` | planned / not packaged | Agreed name. Hardware support only: display and power services, button and hold-switch mapping, udev rules, sound-chip settings, USB gadget, growroot, boot log. |
| `capstan-player` | planned / not packaged | Proposed name only, matching existing binaries (capstan-player, capstan-player-feed, capstan-player-full). Not packaged yet. The music player app, not tied to this board. |
| `(sound effects library)` | planned / not packaged | Agreed as its own package; name not chosen. DC Phase Linearizer, 10-band EQ, optional Dynamic Normalizer. The player loads it; bit-perfect playback bypasses it. |
| `(touch gesture helper)` | planned / not packaged | Idea only, no package name. A small program that reads the touchscreen and turns edge swipes into home/back, as used by Omarchy-mobile ports. Not written yet. |

A future companion app lives on a Linux laptop, not on this image.

systemd 259.5 stays self-built and pinned (`IgnorePkg = linux-aarch64 linux-firmware* systemd systemd-libs systemd-sysvcompat systemd-resolvconf`). It is not an Omarchy package and must not be replaced by a repo systemd.

## Diff against the live card

Target default explicit set = the 16 Omarchy keeps + the verified AM2-only defaults above (`alsa-ucm-conf`, `archlinuxarm-keyring`, `base`, `cloud-guest-utils`, `nano`, `openssh`, `polkit`, `sudo`, `ttf-dejavu`, `which`, `seatd`, `mpd`, `mpc`). The on-screen keyboard and the planned `am2-*` packages are not in this diff until they exist or a name is chosen.

### Recommend adding (not on the explicit list today)

| Package | Notes |
|---|---|
| `bash-completion` | Not installed. |
| `brightnessctl` | Not installed. Confirm a sysfs backlight exists before relying on it. |
| `fontconfig` | Already present as a dependency; make it explicit if we use this list as the image recipe. |
| `hyprland-guiutils` | Already present as a Hyprland dependency; make it explicit in the recipe. |
| `jq` | Not installed. |
| `less` | Not installed. |
| `man-db` | Not installed. |
| `mpc` | Not installed. Same as mpd. |
| `mpd` | Not installed. Can wait for the player package, or be added now as its backend. |
| `seatd` | Already installed as a dependency; make it explicit (and keep it enabled). |
| `socat` | Not installed. |
| `unzip` | Not installed. |
| `wireless-regdb` | Not installed; needed when Wi-Fi is enabled. |
| `wl-clipboard` | Not installed. |
| `xdg-user-dirs` | Not installed. |

### Recommend removing from the explicit set

These came with the ALARM tarball. Removing them is optional cleanup, not urgent.

| Package | Notes |
|---|---|
| `dhcpcd` | Installed with the ALARM tarball, but disabled and inactive. Networking is systemd-networkd. |
| `net-tools` | Legacy ifconfig stack; iproute2 is already present. Safe to drop when convenient. |
| `ex-vi-compat` | Tiny vi compatibility stub; vim is already installed. Safe to drop when convenient. |

Already present and should stay: `alsa-ucm-conf`, `alsa-utils`, `archlinuxarm-keyring`, `base`, `cloud-guest-utils`, `dosfstools`, `foot`, `hyprland`, `nano`, `openssh`, `polkit`, `sudo`, `ttf-dejavu`, `which`.

## Notable keeps

- Hyprland, foot, ALSA (`alsa-utils` + `alsa-ucm-conf`), SSH, and the small sysadmin set (`less`, `man-db`, `jq`, `socat`, `unzip`, `bash-completion`).
- `mpd` + `mpc` as the bit-perfect backend recommended in `player-audio/README.md` (ALSA `hw`, `dop no`, `auto_resample no`, hardware `master volume`).
- `seatd` made explicit, `wireless-regdb` ready for later Wi-Fi, `brightnessctl` and `wl-clipboard` as tiny helpers.
- `ttf-dejavu` kept instead of pulling 107–400 MiB of Noto fonts by default.

## Notable drops

- **Browsers and Electron:** `google-chrome` (443 MiB, sandbox needs USER_NS), `obsidian` (363 MiB).
- **Office and desktop suite:** `libreoffice-fresh` (467 MiB), `papers`, `pinta`, `hype`, `signed`, `omacalc`, `omawrite`, `omacut`, `plain`, `aether`.
- **Containers, VMs, AI, heavy dev:** `docker*`, `podman`, `crun`, `qemu-user-static-binfmt`, `omarchy-local-ai`, `mise-bin` (132 MiB), `herdr`, `cmake` (117 MiB), `dotnet-runtime` (no aarch64 build found).
- **PipeWire stack:** `wireplumber`, `pipewire-jack`, `gst-plugin-pipewire`, `rtkit`, `pamixer`. Desktop sounds can stay on the existing dmix device; music must not go through PipeWire.
- **GPU / animation:** `quickshell`, `owe`, `gpu-screen-recorder`, `gliff`.
- **Wrong I/O:** `monologue` (no camera), `superwhisper-bin` (173 MiB, no mic), `zbar` (no camera), `cups*` (no printer), `asdcontrol` / `bolt` / `ddcutil` (wrong hardware).
- **Display manager and NetworkManager:** `sddm` (we start Hyprland ourselves), `networkmanager` (we already run systemd-networkd).
- **A second music player:** `cliamp` (71 MiB).

## Open decisions

1. **On-screen keyboard:** `wvkbd` (the one discussed; AUR only, we would build and ship a local package) versus `squeekboard` (already in Arch Linux ARM extra, 5.7 MiB). Recommendation: package `wvkbd` ourselves if you prefer that keyboard, otherwise install `squeekboard` and move on.
2. **When to install `mpd` / `mpc`:** now, as part of the next image, or only as dependencies of the future player package. Recommendation: put them in the default list now, configured later for `walkman_hires`.
3. **Cleanup of unused ALARM defaults:** remove `dhcpcd` (unused), and optionally `net-tools` and `ex-vi-compat`. Recommendation: yes, on the next image build, not as a live experiment.
4. **Wi-Fi:** add `iwd` (with systemd-networkd) only after `wlan.ko` is un-blacklisted and tested. Stay away from NetworkManager.
5. **Bluetooth:** keep `bluez*` optional until it is tested; it is not a default.
6. **zram:** the player has 3.5 GiB RAM and no swap. `zram-generator` can wait until we see memory pressure.
7. **Fonts:** stay on `ttf-dejavu`, or add `noto-fonts` / `noto-fonts-emoji` (and CJK only if you need it). Recommendation: stay on DejaVu until a missing glyph actually hurts.
8. **A browser on the player:** I would not. Chromium's sandbox cannot work without USER_NS, and a unsandboxed or heavy browser is a poor fit. Use the companion app / laptop instead.
9. **Package names** for the sound-effects library and the touch-gesture helper, and confirmation that the player package should be called `capstan-player` (that is only a proposal, matching the existing binaries).
10. **Official Omarchy repo later:** `https://pkgs.omarchy.org/stable/aarch64/` exists (221 packages today). This filter does not add the `omarchy` metapackage or switch pacman to that repo. That would be a separate, explicit decision.

## Machine-readable lists

- [`am2-base.packages`](../../image/base.packages) — default explicit installs (verified names only; planned / unverified names are comments)
- [`am2-optional.packages`](../../image/optional.packages) — optional, not installed by default

