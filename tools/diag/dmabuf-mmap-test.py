#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Create a dumb buffer on the imx-drm card, export it as a dmabuf, and try to mmap it.
import os
import fcntl
import struct
import mmap
import sys
dev = sys.argv[1] if len(sys.argv) > 1 else "/dev/dri/by-path/platform-display-subsystem-card"
def IOWR(nr, size): return (3 << 30) | (size << 16) | (ord('d') << 8) | nr
fd = os.open(dev, os.O_RDWR | os.O_CLOEXEC)
# drm_mode_create_dumb: u32 height,width,bpp,flags,handle,pitch; u64 size
buf = bytearray(struct.pack("IIIIIIQ", 1280, 720, 32, 0, 0, 0, 0))
fcntl.ioctl(fd, IOWR(0xB2, 32), buf)
h, w, bpp, fl, handle, pitch, size = struct.unpack("IIIIIIQ", buf)
print("dumb handle", handle, "pitch", pitch, "size", size)
# drm_prime_handle: u32 handle, flags; s32 fd
pb = bytearray(struct.pack("IIi", handle, os.O_RDWR | os.O_CLOEXEC, -1))
try:
    fcntl.ioctl(fd, IOWR(0x2D, 12), pb)
except OSError as e:
    print("PRIME export RDWR failed:", e)
    pb = bytearray(struct.pack("IIi", handle, os.O_CLOEXEC, -1))
    fcntl.ioctl(fd, IOWR(0x2D, 12), pb)
dfd = struct.unpack("IIi", pb)[2]
print("dmabuf fd", dfd)
for prot, name in ((mmap.PROT_READ | mmap.PROT_WRITE, "rw"), (mmap.PROT_READ, "ro")):
    try:
        m = mmap.mmap(dfd, size, mmap.MAP_SHARED, prot)
        if "w" in name: m[0:4] = b"\x01\x02\x03\x04"
        print("dmabuf mmap", name, "OK", m[0:4].hex()); m.close()
    except OSError as e:
        print("dmabuf mmap", name, "FAILED:", e)
