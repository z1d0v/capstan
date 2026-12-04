# The Capstan microSD image

`image/build-image.sh` builds a raw microSD image from Arch Linux ARM plus the Capstan packages and, with the
default `CAPSTAN_ROOT_TARGET=emmc`, the same root as a tar for the internal eMMC (the 0.7.0 reference layout,
[RECOVERY.md](RECOVERY.md)). You build it yourself,
because the image needs Sony firmware from your own device (see [VENDOR-FILES.md](VENDOR-FILES.md)). An image
that contains vendor firmware is for your own use: don't share it.

## Layout

| Item | Value |
|---|---|
| Partition table | MBR, disk id `0x414d3201` |
| p1 | FAT32, 256 MiB, label **AM2FAT**: `logs/` (journal, dmesg, audio/display/USB state), readable on any computer |
| p2 | ext4, label **AM2ROOT**, the rest of the image. It is the last partition, so `capstan-growroot` grows it to fill the card on first boot |
| root | `root=LABEL=AM2ROOT` on the boot.img command line. The initramfs resolves the label with busybox `findfs` |
| eMMC root | `out/capstan-root-emmc.tar.zst` (`CAPSTAN_ROOT_TARGET=emmc`): the same tree with `PARTLABEL=userdata` as `/` in `/etc/fstab`, for the eMMC `userdata` partition formatted ext4 with label `CAPSTAN_ROOT`; booted by an eMMC boot image (`root=PARTLABEL=userdata`). The card stays the installer and rescue card |
| Manifest | `out/MANIFEST` = `image/MANIFEST`: release, kernel, boot command line, root layout, every package version (checked by `ci/test.sh`) |
| Kernel | Not in the image: it comes from the `boot_a` partition ([BOOT.md](BOOT.md)). `linux-aarch64` and `linux-firmware*` are removed and pinned |
| Modules | `/usr/lib/modules/5.4.233-capstan1` (`KREL` in `image/config.env`), from `devices/am2/kernel/build-kernel.sh` |
| systemd | 259.5 from `packages/capstan-systemd`, pinned. 260+ doesn't boot on kernel 5.4 |
| Session | `capstan-sway.service` starts sway 1.12 (capstan-sway on capstan-wlroots) as the session user on the panel, with the wlroots pixman renderer at scale 2; there is no GPU userspace for galcore on Linux. Hyprland 0.57 (mesa llvmpipe) is an optional fallback ([COMPOSITOR.md](COMPOSITOR.md)) |
| Audio | `/etc/asound.conf` (`walkman_hires` = bit-perfect `hw:…,0`, `walkman_remaster` = `hw:…,3`, `default` = dmix) and the UCM2 profile, from `capstan-audio`. No PulseAudio, PipeWire or softvol on the music path |

The labels `AM2FAT` and `AM2ROOT` are what the boot image and the initramfs look for. Keep them.

## Settings

`image/config.env` holds the defaults. Override them in the environment or in `image/local.env` (gitignored):

| Variable | Default | |
|---|---|---|
| `CAPSTAN_USER` | `z1d0v` | session user; member of `wheel` and the `capstan` group |
| `CAPSTAN_PASSWORD_FILE` | (ask) | file with the password on its first line; never commit it |
| `CAPSTAN_HOSTNAME` | `capstan` | also reachable as `<hostname>.local` over USB |
| `CAPSTAN_TIMEZONE` / `CAPSTAN_LOCALE` / `CAPSTAN_EXTRA_LOCALES` / `CAPSTAN_KEYMAP` | `UTC` / `en_US.UTF-8` / – / `us` | |
| `CAPSTAN_THEME` | `midnight-gold` | see [THEMES.md](THEMES.md) |
| `FIRMWARE_DIR` | – | vendor firmware from your device; without it you get a qemu test image only |
| `CAPSTAN_ROOT_TARGET` | `emmc` | `emmc`: also write `out/capstan-root-emmc.tar.zst` for the internal eMMC; `sd`: the card image only (root on the card, the pre-0.7.0 layout) |
| `IMG`, `SIZE` | `out/capstan.img`, `12G` | |
| `ALARM_MIRROR` | – | pacman mirror for the build and the image, e.g. `https://fl.us.mirror.archlinuxarm.org/$arch/$repo` (the stock list is plain http) |

