#!/bin/bash
# SPDX-License-Identifier: MIT
# Extract only what the kernel build needs from Sony's gpl_source.tar.gz: the NXP kernel tree and Sony's drivers.
# Usage: extract-sony-gpl.sh <gpl_source.tar.gz> <dest-dir>
set -euo pipefail
tgz=$1 dest=$2
mkdir -p "$dest"
tar -xzf "$tgz" -C "$dest" ./vendor/nxp-opensource/kernel_imx ./vendor/sony
test -f "$dest/vendor/nxp-opensource/kernel_imx/Makefile"
echo "extracted kernel_imx and vendor/sony into $dest"
