#!/bin/sh
# SPDX-License-Identifier: MIT
# Userspace boot test: a generic 5.4 arm64 kernel (e.g. Ubuntu focal linux-image-5.4.0-*-generic) plus the
# Capstan /init as initrd, root=LABEL=AM2ROOT, -snapshot (the image is not changed). It tests systemd and the
# services against kernel 5.4; it cannot test Sony's drivers.
#   QEMU_KERNEL=vmlinuz QEMU_INITRD=rd.cpio.gz IMG=out/capstan.img ./qemu-run.sh
set -eu
cd "$(dirname "$0")"
: "${QEMU_KERNEL:?path to a generic arm64 5.4 kernel}" "${QEMU_INITRD:?initrd (devices/am2/tools/qemu-test.sh makes one)}"
IMG=${IMG:-out/capstan.img}
exec timeout "${T:-900}" qemu-system-aarch64 -M virt -cpu cortex-a53 -smp 4 -m 2048 -nographic -no-reboot -snapshot \
  -kernel "$QEMU_KERNEL" -initrd "$QEMU_INITRD" \
  -append "root=LABEL=AM2ROOT rootfstype=ext4 rootwait init=/usr/lib/systemd/systemd console=ttyAMA0 systemd.show_status=1 panic=-1" \
  -drive "file=$IMG,format=raw,if=virtio" -netdev user,id=n0 -device virtio-net-device,netdev=n0
