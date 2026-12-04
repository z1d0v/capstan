#!/bin/bash
# SPDX-License-Identifier: MIT
# Shallow-clone NXP linux-imx at tag lf-6.18.37-2.1.0 (the NXP 6.18.37 release)
# and apply the 60 Capstan patches in kernel/patches/. Does not build the kernel
# and does not write into this repository.
#
# Usage:
#   kernel/fetch-and-apply.sh <dest-dir>
#
# <dest-dir> must be outside this Capstan repository. From the repo root:
#   kernel/fetch-and-apply.sh ../linux-imx
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
NXP_TAG=lf-6.18.37-2.1.0
NXP_URL=https://github.com/nxp-imx/linux-imx.git

if [ $# -ne 1 ] || [ -z "$1" ]; then
  echo "usage: $0 <dest-dir>" >&2
  exit 2
fi

parent=$(cd "$(dirname -- "$1")" && pwd)
DEST="$parent/$(basename -- "$1")"

case "$DEST" in
  "$REPO"|"$REPO"/*)
    echo "dest must be outside the Capstan repo ($REPO)" >&2
    exit 2
    ;;
esac

verify_dts() {
  local f b
  for f in "$HERE"/dts/*; do
    b=$(basename "$f")
    if ! cmp -s "$f" "$DEST/arch/arm64/boot/dts/freescale/$b"; then
      echo "DTS does not match $b in $DEST" >&2
      return 1
    fi
  done
  return 0
}

apply_patches() {
  git -C "$DEST" am --3way "$HERE"/patches/*.patch
}

if [ -d "$DEST/.git" ]; then
  if ! git -C "$DEST" rev-parse --verify -q "refs/tags/$NXP_TAG^{commit}" >/dev/null; then
    echo "existing repo at $DEST has no tag $NXP_TAG" >&2
    exit 2
  fi
  ahead=$(git -C "$DEST" rev-list --count "$NXP_TAG"..HEAD)
  if [ "$ahead" -eq 0 ]; then
    apply_patches
    verify_dts
    echo "applied 60 patches on $NXP_TAG in $DEST"
    exit 0
  fi
  if verify_dts; then
    echo "patches already applied in $DEST ($ahead commits ahead of $NXP_TAG)"
    exit 0
  fi
  echo "existing repo at $DEST is $ahead commits ahead of $NXP_TAG, and the DTS does not match" >&2
  exit 2
fi

if [ -e "$DEST" ]; then
  echo "dest exists and is not a git repo: $DEST" >&2
  exit 2
fi

git clone --depth 1 --branch "$NXP_TAG" "$NXP_URL" "$DEST"
apply_patches
verify_dts
echo "applied 60 patches on $NXP_TAG in $DEST"
