#!/bin/bash
# SPDX-License-Identifier: MIT
# qemu smoke test for the Capstan initramfs: a generic arm64 5.4 kernel on the virt machine, the ramdisk staged by
# devices/am2/mkbootimg.sh (build/boot/stage), a vfat AM2FAT disk, and softdog standing in for imx2_wdt. Nothing is flashed.
#
#   QEMU_KERNEL=vmlinuz-5.4.0-216-generic QEMU_KMOD=lib/modules/5.4.0-216-generic IMG=image/out/capstan.img \
#     devices/am2/tools/qemu-test.sh NAME ["<extra cmdline>"] [initial-progress-line] [seconds]
#
# QEMU_KERNEL/QEMU_KMOD: e.g. from Ubuntu focal's linux-image-5.4.0-*-generic and linux-modules-5.4.0-*-generic.
# QEMU_STALL=1 adds a simulated stall after the splash starts (tests the watchdog path).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
NAME=${1:?usage: $0 NAME [extra-cmdline] [progress-line] [seconds]}
EXTRA=${2:-}; PROG0=${3:-}; SECS=${4:-70}
: "${QEMU_KERNEL:?generic arm64 5.4 kernel}" "${QEMU_KMOD:?its modules directory (lib/modules/<krel>)}"
IMG=${IMG:-$REPO/image/out/capstan.img}
STAGE=${STAGE:-$REPO/build/boot/stage}
[ -x "$STAGE/init" ] || { echo "no staged ramdisk at $STAGE (run devices/am2/mkbootimg.sh build)" >&2; exit 1; }
T=$REPO/build/qemu/$NAME
rm -rf "$T"; mkdir -p "$T"
cp -a "$STAGE" "$T/rd"
krel=$(basename "$QEMU_KMOD")
md=$T/rd/lib/modules/$krel
mkdir -p "$md/kernel/drivers/watchdog" "$md/kernel/fs/nls"
cp -p "$QEMU_KMOD/kernel/drivers/watchdog/softdog.ko" "$md/kernel/drivers/watchdog/"
cp -p "$QEMU_KMOD/kernel/fs/nls/nls_iso8859-1.ko" "$md/kernel/fs/nls/"
printf 'kernel/drivers/watchdog/softdog.ko:\nkernel/fs/nls/nls_iso8859-1.ko:\n' >> "$md/modules.dep"
# QEMU ONLY: in stage 1, bring up virtio_blk (AM2FAT disk) and softdog (20 s margin) in place of the i.MX drivers.
QEMU_STALL=${QEMU_STALL:-} python3 - "$T/rd/init" <<'PY'
import os
import sys
p = sys.argv[1]
t = open(p).read()
a = '         cqhci sdhci_esdhc_imx; do load $n; done\n'
assert t.count(a) == 1
t = t.replace(a, a + 'modprobe virtio_blk; modprobe nls_iso8859-1; modprobe softdog soft_margin=20; '
              'log "QEMU: virtio_blk + softdog(20s) loaded"   # QEMU TEST ONLY\n')
if os.environ.get('QEMU_STALL'):
    h = '[ "$SPLASH" = 1 ] && [ -x /bin/capstan-splash ] && log "splash started in background"\n'
    assert t.count(h) == 1
    t = t.replace(h, h + 'log "QEMU: simulated stall"; sleep 600   # QEMU TEST ONLY\n')
open(p, 'w').write(t)
PY
python3 "$REPO/boot/tools/mkcpio.py" build "$T/rd" "$T/rd.cpio" --dev dev/console:c:5:1:644 --dev dev/null:c:1:3:644 >/dev/null
gzip -n -f "$T/rd.cpio"
truncate -s 64M "$T/fat.img"
python3 - "$T/fat.img" <<'PY'
import struct
import sys
with open(sys.argv[1], 'r+b') as f:
    start = 2048
    n = 131072 - start
    f.seek(446)
    f.write(bytes([0, 0, 0, 0, 0x0c, 0, 0, 0]) + struct.pack('<II', start, n))
    f.seek(510)
    f.write(b'\x55\xaa')
PY
F="$T/fat.img@@1M"
mformat -i "$F" -v AM2FAT ::
if [ -n "$PROG0" ]; then
  mmd -i "$F" ::/logs ::/logs/initrd
  printf '%s\n' "$PROG0" > "$T/p0"
  mcopy -i "$F" "$T/p0" ::/logs/initrd/progress
fi
set +e
timeout "$SECS" qemu-system-aarch64 -M virt -cpu cortex-a53 -smp 4 -m 2048 -nographic -no-reboot -nic none \
  -kernel "$QEMU_KERNEL" -initrd "$T/rd.cpio.gz" \
  -append "root=LABEL=AM2ROOT rootfstype=ext4 rootwait init=/usr/lib/systemd/systemd console=ttyAMA0 systemd.show_status=1 panic=-1 printk.devkmsg=on drm_kms_helper.fbdev_emulation=0 wm.nousb loglevel=4 $EXTRA" \
  -drive "file=$IMG,format=raw,if=virtio,snapshot=on" \
  -drive "file=$T/fat.img,format=raw,if=virtio" \
  -device virtio-gpu-pci > "$T/serial.log" 2>&1
echo "qemu rc=$? (124 = still running at timeout = no watchdog reset)" | tee "$T/rc.txt"
set -e
mcopy -s -n -i "$F" ::/logs "$T/fatlogs" 2>/dev/null || true
echo "--- progress: $(cat "$T/fatlogs/initrd/progress" 2>/dev/null)"
echo "--- autoskip: $(cat "$T/fatlogs/initrd/autoskip" 2>/dev/null)"
ls "$T/fatlogs/initrd/" 2>/dev/null || true
