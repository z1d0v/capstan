# Boot

```
U-Boot (stock, never modified) → boot_a: boot.img v3 = Sony kernel + Capstan initramfs
  → /init (busybox): splash, modules, root=LABEL=AM2ROOT on the microSD → switch_root → systemd 259.5
```

The stock bootloader, `vbmeta`, `vendor_boot` and every other partition stay as they are. Capstan writes only
`boot_a`.

## Building boot.img

```sh
devices/am2/kernel/build-kernel.sh                         # kernel Image + modules (docs/KERNEL.md)
(cd packages/capstan-splash && makepkg)             # or any aarch64 static build of capstan-splash.c
FIRMWARE_DIR=~/capstan-vendor/usr/lib/firmware \
SPLASH_BIN=packages/capstan-splash/src/capstan-splash \
  devices/am2/mkbootimg.sh build                           # -> build/boot/boot.img
```

`devices/am2/boot.env` pins every input. The ramdisk is assembled from scratch and written by `boot/tools/mkcpio.py`
(sorted names, owner 0:0, fixed mtime, inode numbers counted from 1), so the same inputs always give the same bytes:

| Ramdisk entry | Source |
|---|---|
| `init`, `bin/wm-fastboot`, `etc/wm-{modules.load,extra-modules,skip-modules}` | `devices/am2/initramfs/` |
| `bin/busybox` | Debian `busybox-static` 1.37.0 (deb and binary sha-checked) |
| `bin/capstan-splash`, `usr/share/capstan/splash/fallback-modern.pack` | `SPLASH_BIN`, `packages/capstan-splash` |
| `lib/modules/<krel>/` | every module + depmod files from the kernel build (125 for v8, 131 for capstan1) |
| `lib/firmware/imx/sdma/sdma-imx7d.bin` | linux-firmware (needed before the MD6000 bitstream upload) |
| `lib/firmware/dsd_rme_fw.bit` | `FIRMWARE_DIR`, from your own device ([VENDOR-FILES.md](VENDOR-FILES.md)) |
| `dev/console`, `dev/null` | device nodes written by mkcpio.py (no root needed) |

Header: v3, `os_version 11.0.0`, `os_patch_level 2024-02`, lz4 legacy frames at level 12. The command line starts
with a space: the bootloader appends it to Sony's vendor command line, which ends in `buildvariant=user` without
a trailing space.

## boot-capstan1

boot-capstan1.img (sha256 `bffbdc22…379b`, 34,009,088 bytes) is the plain build with the default kernel profile:

```sh
devices/am2/kernel/build-kernel.sh            # 5.4.233-capstan1, Image sha256 1ca11016…3857
KERNEL_OUT=devices/am2/kernel/work/out FIRMWARE_DIR=… SPLASH_BIN=<sha256 fd65fd9d…> devices/am2/mkbootimg.sh build
```

Compared with boot-v9: the header and command line are identical apart from `kernel_size` and `ramdisk_size`;
every ramdisk entry outside `lib/modules/` (30 entries: `/init`, busybox, splash and its art, firmware, the module
lists) is byte-identical, with the same mode, owner and mtime; `lib/modules/5.4.233-g7b0072644ca0-ab68/` (125
modules) is replaced by `lib/modules/5.4.233-capstan1/` (the same 125 rebuilt, plus `af_alg`, `algif_hash`,
`algif_skcipher`, `snd-hwdep`, `snd-usbmidi-lib` and `snd-usb-audio`). The initramfs still loads exactly the modules
in `etc/wm-modules.load`; USB audio is loaded later by udev when a DAC is plugged in. The rootfs needs
`capstan-kernel-modules` installed first, or the new kernel finds no modules after `switch_root`.

## Reproducing boot-v9

boot-v9 (sha256 `cb550da1…ae80`) is the image the project's own device runs since 16 Nov 2026. A plain build
with the v8 kernel profile reproduces it bit for bit:

```sh
KPROFILE=v8 KERNEL_OUT=… FIRMWARE_DIR=… SPLASH_BIN=<capstan-splash, sha256 fd65fd9d…> devices/am2/mkbootimg.sh build
# -> build/boot/boot.img  cb550da12ce2552a68f8bbdfd1a702ffa756508ffbed53a6030c74e48f4aae80
```

It is the 0.1.0 boot.img (`9bf4cb0b…8d43`) with one changed entry, `usr/share/capstan/splash/background.xrgb8888`:
the capstan-splash 0.1.0-3 art (`a2b4a183…`, IBM Plex Sans Light taglines). The kernel, command line, `/init`,
modules, `wm-fastboot` and the initramfs `capstan-splash` binary (`V9_SPLASH_SHA256`) are unchanged. boot-v9 keeps
the art's own mtime on that entry. The repository now has the capstan-splash 0.1.0-4 art (`67477e16…`,
"Drive your own device"); `boot.env` pins its sha256 and mtime (`SPLASH_BG_MTIME`) for the next boot.img.
A new boot.img has not been built, so boot-v9 and boot-capstan1 still carry the 0.1.0-3 art. A from-scratch
build now uses the 0.1.0-4 art, and `devices/am2/mkbootimg.sh verify boot-v9.img` would also differ on that background entry.

