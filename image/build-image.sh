#!/bin/bash
# SPDX-License-Identifier: MIT
# Build the Capstan microSD image on an x86_64 or aarch64 Linux host. Box/CI only: loop devices on a FILE,
# never real media. Needs root (or sudo), bsdtar, qemu-user-static with binfmt (on x86_64), rsync,
# sfdisk, mkfs.vfat, mkfs.ext4 (e2fsprogs >= 1.47), mtools, zstd.
#
#   sudo ./build-image.sh [fetch|root|packages|setup|image|all]   (default: all)
#
# Steps:
#   fetch     download the Arch Linux ARM tarball (md5 checked) into dl/
#   root      unpack it into root/
#   packages  chroot-packages.sh: base packages, the [capstan] repo, pins
#   setup     modules + firmware, then setup-in-chroot.sh (user, locale, fstab, presets)
#   image     mkimage.sh: partition, format and fill out/capstan.img (+ .zst, SHA256SUMS, MANIFEST); with
#             CAPSTAN_ROOT_TARGET=emmc (default) also out/capstan-root-emmc.tar.zst for the eMMC userdata root
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
# shellcheck source=/dev/null
[ -f local.env ] && . ./local.env
# shellcheck source=config.env
. ./config.env
export ALARM_MIRROR CAPSTAN_USER CAPSTAN_HOSTNAME CAPSTAN_TIMEZONE CAPSTAN_LOCALE CAPSTAN_EXTRA_LOCALES CAPSTAN_KEYMAP CAPSTAN_THEME CAPSTAN_MUSIC_PARTITION CAPSTAN_ROOT_MAX_GIB CAPSTAN_MUSIC_FS CAPSTAN_ROOT_TARGET KREL IMG SIZE

step_fetch() {
  mkdir -p dl
  local tb=dl/${ALARM_URL##*/}
  [ -f "$tb" ] || curl -fL --retry 3 -o "$tb" "$ALARM_URL"
  curl -fsSL -o "$tb.md5" "$ALARM_URL.md5"
  (cd dl && md5sum -c "${tb##*/}.md5")
}

step_root() {
  [ ! -e root ] || { echo "root/ exists; remove it first" >&2; exit 1; }
  mkdir root
  bsdtar -xpf "dl/${ALARM_URL##*/}" -C root
  # Kernel 5.4 has no Landlock: pacman's sandbox must stay off, on the box and on the device.
  sed -i '/^\[options\]/a DisableSandbox' root/etc/pacman.conf
  sed -i 's/^CheckSpace/#CheckSpace/' root/etc/pacman.conf
  [ -z "$ALARM_MIRROR" ] || printf 'Server = %s\n' "$ALARM_MIRROR" > root/etc/pacman.d/mirrorlist
}

step_packages() {
  [ -d "$CAPSTAN_REPO_DIR" ] || { echo "no [capstan] repo at $CAPSTAN_REPO_DIR (run ci/build-packages.sh)" >&2; exit 1; }
  install -d root/capstan-build/repo
  cp -a "$CAPSTAN_REPO_DIR"/. root/capstan-build/repo/
  install -m644 base.packages optional.packages root/capstan-build/
  install -m755 chroot-packages.sh root/capstan-build/
  ./chroot.sh root /capstan-build/chroot-packages.sh
  rm -rf root/capstan-build
}

read_password() {
  if [ -n "$CAPSTAN_PASSWORD_FILE" ]; then
    head -n1 "$CAPSTAN_PASSWORD_FILE"
  else
    local a b
    read -rsp "Password for $CAPSTAN_USER: " a </dev/tty; echo >&2
    read -rsp "Again: " b </dev/tty; echo >&2
    [ "$a" = "$b" ] && [ -n "$a" ] || { echo "passwords differ or are empty" >&2; exit 1; }
    printf '%s\n' "$a"
  fi
}

step_setup() {
  [ -d "$MODULES_DIR/lib/modules/$KREL" ] || { echo "no modules for $KREL in $MODULES_DIR" >&2; exit 1; }
  rsync -a "$MODULES_DIR/lib/modules/$KREL" root/usr/lib/modules/
  if [ -n "$FIRMWARE_DIR" ]; then
    rsync -a "$FIRMWARE_DIR"/ root/usr/lib/firmware/
  else
    echo "FIRMWARE_DIR not set: image has no vendor firmware (fine for qemu, no Wi-Fi/BT/DSD on the device)" >&2
  fi
  install -Dm644 files/os-release root/usr/lib/os-release
  install -Dm644 files/issue root/etc/issue
  install -Dm644 files/10-capstan-sshd.conf root/etc/ssh/sshd_config.d/10-capstan.conf
  # The user's MPD config (outputs: bitperfect/dsp from capstan-audio, bluetooth from capstan-bluealsa); useradd -m copies it.
  install -Dm644 files/mpd-user.conf root/etc/skel/.config/mpd/mpd.conf
  install -d root/etc/skel/.config/mpd/playlists root/etc/skel/.local/share/mpd
  install -m755 setup-in-chroot.sh root/setup-in-chroot.sh
  # The password goes through a root-only file inside the image root and is removed by setup-in-chroot.sh.
  ( umask 077; printf '%s:%s\n' "$CAPSTAN_USER" "$(read_password)" > root/root/.capstan-chpasswd )
  ./chroot.sh root /usr/bin/env CAPSTAN_USER="$CAPSTAN_USER" CAPSTAN_HOSTNAME="$CAPSTAN_HOSTNAME" \
    CAPSTAN_TIMEZONE="$CAPSTAN_TIMEZONE" CAPSTAN_LOCALE="$CAPSTAN_LOCALE" CAPSTAN_EXTRA_LOCALES="$CAPSTAN_EXTRA_LOCALES" \
    CAPSTAN_KEYMAP="$CAPSTAN_KEYMAP" CAPSTAN_THEME="$CAPSTAN_THEME" \
    CAPSTAN_MUSIC_PARTITION="$CAPSTAN_MUSIC_PARTITION" CAPSTAN_ROOT_MAX_GIB="$CAPSTAN_ROOT_MAX_GIB" CAPSTAN_MUSIC_FS="$CAPSTAN_MUSIC_FS" \
    KREL="$KREL" /setup-in-chroot.sh
  rm -f root/setup-in-chroot.sh root/root/.capstan-chpasswd
}

step_image() { ./mkimage.sh; }

case "${1:-all}" in
  fetch|root|packages|setup|image) "step_$1" ;;
  all) step_fetch; step_root; step_packages; step_setup; step_image ;;
  *) sed -n '3,16p' "$0"; exit 2 ;;
esac
