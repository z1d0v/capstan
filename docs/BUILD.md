# Building Capstan

Everything below runs on a Linux host; nothing touches a device until you flash, which is described in
[BOOT.md](BOOT.md). Outputs go under `build/` (ignored by git) unless noted.

## 0. Host requirements

- Any recent x86_64 or aarch64 Linux with bash, Python 3.11+, git, curl, bsdtar (libarchive-tools), cpio, lz4,
  gcc, mtools, e2fsprogs ≥ 1.47, dosfstools, zstd, rsync, `unshare` (util-linux).
- On x86_64: qemu-user-static with binfmt for the aarch64 chroots.
- About 30 GB free for the kernel and image builds.
- Lint and tests: `pip install ruff` and shellcheck; `ci/lint.sh` and `ci/test.sh` need nothing else.
- Themes: Pillow and `rsvg-convert` (librsvg2-bin) for `themes/generate.py` and `tools/dev/stage-themes.sh`.

## 1. Kernel

```sh
devices/am2/kernel/build-kernel.sh            # fetches Sony's GPL release and Android clang r383902b, builds Image + modules
```

The kernel keeps the stock banner and modversions CRCs. By default it builds at fixed paths inside a private
mount namespace so the result is byte-reproducible; `CANON=v8` reproduces the kernel in the published boot-v8
image exactly. Details: [KERNEL.md](KERNEL.md).

## 2. Vendor files

Sony's firmware (DSD FPGA bitstream, audio tables, touch, Wi-Fi and Bluetooth firmware) is not redistributable.
Extract it from your own player into a directory outside the tree; the extractor checks every file by sha256
([VENDOR-FILES.md](VENDOR-FILES.md)):

```sh
tools/vendor/capstan-firmware-extract ~/walkman-dump ~/capstan-vendor   # dump dir, archive, vendor or super image
```

## 3. boot.img

```sh
FIRMWARE_DIR=~/capstan-vendor/usr/lib/firmware SPLASH_BIN=/path/to/aarch64/capstan-splash \
  devices/am2/mkbootimg.sh build              # -> build/boot/boot.img + SHA256SUMS
devices/am2/mkbootimg.sh verify boot-v8.img   # optional: rebuild and explain every byte that differs
```

The ramdisk is written by `boot/tools/mkcpio.py` (sorted, fixed mtimes, no host uids), so the same inputs give
the same image. [BOOT.md](BOOT.md) covers the initramfs and flashing.

## 4. Packages

The packages build natively on aarch64 or in an emulated chroot:

```sh
sudo ci/alarm-root.sh build/alarm /src/ci/build-packages.sh   # all packages -> build/repo/ (capstan.db)
sudo ci/alarm-root.sh build/alarm /src/ci/build-packages.sh packages/capstan-audio   # just one
```

If plain-http mirrors are blocked on your network, pass an HTTPS mirror:
`sudo ALARM_MIRROR='https://fl.us.mirror.archlinuxarm.org/$arch/$repo' ci/alarm-root.sh …` (the image builder
reads the same variable). Building under emulation takes hours, most of it systemd, aquamarine and MPD.

`capstan-systemd` is generated from Arch Linux ARM's pinned PKGBUILD plus a patch (`prepare.sh`); the other
packages are plain PKGBUILDs with local sources. After editing a package's files run `tools/dev/updsums.py`.
The list of packages and what each installs: [PACKAGES.md](PACKAGES.md).

## 5. Root filesystem image

```sh
cp image/config.env image/local.env    # optional: user name (default z1d0v), hostname, locale, theme
CAPSTAN_REPO_DIR=$PWD/build/repo FIRMWARE_DIR=~/capstan-vendor/usr/lib/firmware \
  sudo -E image/build-image.sh          # -> image/out/capstan.img (+ .zst, SHA256SUMS)
```

Modules come from `MODULES_DIR` (default: the kernel build's `devices/am2/kernel/work/out/modules-staging`).

The session user's password is read from `CAPSTAN_PASSWORD_FILE` or asked for; it is never stored in the
tree or in the image log. Writing the image to a microSD card and first boot: [IMAGE.md](IMAGE.md).

## 6. Testing without a device

- `ci/test.sh`: gesture engine, vendor-file extractor (synthetic fixtures), theme freshness, staged themes, package checksums, cpio writer, splash renderer.
- `ui/tests/run_tests.sh`: the UI test suite.
- `image/qemu-run.sh` boots the root image under QEMU with a generic arm64 kernel, and
  `devices/am2/tools/qemu-test.sh` exercises the initramfs (splash, watchdog, progress log) the same way.
- `tools/dev/stage-themes.sh` puts every theme, as installed, in `build/themes`; run the UI against it with
  `CAPSTAN_THEMES_DIR=build/themes`.
