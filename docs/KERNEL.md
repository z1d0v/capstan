# Kernel

Capstan runs Sony's own Linux 5.4.233 kernel for the NW-WM1AM2 / WM1ZM2, rebuilt from Sony's published GPL source
(release `20240528_1.09.00`, [oss.sony.net](https://oss.sony.net/Products/Linux/Audio/NW-WM1AM2_20240627.html)).
Keeping Sony's kernel and configuration means Sony's audio drivers work and the stock vendor modules still load.

```sh
devices/am2/kernel/build-kernel.sh                     # 5.4.233-capstan1 (default profile) -> devices/am2/kernel/work/out
KPROFILE=v8 CANON=v8 devices/am2/kernel/build-kernel.sh  # the boot-v8/v9 kernel, byte-identical Image
```

Pinned inputs are in `devices/am2/kernel/kernel.env`. Two profiles (`KPROFILE`):

| Profile | `uname -r` | What it is |
|---|---|---|
| `capstan1` (default) | `5.4.233-capstan1` | Sony's source + `devices/am2/kernel/patches/` + `config.capstan1.fragment`. boot-capstan1.img |
| `v8` | `5.4.233-g7b0072644ca0-ab68` | Sony's release name and banner, no patches. boot-v8 / boot-v9 / the 0.1.0 boot.img |

Kernels Capstan compiles with changes carry `capstan` in their release: `5.4.233-capstan1`, and the number goes up
with each rebuild that changes the kernel. Each release has its own module tree (`/usr/lib/modules/<release>`), so
an older boot.img still boots with its own modules.

## The capstan1 kernel

Changes on top of Sony's 1.09.00 source (all three patches are GPL-2.0, like the kernel):

1. `0001-USB-core-add-usb_pipe_type_check.patch`: the exported helper from linux-5.4.y that the newer sound/usb code
   calls. Nothing else in the USB core changes.
2. `0002-ALSA-usb-audio-5.4.302-stable-fixes.patch`: `sound/usb` brought from 5.4.233 to 5.4.302 (the last 5.4.y) by a
   three-way merge (base upstream v5.4.233, theirs upstream v5.4.302). It merged cleanly and keeps every Sony change
   (Android vendor-ops hooks, `CONFIG_SND_USB_ICX`, the `dev_lock` mutex, Sony's two reverts) line for line. Mostly
   descriptor-validation hardening plus a few device quirks.
3. `0003-wifi-cfg80211-add-wens-regdb-certificate.patch`: Chen-Yu Tsai's (CN=wens) wireless-regdb certificate, the
   key every wireless-regdb release since 2024.01.23 is signed with (the same file as linux-5.4.302's
   `net/wireless/certs/wens.hex`). The upstream sforshee key and the vendor's key stay, so all three generations
   of `regulatory.db` verify.

Config (`config.capstan1.fragment`): `SND_USB_AUDIO=m` (snd-usb-audio and snd-usbmidi-lib become modules, which makes
`SND_HWDEP` a module too), so later USB-audio driver updates ship as a package instead of a boot.img flash; and
`LOCALVERSION_AUTO` off, so the release is exactly `5.4.233-capstan1`. The banner names the build as
`capstan@capstan`, `Tue Nov 17 00:00:00 UTC 2026`.

ABI: every exported symbol keeps its modversions CRC: all 11,984 of the v8 kernel's `Module.symvers` (and all 12,002
with the AF_ALG modules), 0 changed, 0 removed. One symbol is added (`usb_pipe_type_check`), and 10 sound/usb and
hwdep exports move from vmlinux into their modules; no other module imports them. The other 128 modules are the same
code as before (identical `.text`; only vermagic and build-path strings differ). Sony's prebuilt `wlan.ko` therefore loads unchanged: with
`CONFIG_MODVERSIONS` the kernel compares only the part of vermagic after the release (`same_magic()` in
`kernel/module.c`) plus every imported CRC, and all 309 of its CRCs match. `devices/am2/kernel/abicheck.py` proves both for
a build:

```sh
devices/am2/kernel/abicheck.py devices/am2/kernel/work/out --old <v8 build>/Module.symvers --ko <device>/extra/stock/wlan.ko
```

The modules ship as `packages/capstan-kernel-modules` (built from a kernel build dir, see its PKGBUILD); its install
script copies the user's `extra/stock/wlan.ko` from the previous kernel's tree and runs depmod.

## What matches stock (KPROFILE=v8)

- The `Linux version` banner is byte-identical to firmware 1.09.00's `/proc/version`. The build user, host,
  version and timestamp are set to Sony's.
- Every module we can build passes vermagic (`5.4.233-g7b0072644ca0-ab68 SMP preempt mod_unload modversions aarch64`)
  and every modversions CRC against the device's modules (`devices/am2/kernel/kocmp.py DEVICE_KO_DIR OUT`).
  Not built: `wlan.ko` (qcacld, Sony's extra Android build flags are not public), `icx_nvp_emmc.ko` (no source).
  The stock `wlan.ko` loads, because the CRCs match.
- With `CANON=v8` and the config fragment without the AF_ALG modules, the `Image` is byte-identical to the kernel in
  boot-v8 (sha256 `3732170a…`), and all 125 modules and the depmod files are identical to boot-v8's ramdisk. With
  them (128 modules) the `Image` differs (sha256 `cc885873…`): the kernel embeds its own config and headers
  (`IKCONFIG`, `IKHEADERS`), so most symbols after them move by a few hundred bytes, and about 600 ThinLTO
  `.llvm.<hash>` suffixes change. The new modules load on the boot-v8 kernel, so Wi-Fi needs no boot.img rebuild
  or reflash. At other paths, only ThinLTO's `.llvm.<hash>` symbol
  suffixes differ, because the hash covers the build directory and clang's own include directory. That's why the
  build runs in a private mount namespace in which the source, the build directory and the toolchain all appear at
  fixed paths (for v8: `V8_CANON_SRC`, `V8_CANON_OUT` and `V8_CANON_TC` in `kernel.env`).

## Inputs

- Source: `vendor/nxp-opensource/kernel_imx` and Sony's out-of-tree drivers in `vendor/sony/drivers`
  (`extract-sony-gpl.sh` unpacks just those from Sony's tarball of tarballs).
- Toolchain: Android clang r383902b, the exact compiler and LLD named in the stock banner.
- Config: `publishing/sony_dmp_android_defconfig` + `config.fragment` (+ `config.capstan1.fragment`). Built in: `DEVTMPFS DEVTMPFS_MOUNT FHANDLE`.
  Modules: `AUTOFS4_FS EXFAT_FS SQUASHFS(+XZ,ZSTD) BTRFS_FS`, and `CRYPTO_USER_API_HASH CRYPTO_USER_API_SKCIPHER`
  (`af_alg`, `algif_hash`, `algif_skcipher`: AF_ALG sockets for iwd, [RADIO.md](RADIO.md)). They only use symbols
  Sony's kernel already exports, so they load on the running boot-v8 kernel (every modversions CRC checked against
  the v8 build's `Module.symvers`).
- `KCFLAGS=-Wno-error=incompatible-pointer-types{,-discards-qualifiers} -D__ANDROID_COMMON_KERNEL__`: Sony's files
  fail clang 11's `-Werror` otherwise. The generated code is unchanged.
- Host packages (Debian/Ubuntu names): `binutils-aarch64-linux-gnu`, `binutils-arm-linux-gnueabi` (compat vDSO),
  `bc flex bison libssl-dev libelf-dev kmod`. About 6 to 12 minutes on 8 cores (LTO).
- Patches: `devices/am2/kernel/patches/*.patch`, applied in order to a copy of the source (`$WORK/src-capstan1`); the
  extracted Sony tree itself is never modified.

## Limits

Missing for a modern desktop: user namespaces (Flatpak, bwrap and the Chromium sandbox don't work), Landlock
(pacman runs with `DisableSandbox`), and anything systemd 260+ needs: it requires 5.10, so Capstan pins systemd
259.5 (`packages/capstan-systemd`). Add Linux-only options as modules where possible; any change that touches the
built-in kernel needs a new release name and an `abicheck.py` run, so the stock `wlan.ko` keeps loading.
