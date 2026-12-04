#!/bin/bash
# SPDX-License-Identifier: MIT
# Build the NW-WM1AM2 / WM1ZM2 kernel (Linux 5.4.233) from Sony's published GPL source.
#
# KPROFILE=capstan1 (default): 5.4.233-capstan1, Sony's source + patches/*.patch + config.capstan1.fragment. Every
#   exported-symbol CRC the stock vendor module (wlan.ko) imports is unchanged, so it still loads (with modversions the
#   kernel ignores the release part of vermagic); devices/am2/kernel/abicheck.py proves that for a given build.
# KPROFILE=v8: the boot-v8/v9 kernel: the `Linux version` banner and every modversions CRC match the stock firmware
#   1.09.00 kernel. Only Linux-friendly options are added (see config.fragment).
#
# Usage: build-kernel.sh [fetch|config|image|ext|install|all]   (default: all)
# Environment:
#   KPROFILE   capstan1 (default) | v8, see kernel.env
#   WORK       working dir (default: ./work next to this script)
#   SONY_GPL   an extracted Sony GPL tree (dir that holds vendor/nxp-opensource/kernel_imx); fetched if unset.
#              It is never modified: with KPROFILE=capstan1 the kernel and drivers are copied to $WORK/src-capstan1
#              and patches/*.patch are applied there.
#   TOOLCHAIN  Android clang r383902b dir (with bin/clang); fetched if unset
#   OUT        kernel build dir (default: $WORK/out)
#   JOBS       parallel jobs (default: nproc)
#   CANON      on (default) | v8 | off
#              ThinLTO names promoted locals after a hash of each module, and that hash covers the build directory,
#              so the Image is only byte-reproducible at the same absolute paths. With CANON=on|v8 the build re-runs
#              itself in a private (rootless) mount namespace in which SONY_GPL, OUT and TOOLCHAIN appear at fixed
#              paths (clang's own include directory ends up in the objects too):
#                on   CANON_SRC / CANON_OUT / CANON_TC (default /mnt/capstan/sony-gpl, /mnt/capstan/kbuild and
#                     /mnt/capstan/clang-r383902b)
#                v8   the paths boot-v8's kernel was built at (V8_CANON_* in kernel.env); this reproduces
#                     EXPECTED_IMAGE_SHA256. Needs the top directory of those paths to exist (it is covered by an
#                     empty tmpfs inside the namespace, so its contents don't matter and are not touched).
#              CANON=off builds in place.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=devices/am2/kernel/kernel.env
. "$HERE/kernel.env"
WORK=${WORK:-$HERE/work}
OUT=${OUT:-$WORK/out}
JOBS=${JOBS:-$(nproc)}
step=${1:-all}

