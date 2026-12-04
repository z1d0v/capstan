#!/bin/bash
# SPDX-License-Identifier: MIT
# Build the Capstan boot.img (Sony 5.4 kernel + Capstan initramfs) from scratch. Nothing is flashed.
#
#   devices/am2/mkbootimg.sh build            -> $OUT/boot.img (+ ramdisk.cpio, SHA256SUMS)
#   devices/am2/mkbootimg.sh verify REF.img   -> build, then compare with REF entry by entry and prove what differs
#
# Inputs (environment):
#   KERNEL_OUT    kernel build dir from devices/am2/kernel/build-kernel.sh (Image + modules-staging)
#                 default: devices/am2/kernel/work/out
#   FIRMWARE_DIR  dir with dsd_rme_fw.bit from your own device (required; never committed)
#   SPLASH_BIN    aarch64 static capstan-splash (required). Build it with `makepkg` in packages/capstan-splash
#                 (it ends up in src/capstan-splash) or take /usr/bin/capstan-splash from the installed package.
#   OUT           output dir (default: build/boot)
#   DL            download cache (default: build/dl)
#   SOURCE_DATE_EPOCH  mtime for every ramdisk entry (default 0)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
# shellcheck source=devices/am2/boot.env
. "$HERE/boot.env"
# shellcheck source=devices/am2/kernel/kernel.env
. "$HERE/kernel/kernel.env"
KERNEL_OUT=${KERNEL_OUT:-$HERE/kernel/work/out}
OUT=${OUT:-$REPO/build/boot}
DL=${DL:-$REPO/build/dl}
MKCPIO=$REPO/boot/tools/mkcpio.py   # shared (not device-specific)

die() { echo "error: $*" >&2; exit 1; }
check() { echo "$1  $2" | sha256sum -c --quiet - || die "sha256 mismatch: $2"; }

fetch() {
  mkdir -p "$DL"
  local deb=$DL/$BUSYBOX_DEB
  if [[ ! -f $deb ]]; then
    curl -fsSL --retry 3 -o "$deb.part" "$BUSYBOX_URL" || curl -fsSL --retry 3 -o "$deb.part" "$BUSYBOX_URL_SNAPSHOT"
    mv "$deb.part" "$deb"
  fi
  check "$BUSYBOX_DEB_SHA256" "$deb"
  [[ -f $DL/sdma-imx7d.bin ]] || curl -fsSL --retry 3 -o "$DL/sdma-imx7d.bin" "$SDMA_URL"
  check "$SDMA_SHA256" "$DL/sdma-imx7d.bin"
  local f
  for f in mkbootimg.py unpack_bootimg.py; do
    [[ -f $DL/$f ]] || curl -fsSL --retry 3 "$MKBOOTIMG_URL/$f?format=TEXT" | base64 -d > "$DL/$f"
  done
  check "$MKBOOTIMG_SHA256" "$DL/mkbootimg.py"
  check "$UNPACK_BOOTIMG_SHA256" "$DL/unpack_bootimg.py"
}

stage() {
  local st=$1 mods=$KERNEL_OUT/modules-staging/lib/modules/$KREL
  [[ -f $KERNEL_OUT/arch/arm64/boot/Image ]] || die "no kernel Image in $KERNEL_OUT (run devices/am2/kernel/build-kernel.sh)"
  [[ -d $mods ]] || die "no modules in $mods"
  [[ -n ${FIRMWARE_DIR:-} && -f $FIRMWARE_DIR/dsd_rme_fw.bit ]] || die "FIRMWARE_DIR must contain dsd_rme_fw.bit"
  [[ -n ${SPLASH_BIN:-} && -f $SPLASH_BIN ]] || die "SPLASH_BIN must point at an aarch64 capstan-splash"
  python3 - "$SPLASH_BIN" <<'PY' || die "SPLASH_BIN is not a static aarch64 ELF"
import struct, sys
b = open(sys.argv[1], "rb").read()
assert b[:4] == b"\x7fELF" and b[4] == 2 and struct.unpack_from("<H", b, 18)[0] == 183  # ELF64, EM_AARCH64
phoff, = struct.unpack_from("<Q", b, 32); phentsize, phnum = struct.unpack_from("<HH", b, 54)
assert all(struct.unpack_from("<I", b, phoff + i * phentsize)[0] != 3 for i in range(phnum))  # no PT_INTERP
PY
  if ! echo "$DSD_RME_FW_SHA256  $FIRMWARE_DIR/dsd_rme_fw.bit" | sha256sum -c --quiet - 2>/dev/null; then
    echo "note: dsd_rme_fw.bit differs from the 1.09.00 one (fine if your firmware is newer)" >&2
  fi
  rm -rf "$st"
  mkdir -p "$st"/{bin,dev,etc,lib/firmware/imx/sdma,lib/modules,newroot,proc,run,sys,tmp,usr/share/capstan/splash}
  local x; x=$(mktemp -d)
  (cd "$x" && ar p "$DL/$BUSYBOX_DEB" data.tar.xz | tar -xJ ./usr/bin/busybox)
  install -m755 "$x/usr/bin/busybox" "$st/bin/busybox"; rm -rf "$x"
  check "$BUSYBOX_BIN_SHA256" "$st/bin/busybox"
  install -m755 "$SPLASH_BIN" "$st/bin/capstan-splash"
  install -m755 "$HERE/initramfs/wm-fastboot" "$st/bin/wm-fastboot"
  install -m755 "$HERE/initramfs/init" "$st/init"
  install -m644 "$HERE/initramfs/wm-extra-modules" "$HERE/initramfs/wm-modules.load" \
    "$HERE/initramfs/wm-skip-modules" "$st/etc/"
  install -m644 "$FIRMWARE_DIR/dsd_rme_fw.bit" "$st/lib/firmware/dsd_rme_fw.bit"
  install -m644 "$DL/sdma-imx7d.bin" "$st/lib/firmware/imx/sdma/sdma-imx7d.bin"
  cp -r --no-preserve=ownership,timestamps "$mods" "$st/lib/modules/"
  python3 "$REPO/packages/capstan-splash/capstan-splash-pack" modern \
    "$st/usr/share/capstan/splash/fallback-modern.pack" \
    --png "$REPO/packages/capstan-splash/splash-modern.png"
  sh -n "$st/init" || die "init: syntax error"
  chmod -R u=rwX,go=rX "$st/lib" "$st/usr" "$st/etc"
  chmod 755 "$st"/{bin,dev,etc,newroot,proc,run,sys,tmp} "$st"
}

