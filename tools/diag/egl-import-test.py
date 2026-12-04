#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Import an imx-drm dumb-buffer dmabuf into Mesa EGL (GBM platform), like Hyprland does.
import os
import fcntl
import struct
import ctypes as C
dev = "/dev/dri/by-path/platform-display-subsystem-card"
def IOWR(nr, size): return (3 << 30) | (size << 16) | (ord('d') << 8) | nr
fd = os.open(dev, os.O_RDWR | os.O_CLOEXEC)
W, H = 720, 1280
b = bytearray(struct.pack("IIIIIIQ", H, W, 32, 0, 0, 0, 0)); fcntl.ioctl(fd, IOWR(0xB2, 32), b)
_, _, _, _, handle, pitch, size = struct.unpack("IIIIIIQ", b)
pb = bytearray(struct.pack("IIi", handle, os.O_RDWR | os.O_CLOEXEC, -1)); fcntl.ioctl(fd, IOWR(0x2D, 12), pb)
dfd = struct.unpack("IIi", pb)[2]
gbm = C.CDLL("libgbm.so.1"); egl = C.CDLL("libEGL.so.1")
gbm.gbm_create_device.restype = C.c_void_p
gdev = gbm.gbm_create_device(fd)
egl.eglGetProcAddress.restype = C.c_void_p
egl.eglGetPlatformDisplay.restype = C.c_void_p
egl.eglGetPlatformDisplay.argtypes = [C.c_uint, C.c_void_p, C.c_void_p]
dpy = egl.eglGetPlatformDisplay(0x31D7, C.c_void_p(gdev), None)  # EGL_PLATFORM_GBM_KHR
egl.eglInitialize.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p]
print("eglInitialize", egl.eglInitialize(dpy, None, None), hex(egl.eglGetError()))
egl.eglQueryString.restype = C.c_char_p; egl.eglQueryString.argtypes = [C.c_void_p, C.c_int]
ext = egl.eglQueryString(dpy, 0x3055).decode()
print("dma_buf_import:", "EGL_EXT_image_dma_buf_import" in ext, "modifiers:", "EGL_EXT_image_dma_buf_import_modifiers" in ext)
egl.eglBindAPI(0x30A0)  # GLES
cfgless = None
ctx_attr = (C.c_int * 3)(0x3098, 3, 0x3038)
egl.eglCreateContext.restype = C.c_void_p; egl.eglCreateContext.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]
ctx = egl.eglCreateContext(dpy, None, None, ctx_attr)
egl.eglMakeCurrent.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]
print("context", bool(ctx), "makecurrent", egl.eglMakeCurrent(dpy, None, None, ctx), hex(egl.eglGetError()))
cre = C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_void_p, C.c_uint, C.c_void_p, C.c_void_p)(egl.eglGetProcAddress(b"eglCreateImageKHR"))
XR24 = 0x34325258
for label, extra in (("no modifier", []), ("linear modifier", [0x3443, 0, 0x3444, 0])):
    a = [0x3057, W, 0x3056, H, 0x3271, XR24, 0x3272, dfd, 0x3273, 0, 0x3274, pitch] + extra + [0x3038]
    arr = (C.c_int * len(a))(*a)
    img = cre(dpy, None, 0x3270, None, arr)  # EGL_LINUX_DMA_BUF_EXT
    print(label, "-> image", bool(img), hex(egl.eglGetError()))
# Same import, but with a GBM buffer (what aquamarine's swapchain uses by default).
gbm.gbm_bo_create.restype = C.c_void_p; gbm.gbm_bo_create.argtypes = [C.c_void_p, C.c_uint, C.c_uint, C.c_uint, C.c_uint]
for flags, name in ((1 | 4, "SCANOUT|RENDERING"), (4, "RENDERING"), (1, "SCANOUT"), (1 | 4 | 16, "SCANOUT|RENDERING|LINEAR")):
    bo = gbm.gbm_bo_create(C.c_void_p(gdev), W, H, XR24, flags)
    if not bo: print("gbm", name, "-> bo create FAILED"); continue
    gbm.gbm_bo_get_fd.argtypes = [C.c_void_p]; gbm.gbm_bo_get_stride.argtypes = [C.c_void_p]
    gbm.gbm_bo_get_modifier.argtypes = [C.c_void_p]; gbm.gbm_bo_get_modifier.restype = C.c_uint64
    bfd = gbm.gbm_bo_get_fd(C.c_void_p(bo)); st = gbm.gbm_bo_get_stride(C.c_void_p(bo)); mod = gbm.gbm_bo_get_modifier(C.c_void_p(bo))
    a = [0x3057, W, 0x3056, H, 0x3271, XR24, 0x3272, bfd, 0x3273, 0, 0x3274, st, 0x3038]
    img = cre(dpy, None, 0x3270, None, (C.c_int * len(a))(*a)) if bfd >= 0 else None
    print("gbm", name, "fd", bfd, "stride", st, "mod", hex(mod), "-> image", bool(img), hex(egl.eglGetError()))