## Reproducing boot-v8

boot-v8 (sha256 `bf29606a…43cf`) is the image the project's own device ran before the 0.1.0 image and boot-v9. It
was made by patching each earlier image in turn, not built from scratch. `devices/am2/mkbootimg.sh verify boot-v8.img` rebuilds it from scratch and compares:

```
== header            identical (apart from the ramdisk size)
== kernel            identical          (kernel built with CANON=v8)
== ramdisk entries   254 / 254 entries; 3 differ in name, mode or content; 251 differ only in metadata
   differs: bin/capstan-splash   (800248 -> 800256 bytes)
   differs: bin/wm-fastboot      (1022 -> 1026 bytes)
   differs: usr/share/capstan/splash/background.xrgb8888   (the repo's 0.1.0-4 art; v8 has the 20 px Barlow art)
== substitution check
reproduced: bf29606afc1ae489f09cd06e257939c954367ebc6823b8be7e513c91638343cf once the entries above use the reference's bytes
```

The substitution check copies the reference's bytes into exactly the entries reported, plus the host metadata
GNU cpio recorded (inode, mtime, nlink, build filesystem device), and rebuilds. Because the result is boot-v8 bit
for bit, those entries are provably the only content differences:

1. **`bin/capstan-splash`:** boot-v8 carries splash **2.1** (sha256 `30c6c3af…`), built before its source was kept.
   The repository has **2.2**, which fixes leftover `/run` files and the timings record after `switch_root`.
   The rootfs has run 2.2 since boot-v6. The 2.1 binary can't be rebuilt, so a from-scratch image has 2.2 in the
   initramfs too. Changing what the device runs needs a `boot_a` flash.
2. **`bin/wm-fastboot`:** one comment line was reworded for publication. The code is unchanged.
3. **`usr/share/capstan/splash/background.xrgb8888`:** the repository has the capstan-splash 0.1.0-4 art ("Drive your own device"). boot-v9 still has the 0.1.0-3 art; a new boot.img has not been built.
4. **Metadata only:** inode numbers, mtimes, link counts and the build filesystem's device number. These come from
   whichever machine ran GNU cpio, and the from-scratch builder normalises them.

The kernel is byte-identical only at the paths the original was built at (`CANON=v8`, [KERNEL.md](KERNEL.md)).
All 125 modules and the depmod files are byte-identical at any path.

## Flashing (owner only)

Flashing replaces `boot_a`. Keep the previous image so you can roll back, and keep `boot_b` stock.

1. On the running Capstan system, `sudo capstan-fastboot --yes` (package `capstan-boot`) writes
   `bootonce-bootloader` into the first 32 bytes of the `misc` partition (like `adb reboot bootloader`) and reboots
   into fastboot. U-Boot clears the request once it has read it. In the initramfs rescue shell the same command is
   `wm-fastboot --yes`. From Android, use `adb reboot bootloader`.
2. `fastboot flash boot_a boot.img`, then `fastboot reboot`.

Never flash U-Boot, `vbmeta`, `mcu_os`, `tee`, `super`, `presistdata` or `misc` from Capstan's tooling.
Unlocking the bootloader, backups, slots, the first install and the way back to Android are in
[INSTALL.md](../devices/am2/INSTALL.md).
Recovery (capstan-fastboot, the rescue shell's `wm-fastboot`, a `CAPSTAN_RESCUE` card) and the eMMC root (the 0.7.0 reference layout) are in
[RECOVERY.md](RECOVERY.md).

## Initramfs behaviour

- Logs go to RAM, plus a synced progress file on AM2FAT (`START`, `MODULES`, `MODULES_DONE`, `SWITCHROOT`). Any boot
  that doesn't reach `SWITCHROOT` makes the next boot *careful*: modules load one by one with synced logging, and
  a module that hangs is skipped automatically next time (`etc/wm-skip-modules`). `wm.debug` forces careful mode.
- If `/init` stalls longer than `wm.stall` seconds (default 90), the i.MX watchdog resets the board, so a hang falls
  back through the A/B retry counter instead of sitting on a black screen. The watchdog is handed to systemd
  without a delay, and `capstan-boot-success` marks the boot good once the session is up.
- The USB-C serial shell comes up after the modules. `wm.hold=N` keeps it N seconds before `switch_root`; on it,
  `touch /run/wm-stay` stops before `switch_root` and `touch /run/wm-go` continues.
- `chroot /newroot $INIT --version` runs first, so a systemd that can't run lands in the rescue shell, not a panic.
- Command line keys: `root= rootfstype= rootflags= init= rescue wm.delay=N wm.hold=N wm.stall=N wm.skip=a,b
  wm.noautoskip wm.nowdog wm.nousb wm.nosplash wm.debug`.
