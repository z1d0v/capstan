# Packages

Every Capstan package lives in `packages/<name>/` with its PKGBUILD, local sources and LICENSE; the UI apps
have their own PKGBUILDs under `ui/`. `ci/build-packages.sh` builds them all, in dependency order, into a local
pacman repository (`build/repo/capstan.db`), and the image installs from it ([BUILD.md](BUILD.md)).

| Package | Version | What it is |
|---|---|---|
| [capstan-aquamarine](../packages/capstan-aquamarine/) | 0.16.0 | A very light linux rendering backend library (Capstan: no renderer retry on KMS-only GPUs) |
| [capstan-audio](../packages/capstan-audio/) | 0.7.0 | Capstan audio: jack-aware routing and volume daemon, CXD3778GF DAC table loader, MPD outputs and DSP restore (NW-WM1AM2 / WM1ZM2) |
| [capstan-base](../packages/capstan-base/) | 0.7.0 | Capstan system defaults for the NW-WM1AM2 / WM1ZM2: capstan group, session-user config, presets, kernel, journald, logind, USB network |
| [capstan-boot](../packages/capstan-boot/) | 0.7.0 | Capstan boot bookkeeping: boot logs, boot-success marker, first-boot root grow, reboot to fastboot (NW-WM1AM2 / WM1ZM2) |
| [capstan-clock](../packages/capstan-clock/) | 0.7.0 | Capstan clock: restore the time at boot, set it from NTP on Wi-Fi (or, opt-in, the computer over USB), write the RTC |
| [capstan-kernel-modules](../packages/capstan-kernel-modules/) | 5.4.233.capstan1 | Kernel modules for the Capstan kernel 5.4.233-capstan1, in their own tree next to older kernels'. Built from a kernel build dir (`CAPSTAN_KERNEL_OUT`), not by `ci/build-packages.sh` ([KERNEL.md](KERNEL.md)) |
| [capstan-device-am2](../devices/am2/capstan-device-am2/) | 0.8.0 | Device description (`/usr/share/capstan/device.json`, [device.md](device.md)) for the NW-WM1AM2. Data only; `provides=capstan-device` |
| [capstan-input](../packages/capstan-input/) | 0.7.0 | Capstan input handler: power, hold switch, volume keys, screen on/off, edge gestures (NW-WM1AM2 / WM1ZM2) |
| [capstan-library-sync](../packages/capstan-library-sync/) | 0.7.0 | Index new music on the player and add artist bios and album notes when online (no downloads, nothing on the computer) |
| [capstan-modules-late](../packages/capstan-modules-late/) | 0.7.0 | Capstan: load non-UI kernel modules after the first frame (NW-WM1AM2 / WM1ZM2) |
| [capstan-dsp](../packages/capstan-dsp/) | 0.7.0 | Capstan DSP host (MPD pipe output -> plugin chain -> ALSA), with a 10-band EQ and limiter (NW-WM1AM2 / WM1ZM2) |
| [capstan-effects-am2](../packages/capstan-effects-am2/) | 0.8.0 | Capstan: NW-WM1AM2 compatibility and vendor-wrapper DSP plugins (DC Phase Linearizer, 10-band EQ, Dynamic Normalizer, Vinyl, DSEE Ultimate) |
| [capstan-mpd](../packages/capstan-mpd/) | 0.24.19 | Music Player Daemon, slim local-library/ALSA-only build for Capstan (NW-WM1AM2 / WM1ZM2, no ffmpeg) |
| [capstan-platform](../packages/capstan-platform/) | 0.7.0 | Capstan platform plumbing: panel bind (capstan-display), USB-C gadget network (capstan-usb-gadget), no units for the internal eMMC |
| [capstan-session](../packages/capstan-session/) | 0.7.0 | Capstan session base: capstan-session.target, capstan-session-start and the capstan-compositor helper ([COMPOSITOR.md](COMPOSITOR.md)) |
| [capstan-session-hyprland](../packages/capstan-session-hyprland/) | 0.7.0 | Capstan Hyprland fallback session (capstan-hyprland.service, capstan-start-hyprland, hyprland.lua); optional |
| [capstan-session-sway](../packages/capstan-session-sway/) | 0.7.0 | Capstan sway session, the default (capstan-sway.service, capstan-start-sway, pixman renderer, scale 2) |
| [capstan-splash](../packages/capstan-splash/) | 0.7.0 | Capstan early boot splash (static DRM program, late milestones, timings unit) for NW-WM1AM2 / WM1ZM2 |
| [capstan-sway](../packages/capstan-sway/) | 1.12 | Tiling Wayland compositor (Capstan: lean build on capstan-wlroots, no bar, nag or tray) |
| [capstan-bluealsa](../packages/capstan-bluealsa/) | 5.0.0 | BlueALSA (A2DP source: LDAC, aptX HD, aptX, AAC, SBC) built for Capstan, plus capstan-bt-codec: codec policy, MPD output switching, AVRCP volume and buttons; started with bluetoothd by a `bluetooth.service` drop-in |
| [capstan-radio](../packages/capstan-radio/) | 0.7.0 | Capstan Wi-Fi (iwd on Sony's qcacld driver) and Bluetooth (QCA9377 UART bring-up) for the NW-WM1AM2 / WM1ZM2 |
| [capstan-regdb](../packages/capstan-regdb/) | 2023.09.01 | Wireless regulatory database signed with the key Linux 5.4 trusts (wireless-regdb 2023.09.01) for Capstan |
| [capstan-sys](../packages/capstan-sys/) | 0.7.0 | Capstan battery, charger, backlight, screen timeout, power, DSP and radio control helper (NW-WM1AM2 / WM1ZM2) |
| [capstan-systemd](../packages/capstan-systemd/) | 259.5 | systemd 259.5 for Capstan: generated from Arch Linux ARM's pinned PKGBUILD plus capstan-systemd.patch (prepare.sh) |
| [capstan-theme](../packages/capstan-theme/) | 0.7.0 | Capstan theme engine (capstan-theme CLI, wallpaper helper, theme contract, skel seed) |
| [capstan-theme-midnight-gold](../packages/capstan-theme-midnight-gold/) | 0.7.0 | Default Capstan theme (Midnight Gold) for NW-WM1AM2 / WM1ZM2 |
| [capstan-theme-atlas-liner](../packages/capstan-theme-atlas-liner/) | 0.8.0 | Capstan Atlas liner theme (art deco petrol and copper, Josefin Sans, framed tiles) for NW-WM1AM2 / WM1ZM2 |
| [capstan-theme-sage-bureau](../packages/capstan-theme-sage-bureau/) | 0.8.0 | Capstan Sage bureau theme (art deco khaki and sage, IBM Plex Sans, full-width home, five painted wallpapers) for NW-WM1AM2 / WM1ZM2 |
| [capstan-theme-washi](../packages/capstan-theme-washi/) | 0.8.0 | Capstan Washi theme (washi paper, sumi ink, crimson seal, Zen Kaku Gothic New + Shippori Mincho, five painted wallpapers) for NW-WM1AM2 / WM1ZM2 |
| [capstan-theme-modern](../packages/capstan-theme-modern/) | 0.7.0 | Capstan Modern theme (dark/bright, Inter, flat gold) for NW-WM1AM2 / WM1ZM2 |
| [capstan-theme-tokyo-night](../packages/capstan-theme-tokyo-night/) | 0.7.0 | Capstan Tokyo Night theme (palette from Omarchy v4.5.0) for NW-WM1AM2 / WM1ZM2 |
| [capstan-wvkbd](../packages/capstan-wvkbd/) | 0.21 | On-screen keyboard for wlroots-style compositors (wvkbd mobintl) plus the capstan-osk toggle |
| [capstan-wlroots](../packages/capstan-wlroots/) | 0.20.2 | Modular Wayland compositor library (Capstan: DRM + libinput, pixman/GLES2, no Xwayland or Vulkan) |

The patched upstreams keep the upstream version. capstan-mpd, capstan-aquamarine, capstan-wvkbd, capstan-wlroots
(`wlroots0.20`), capstan-sway (`sway`) and capstan-regdb (`wireless-regdb`) `provide` and `conflict` with the Arch
package they replace. capstan-systemd builds Arch's own package names (systemd,
systemd-libs, ...) from a pinned PKGBUILD, so the image pins those, and aquamarine, with `IgnorePkg`
(`image/chroot-packages.sh`) and `pacman -Syu` never swaps them for repo versions.

## Conventions

- Capstan's own packages carry the Capstan release as `pkgver` (0.7.0) and count builds within it in `pkgrel`;
  patched upstreams keep the upstream version; `sha256sums` kept current with `tools/dev/updsums.py`.
- System units go to `/usr/lib/systemd/system`, user units to `/usr/lib/systemd/user`; enabling is done by the
  presets in capstan-base, never by symlinks inside a package.
- Configuration the user may edit is listed in `backup=()`.
- Downloaded sources are pinned by sha256 and never committed (see `.gitignore`).

## Image package lists

- [image/base.packages](../image/base.packages): Arch Linux ARM packages installed by default.
- [image/optional.packages](../image/optional.packages): useful extras, not installed by default.
- The compositor is sway (capstan-sway, capstan-session-sway). The Hyprland fallback (`hyprland`,
  `hyprland-guiutils`, capstan-aquamarine, capstan-session-hyprland) is in optional.packages; the image builds the
  optional capstan-* packages but does not install them. See [COMPOSITOR.md](COMPOSITOR.md).

How these were chosen from Omarchy's defaults: [notes/package-filter-2026-11-14.md](notes/package-filter-2026-11-14.md).
