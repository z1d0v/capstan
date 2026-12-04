#!/bin/bash
# SPDX-License-Identifier: MIT
# Build the Capstan microSD image from ./root (build-image.sh image). Loop devices on a FILE, never real media.
# MBR, disk id 0x414d3201:  p1 FAT32 256 MiB LABEL=AM2FAT (logs, readable on any computer)
#                           p2 ext4 rest LABEL=AM2ROOT (grown on first boot)
# The labels are what the boot.img command line and the initramfs look for; keep them.
# CAPSTAN_ROOT_TARGET=emmc (default): also out/capstan-root-emmc.tar.zst, the same root with PARTLABEL=userdata as /
# in /etc/fstab (numeric owners, xattrs, ACLs), for the internal eMMC userdata partition (docs/RECOVERY.md).
set -euo pipefail
cd "$(dirname "$0")"
IMG=${IMG:-out/capstan.img}; SIZE=${SIZE:-12G}
ROOT_TARGET=${CAPSTAN_ROOT_TARGET:-emmc}
case "$ROOT_TARGET" in emmc|sd) ;; *) echo "CAPSTAN_ROOT_TARGET must be emmc or sd, not $ROOT_TARGET" >&2; exit 1;; esac
EMMC_TAR=out/capstan-root-emmc.tar
mkdir -p out mnt; rm -f "$IMG" "$IMG.zst" "$EMMC_TAR" "$EMMC_TAR.zst" out/MANIFEST
truncate -s "$SIZE" "$IMG"
sfdisk -q "$IMG" <<P
label: dos
label-id: 0x414d3201
unit: sectors
2048,524288,c,*
526336,,83
P
# one loop device per partition, by byte offset (the box container has no partition nodes)
L1=$(losetup -f --show -o $((2048*512)) --sizelimit $((524288*512)) "$IMG")
L2=$(losetup -f --show -o $((526336*512)) "$IMG")
trap 'umount mnt 2>/dev/null || true; losetup -d "$L1" "$L2" 2>/dev/null || true' EXIT
for l in $L1 $L2; do case "$l" in /dev/loop*) ;; *) echo "not a loop device: $l"; exit 1;; esac; done
mkfs.vfat -F 32 -n AM2FAT -i 414d3201 "$L1" >/dev/null
# ext4 kept compatible with kernel 5.4: no orphan_file (5.15+); metadata_csum(_seed) is fine on 5.4
mkfs.ext4 -q -L AM2ROOT -U 5f3a2d10-4d32-4a4d-9a1e-414d32000002 -m 1 -O ^orphan_file -E lazy_itable_init=0,lazy_journal_init=0 "$L2"
mount "$L2" mnt
rsync -aHAX --numeric-ids root/ mnt/
# The extracted ALARM tree can leave /, /etc, /etc/ssh and /usr owned by uid 1000.
# Force those paths back to root before packing (does not recurse).
chown 0:0 mnt mnt/etc mnt/etc/ssh mnt/usr
if [ "$ROOT_TARGET" = emmc ]; then
  # The eMMC root: the same tree, only / in /etc/fstab differs (the card keeps LABEL=AM2ROOT and stays bootable).
  sed -E 's|^LABEL=AM2ROOT([[:space:]]+/[[:space:]])|PARTLABEL=userdata\1|' mnt/etc/fstab > out/fstab.emmc
  grep -q '^PARTLABEL=userdata[[:space:]]\+/[[:space:]]' out/fstab.emmc || { echo "eMMC fstab: no / line to switch" >&2; exit 1; }
  install -d out/emmc-etc/etc && install -m644 out/fstab.emmc out/emmc-etc/etc/fstab
  tar -C mnt --numeric-owner --xattrs --xattrs-include='*' --acls --exclude=./etc/fstab --exclude=./lost+found -cpf "$EMMC_TAR" .
  tar -C out/emmc-etc --numeric-owner --owner=0 --group=0 -rpf "$EMMC_TAR" ./etc/fstab
  rm -rf out/emmc-etc out/fstab.emmc
fi
sync; umount mnt
cat > out/README.txt <<R
Capstan card. This small FAT partition is readable on any computer.
logs/ : journal + dmesg + audio/display state, written ~90 s after each boot and every 10 min.
The Linux root is the second partition (ext4, label AM2ROOT). macOS and Windows cannot read it;
that is normal. Never let them "Initialize" or format it.
R
if [ "${CAPSTAN_MUSIC_PARTITION:-0}" = 1 ]; then
  cat >> out/README.txt <<R
Music : the third partition (label AM2MUSIC, created on first boot) holds your music library
        at /home/<user>/Music/Library (${CAPSTAN_MUSIC_FS:-exfat}). Copy tracks into Library/.
R
fi
MTOOLS_SKIP_CHECK=1 mmd -i "$L1" ::/logs; MTOOLS_SKIP_CHECK=1 mcopy -i "$L1" out/README.txt ::/README.txt; rm out/README.txt
e2fsck -fn "$L2" >/dev/null && echo "e2fsck clean"
fsck.vfat -n "$L1" >/dev/null && echo "fsck.vfat clean"
losetup -d "$L1" "$L2"; trap - EXIT
zstd -q -T0 -10 -k "$IMG" -o "$IMG.zst"
install -m644 MANIFEST out/MANIFEST
sums=("$(basename "$IMG")" "$(basename "$IMG").zst" MANIFEST)
if [ "$ROOT_TARGET" = emmc ]; then
  zstd -q -T0 -10 --rm "$EMMC_TAR" -o "$EMMC_TAR.zst"
  sums+=("$(basename "$EMMC_TAR").zst")
fi
(cd out && sha256sum "${sums[@]}" > SHA256SUMS)
sfdisk -d "$IMG"; ls -lsh out; cat out/SHA256SUMS