pack() {  # pack STAGE CPIO IMG [--like REF.cpio]
  local st=$1 cpio=$2 img=$3; shift 3
  # shellcheck disable=SC2086
  python3 "$MKCPIO" build "$st" "$cpio" --dev dev/console:c:5:1:644 --dev dev/null:c:1:3:644 \
    --entry-mtime "usr/share/capstan/splash/fallback-modern.pack=$SPLASH_BG_MTIME" "$@" >/dev/null
  # shellcheck disable=SC2086
  lz4 $LZ4_ARGS -f -q "$cpio" "$cpio.lz4"
  python3 "$DL/mkbootimg.py" --header_version "$HEADER_VERSION" --kernel "$KERNEL_OUT/arch/arm64/boot/Image" \
    --ramdisk "$cpio.lz4" --os_version "$OS_VERSION" --os_patch_level "$OS_PATCH_LEVEL" --cmdline "$CMDLINE" -o "$img"
  local sz; sz=$(stat -c %s "$img")
  (( sz < 64 * 1024 * 1024 )) || die "$img is $sz bytes, larger than boot_a (64 MiB)"
}

build() {
  fetch
  mkdir -p "$OUT"
  stage "$OUT/stage"
  pack "$OUT/stage" "$OUT/ramdisk.cpio" "$OUT/boot.img"
  (cd "$OUT" && sha256sum boot.img > SHA256SUMS && cat SHA256SUMS)
  echo "kernel Image: $(sha256sum < "$KERNEL_OUT/arch/arm64/boot/Image" | cut -c1-16)…"
}

verify() {
  local ref=$1 w; w=$OUT/verify
  [[ -f $ref ]] || die "usage: $0 verify REF.img"
  build
  rm -rf "$w"; mkdir -p "$w"
  python3 "$DL/unpack_bootimg.py" --boot_img "$ref" --out "$w/ref" > "$w/ref.info"
  python3 "$DL/unpack_bootimg.py" --boot_img "$OUT/boot.img" --out "$w/new" > "$w/new.info"
  echo "== header"
  diff <(grep -v '^ramdisk size' "$w/ref.info") <(grep -v '^ramdisk size' "$w/new.info") \
    && echo "identical (apart from the ramdisk size)"
  echo "== kernel"
  cmp -s "$w/ref/kernel" "$w/new/kernel" && echo "identical" || echo "DIFFERS (build the kernel with CANON=v8)"
  echo "== ramdisk entries"
  lz4 -dc "$w/ref/ramdisk" > "$w/ref.cpio"
  python3 "$MKCPIO" compare "$w/ref.cpio" "$OUT/ramdisk.cpio" | tee "$w/compare.txt" || true
  # Proof: put the reference's bytes back into exactly the entries reported above and take the host metadata
  # (inode, mtime, nlink, build-fs device) from the reference. If the result is the reference image bit for bit,
  # those entries are the only differences.
  echo "== substitution check"
  cp -a "$OUT/stage" "$w/stage"
  local n
  while read -r n; do
    (cd "$w" && mkdir -p xr && cd xr && cpio -id --quiet "$n" < ../ref.cpio && cp -p "$n" "../stage/$n")
    echo "  using the reference's $n"
  done < <(sed -n 's/^differs: \([^:]*\): .*content.*/\1/p' "$w/compare.txt")
  pack "$w/stage" "$w/proof.cpio" "$w/proof.img" --like "$w/ref.cpio"
  if cmp -s "$w/proof.img" "$ref"; then
    echo "reproduced: $(sha256sum < "$ref" | cut -d' ' -f1) once the entries above use the reference's bytes"
  else
    cmp -s "$w/proof.cpio" "$w/ref.cpio" && echo "ramdisk cpio identical; difference is in lz4 or mkbootimg" \
      || echo "NOT reproduced: the cpio still differs"
    exit 1
  fi
}

case ${1:-build} in
  build) build ;;
  verify) verify "${2:-}" ;;
  fetch) fetch ;;
  *) sed -n '3,18p' "$0"; exit 2 ;;
esac