## First boot

- **Login:** `CAPSTAN_USER` with the password you gave at build time. Root login over SSH is disabled.
  Arch Linux ARM's default `alarm` account is removed.
- **USB-C:** `capstan-usb-gadget` creates a composite gadget with **CDC-NCM** networking and a **CDC-ACM** serial
  console (ECM isn't built into the kernel, and RNDIS needs a driver on macOS).
  The player is `10.55.0.1/24` and runs a DHCP server, so `ssh <user>@10.55.0.1` or `ssh <user>@capstan.local` works.
  The serial console is `serial-getty@ttyGS0` (`screen /dev/tty.usbmodem* 115200` on macOS).
- If the root filesystem isn't found, the initramfs opens a **rescue shell** on the same USB-C serial port.
- `capstan-growroot` runs once (`growpart` + online `resize2fs`) and writes `/var/lib/capstan/growroot.done`.
- `capstan-bootlog.timer` copies logs to `AM2FAT/logs/` 90 s and 15 minutes after boot.
- Time: `capstan-clock` puts a clock that is behind the last known good time back at boot and sets it by SNTP on
  Wi-Fi; `systemd-timesyncd` is left disabled.
- `/etc/machine-id` and the SSH host keys are created on first boot, so no two cards share them.
- `/tmp` is a 256 MiB tmpfs, the journal is persistent but capped, and root is mounted `noatime,commit=60`
  to spare the card.

## Writing the card

`dd` overwrites the whole target disk. Writing to the wrong disk destroys it, whether that's your computer's own
disk or a backup drive. Check the disk number three ways first: the size matches your card, it's listed as
external and physical, and it disappears from the list when you take the card out.

```sh
shasum -a 256 capstan.img.zst                  # compare with out/SHA256SUMS
# macOS
diskutil list external physical                # find the card -> /dev/diskN
diskutil unmountDisk /dev/diskN
zstd -dc capstan.img.zst | sudo dd of=/dev/rdiskN bs=4m status=progress
diskutil eject /dev/diskN
# Linux
lsblk -o NAME,SIZE,TRAN,MODEL                  # find the card -> /dev/sdX or /dev/mmcblkN
zstd -dc capstan.img.zst | sudo dd of=/dev/sdX bs=4M conv=fsync status=progress
```

macOS mounts AM2FAT and may say it can't read the other partition. Click **Ignore**, never "Initialize".

## Testing in qemu

`image/qemu-run.sh` boots the image with a generic arm64 5.4 kernel and the Capstan initramfs, using
`-snapshot` so the image isn't changed. `image/logintest.py` logs in on the serial console and runs a set of checks.
This tests systemd and the services against kernel 5.4, not Sony's drivers. Expected failures in qemu:
`capstan-usb-gadget` (no USB device controller) and the panel/audio units.

## Known risks

| Risk | Notes |
|---|---|
| systemd 260+ doesn't boot on 5.4 | Never remove systemd from `IgnorePkg`. Over time more Arch packages may need a newer kernel or systemd (rolling release on a 2019-era kernel). Before a big `-Syu`, check that no package needs `LIBSYSTEMD_260` symbols |
| Software compositing | sway's pixman renderer is CPU-only; the session has no borders, gaps, blur, shadows or animations, and apps should mark their surfaces opaque. The Hyprland fallback on llvmpipe is slower still |
| No user namespaces or Landlock | Flatpak, bwrap and the Chromium sandbox don't work; pacman runs with `DisableSandbox` |
| SELinux built in without a policy | Harmless. `selinux=0` isn't possible (no BOOTPARAM) |
| sshd allows passwords | Fine over USB. Add a key and set `PasswordAuthentication no` before enabling Wi-Fi |
| Vendor firmware inside | Personal use. Never share an image built with `FIRMWARE_DIR` |
