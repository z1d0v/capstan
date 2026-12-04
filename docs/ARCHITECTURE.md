# Architecture

## Boot chain

```
U-Boot (stock) ─ boot_a: boot.img v3
   ├─ kernel: Linux 6.18.37 (NXP linux-imx + Capstan patch series under kernel/)
   │          or legacy Sony Linux 5.4.233 (devices/am2/kernel)
   └─ initramfs (busybox):
        early modules → mount root (eMMC userdata / LABEL=CAPSTAN_ROOT or microSD LABEL=AM2ROOT)
        → switch_root, or fall back to fastboot (wm-fastboot) / watchdog recovery
systemd 259.5 (capstan-systemd)
   ├─ capstan-splash (per-theme boot splash pack, fallback-modern.pack)
   ├─ capstan-modules-late: non-UI modules after the first frame
   ├─ capstan-audio, capstan-input, capstan-sys, capstan-platform services
   └─ capstan-sway.service (User=z1d0v by default) → sway (pixman, scale 2) → capstan-session.target (user units)
        (or capstan-hyprland.service → Hyprland, the fallback: `capstan-sys session compositor hyprland`)
        └─ ui/: player, shell (status bar, shade, OSD), widgets, settings
```

Only `boot_a` (and optionally `userdata` when moving rootfs to internal eMMC) is written. U-Boot, `vbmeta`, and
every vendor/calibration partition stay stock, so stock firmware can be restored by flashing the stock boot image
back ([BOOT.md](BOOT.md), [RECOVERY.md](RECOVERY.md)).

## Storage

| Where | What |
|---|---|
| internal eMMC (`CAPSTAN_ROOT`) or microSD (`AM2ROOT`, ext4) | Capstan root filesystem |
| microSD partition `AM2FAT` (vfat), mounted at `/mnt/am2fat` | boot logs, splash packs, rescue markers |
| music partition / microSD music folder | user audio library ([MUSIC-PARTITION.md](MUSIC-PARTITION.md)) |

## Session and permissions

- The session user is set at image build time (`CAPSTAN_USER`, default `z1d0v`) and recorded in
  `/etc/capstan/user.conf`. The image adds a `User=` drop-in to `capstan-sway.service` and
  `capstan-hyprland.service` when it differs.
- Members of the `capstan` group may run only narrowly scoped root helpers without a password, through sudoers:
  `capstan-audio-route`, `capstan-sys`, and `capstan-radio-autooff set {wifi,bluetooth} {on,off}`.
- Services are enabled with systemd presets shipped by `capstan-base` (system and user), never by symlinks in
  packages.

## Packages

| Package | Role |
|---|---|
| capstan-base | group, session-user config, presets, kernel/journald/logind/resolved defaults, USB network |
| capstan-platform | panel bind, USB-C gadget network and UAC2/MTP switching |
| capstan-boot | boot logs, boot-success marker, first-boot root grow, deferred-start UI readiness |
| capstan-splash | early boot splash daemon (per-theme splash packs + Modern dark fallback) |
| capstan-modules-late | loads non-UI modules after the first frame |
| capstan-audio | routing and volume daemon, DAC table loader, ALSA and UCM config |
| capstan-bluealsa | BlueALSA A2DP source (LDAC, aptX HD, aptX, AAC, SBC) and codec/AVRCP policy daemon |
| capstan-dsp, capstan-effects-am2 | modular C DSP host and NW-WM1AM2 compatibility/vendor-wrapper plugins (EQ, DCPL, normalizer, Vinyl, DSEE Ultimate) |
| capstan-levels | spectrum & waveform feed for the player (socket-activated user service, MPD "levels" pipe tap, idle-exit) |
| capstan-input | buttons, hold switch, volume keys, screen on/off, edge gestures |
| capstan-library-sync | on-device inotify library rescan and charging-only extractive bio/album notes |
| capstan-radio, capstan-radio-autooff, capstan-regdb, capstan-firmware-qca9377 | Wi-Fi/BT plumbing, idle radio auto-off, regulatory DB, and mainline 6.x QCA9377 firmware |
| capstan-sys | battery, charger, backlight, screen timeout, power, DSP and radio control |
| capstan-session | session target, session start hook, `capstan-compositor` helper ([COMPOSITOR.md](COMPOSITOR.md)) |
| capstan-session-sway, capstan-session-hyprland | the sway session (default) and the Hyprland fallback: unit, start script, config |
| capstan-theme, capstan-theme-* | theme engine and six built-in themes ([THEMES.md](THEMES.md)) |
| capstan-systemd, capstan-mpd, capstan-wlroots, capstan-sway, capstan-aquamarine, capstan-wvkbd | upstream software with small Capstan patches or lean builds |

## Source tree

```
devices/   per-device overlay (device.json), legacy 5.4 kernel recipe, boot.img builder, install guide
boot/      shared initramfs and reproducible cpio tools
image/     root filesystem image builder and its config (config.env, base.packages, optional.packages)
packages/  one directory per capstan-* package, self-contained (PKGBUILD + sources + LICENSE)
themes/    generator for the committed theme trees
ui/        first-party Capstan deck apps (player, settings, shell, widgets, toolkit, library indexer)
tools/     dev/ (checksums, theme staging), vendor/ (vendor file manifest), diag/ (display probes)
ci/        lint.sh, test.sh, forbidden-strings, the aarch64 package build
docs/      this documentation
```

Music library data (indexes, artwork caches, play history) lives only on the device and is never part of the
repository; the code that builds it is.