# KPATCHES=yes: copy the kernel + Sony drivers to $WORK/src-$KPROFILE and apply patches/*.patch (in order) there.
# The copy is redone whenever the patch set changes (stamp = sha256 of the source path and every patch).
prepare_src() {
  [[ $KPATCHES == yes && -z ${CAPSTAN_IN_NS:-} ]] || return 0
  local dst=$WORK/src-$KPROFILE p stamp
  stamp=$( { readlink -f "$SONY_GPL"; cat "$HERE"/patches/*.patch; } | sha256sum | cut -d' ' -f1)
  if [[ ! -f $dst/.capstan-patches || $(cat "$dst/.capstan-patches") != "$stamp" ]]; then
    rm -rf "$dst"; mkdir -p "$dst/vendor/nxp-opensource" "$dst/vendor/sony"
    cp -a "$(readlink -f "$SONY_GPL/vendor/nxp-opensource/kernel_imx")" "$dst/vendor/nxp-opensource/kernel_imx"
    cp -a "$(readlink -f "$SONY_GPL/vendor/sony/drivers")" "$dst/vendor/sony/drivers"
    for p in "$HERE"/patches/*.patch; do
      echo "patch: $(basename "$p")"
      patch -p1 -N -s --no-backup-if-mismatch -d "$dst/vendor/nxp-opensource/kernel_imx" < "$p"
    done
    echo "$stamp" > "$dst/.capstan-patches"
  fi
  SONY_GPL=$dst
  export SONY_GPL
}

fetch() {
  mkdir -p "$WORK/dl"
  if [[ -z ${SONY_GPL:-} ]]; then
    local tgz=$WORK/dl/sony-gpl-$SONY_GPL_RELEASE.tar.gz
    [[ -f $tgz ]] || curl -fL --retry 3 -o "$tgz.part" "$SONY_GPL_URL" && { [[ -f $tgz ]] || mv "$tgz.part" "$tgz"; }
    echo "$SONY_GPL_SHA256  $tgz" | sha256sum -c -
    SONY_GPL=$WORK/sony-gpl
    if [[ ! -d $SONY_GPL/vendor/nxp-opensource/kernel_imx ]]; then
      mkdir -p "$SONY_GPL"
      # The Sony bundle is a tarball of tarballs; extract_sony_gpl.sh unpacks just the kernel and the Sony drivers.
      "$HERE/extract-sony-gpl.sh" "$tgz" "$SONY_GPL"
    fi
  fi
  if [[ -z ${TOOLCHAIN:-} ]]; then
    TOOLCHAIN=$WORK/clang-$CLANG_REV
    if [[ ! -x $TOOLCHAIN/bin/clang ]]; then
      mkdir -p "$TOOLCHAIN"
      curl -fL --retry 3 "$CLANG_URL" | tar -xz -C "$TOOLCHAIN"
    fi
  fi
  "$TOOLCHAIN/bin/clang" --version | head -1 | grep -q "$CLANG_VERSION_MATCH" \
    || { echo "unexpected clang: $("$TOOLCHAIN/bin/clang" --version | head -1)" >&2; exit 1; }
  export SONY_GPL TOOLCHAIN
}

setup() {
  KSRC=$(readlink -f "$SONY_GPL/vendor/nxp-opensource/kernel_imx")
  DRV=$(readlink -f "$SONY_GPL/vendor/sony/drivers")
  export PATH=$TOOLCHAIN/bin:$PATH
  export KBUILD_BUILD_USER KBUILD_BUILD_HOST KBUILD_BUILD_VERSION KBUILD_BUILD_TIMESTAMP KCFLAGS
  M=(make -C "$KSRC" O="$OUT" -j"$JOBS" ARCH=arm64 LLVM=1 CC=clang LD=ld.lld HOSTCC=gcc HOSTCXX=g++
     CLANG_TRIPLE=aarch64-linux-gnu- CROSS_COMPILE=aarch64-linux-gnu- CROSS_COMPILE_COMPAT=arm-linux-gnueabi-
     LOCALVERSION="$LOCALVERSION")
  mkdir -p "$OUT"
}

config() {
  "${M[@]}" "$DEFCONFIG"
  local args=() opt val frag
  for frag in $KFRAGMENTS; do
    while read -r opt val; do
      [[ -z $opt || $opt == \#* ]] && continue
      case $val in y) args+=(-e "$opt");; m) args+=(-m "$opt");; n) args+=(-d "$opt");; esac
    done < "$HERE/$frag"
  done
  "$KSRC/scripts/config" --file "$OUT/.config" "${args[@]}"
  "${M[@]}" olddefconfig
  # Every fragment line must have survived olddefconfig (a dependency can silently drop an option).
  for frag in $KFRAGMENTS; do
    while read -r opt val; do
      [[ -z $opt || $opt == \#* ]] && continue
      case $val in
        y|m) grep -qx "CONFIG_$opt=$val" "$OUT/.config" || { echo "config: CONFIG_$opt is not $val" >&2; exit 1; } ;;
        n) ! grep -q "^CONFIG_$opt=[ym]" "$OUT/.config" || { echo "config: CONFIG_$opt is still set" >&2; exit 1; } ;;
      esac
    done < "$HERE/$frag"
  done
  local rel; rel=$("${M[@]}" -s kernelrelease)
  [[ $rel == "$KREL" ]] || { echo "config: kernelrelease is $rel, expected $KREL" >&2; exit 1; }
}

image() {
  "${M[@]}" DTB_FILE_NAME="$DTB_NAME" Image dtbs
  "${M[@]}" -k modules || echo "WARN: some in-tree modules failed to build (-k); see the log" >&2
}

ext() {
  local d
  for d in $SONY_EXT_DRIVERS; do
    rm -rf "$OUT/ext/$d"; mkdir -p "$OUT/ext/$d"; cp -a "$DRV/$d/." "$OUT/ext/$d/"
    "${M[@]}" M="$OUT/ext/$d" modules
  done
}

# Install stripped modules (in-tree + Sony) into $OUT/modules-staging and run depmod.
install_modules() {
  local st=$OUT/modules-staging d
  rm -rf "$st"; mkdir -p "$st"
  "${M[@]}" INSTALL_MOD_PATH="$st" INSTALL_MOD_STRIP=1 DEPMOD=/sbin/depmod modules_install >/dev/null
  for d in $SONY_EXT_DRIVERS; do
    [[ -d $OUT/ext/$d ]] && "${M[@]}" M="$OUT/ext/$d" INSTALL_MOD_PATH="$st" INSTALL_MOD_STRIP=1 DEPMOD=/sbin/depmod modules_install >/dev/null
  done
  rm -f "$st/lib/modules/$KREL/build" "$st/lib/modules/$KREL/source"
  /sbin/depmod -b "$st" "$KREL"
  echo "modules: $(find "$st" -name '*.ko' | wc -l) installed in $st"
}

report() {
  local banner
  banner=$(grep -a -o -m1 "Linux version 5[^%]*UTC 20[0-9][0-9]" "$OUT/arch/arm64/boot/Image" | head -1)
  echo "banner: $banner"
  [[ $banner == "$EXPECTED_BANNER" ]] && echo "banner matches $KPROFILE" || echo "WARNING: banner differs from $KPROFILE" >&2
  local sha
  sha=$(sha256sum < "$OUT/arch/arm64/boot/Image" | cut -d' ' -f1)
  echo "Image sha256: $sha"
  if [[ $sha == "$EXPECTED_IMAGE_SHA256" ]]; then
    echo "Image is byte-identical to the pinned $KPROFILE kernel"
  elif [[ $KPROFILE == v8 && ${CANON:-on} != v8 ]]; then
    echo "(boot-v8's exact bytes need CANON=v8; at other paths only ThinLTO symbol suffixes differ)"
  elif [[ $KPROFILE == capstan1 && ${CANON:-on} != on ]]; then
    echo "(the pinned capstan1 Image needs the default CANON=on; at other paths only ThinLTO symbol suffixes differ)"
  else
    echo "WARNING: Image differs from the pinned $KPROFILE kernel ($EXPECTED_IMAGE_SHA256)" >&2
  fi
}

# Re-run inside a private mount namespace so the build sees fixed paths (see CANON above).
canonical() {
  [[ ${CANON:-on} == off || -n ${CAPSTAN_IN_NS:-} ]] && return 0
  if [[ ${CANON:-on} == v8 ]]; then
    [[ $KPROFILE == v8 ]] || { echo "CANON=v8 needs KPROFILE=v8" >&2; exit 2; }
    CANON_SRC=$V8_CANON_SRC CANON_OUT=$V8_CANON_OUT CANON_TC=$V8_CANON_TC
  fi
  CANON_SRC=${CANON_SRC:-/mnt/capstan/sony-gpl}
  CANON_OUT=${CANON_OUT:-/mnt/capstan/kbuild}
  CANON_TC=${CANON_TC:-/mnt/capstan/clang-$CLANG_REV}
  mkdir -p "$OUT"
  local st rc=0
  # Staging mount points outside the directories the tmpfs will cover. They stay empty on the host.
  st=$(mktemp -d /dev/shm/capstan-kbuild.XXXXXX)
  mkdir "$st/src" "$st/out" "$st/tc" "$st/here"
  unshare -rm bash -euo pipefail -c '
    st=$1 src=$2 out=$3 tc=$4 here=$5 csrc=$6 cout=$7 ctc=$8 step=$9
    mount --bind "$src" "$st/src"; mount --bind "$out" "$st/out"
    mount --bind "$tc" "$st/tc"; mount --bind "$here" "$st/here"
    for top in $(printf "%s\n%s\n%s\n" "$csrc" "$cout" "$ctc" | cut -d/ -f2 | sort -u); do mount -t tmpfs tmpfs "/$top"; done
    mkdir -p "$csrc" "$cout" "$ctc"
    mount --bind "$st/src" "$csrc"; mount --bind "$st/out" "$cout"; mount --bind "$st/tc" "$ctc"
    CAPSTAN_IN_NS=1 SONY_GPL=$csrc OUT=$cout TOOLCHAIN=$ctc exec "$st/here/build-kernel.sh" "$step"' \
    _ "$st" "$(readlink -f "$SONY_GPL")" "$(readlink -f "$OUT")" "$(readlink -f "$TOOLCHAIN")" "$HERE" \
    "$CANON_SRC" "$CANON_OUT" "$CANON_TC" "$step" || rc=$?
  rm -rf "$st"
  exit "$rc"
}

fetch; prepare_src; canonical; setup
case $step in
  fetch) ;;
  config) config ;;
  image) image ;;
  ext) ext ;;
  install) install_modules ;;
  all) config; image; ext; install_modules; report ;;
  *) echo "usage: $0 [fetch|config|image|ext|install|all]" >&2; exit 2 ;;
esac
