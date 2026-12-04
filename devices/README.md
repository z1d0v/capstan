# devices/

Everything that belongs to one piece of hardware lives here, one directory per device. The rest of the tree
(`packages/`, `ui/`, `image/`, `themes/`, `boot/tools/`) is the shared core and must not assume a device: it
reads `/usr/share/capstan/device.json` ([docs/device.md](../docs/device.md)), with the NW-WM1AM2's values as
fallbacks while the move is in progress.

| Device | Directory | Status |
|---|---|---|
| Sony NW-WM1AM2 (i.MX 8M Plus, `imx8mp-icx1298`) | [am2/](am2/) | runs day to day |

## What a device directory holds

```
devices/<device>/
  README.md                     what the hardware is, how it boots, what works
  INSTALL.md                    unlocking, backups, flashing and the way back to stock
  capstan-device-<device>/      the device package: PKGBUILD, device.json, LICENSE
  kernel/                       kernel recipe: pinned source (kernel.env), build script, config fragments, patches
  initramfs/, mkbootimg.sh, boot.env, tools/   boot image recipe, if the device boots one
```

Only the device package is required. The AM2 builds its own kernel and Android boot.img; another device might use a
mainline kernel package or a different boot flow and keep only what it needs.

## Adding a device (for example devices/signature27/)

1. `devices/signature27/capstan-device-signature27/` with a PKGBUILD like the AM2's (`provides`/`conflicts`
   `capstan-device`) and a `device.json` (schema 1) with its real `dt_compatible`, display, outputs, radios, keys,
   battery and backlight. `tools/dev/updsums.py` and `ci/build-packages.sh` pick it up by its path;
   `tools/dev/check-devices.py` checks it.
2. Its kernel and boot recipe under `devices/signature27/` (for a phone: the bootloader-unlock notes, the kernel,
   and how the image is flashed), and `INSTALL.md`.
3. Leave the shared packages alone unless they still hard-code the AM2: then make them read device.json (keeping
   the AM2 value as the fallback) instead of adding a second hard-coded case.
4. Packages that only make sense on one device (today `capstan-platform`, `capstan-audio`, `capstan-radio`,
   `capstan-effects-am2`, `capstan-kernel-modules`) are still in
   `packages/`; they move under their device as they are next touched. The image (`image/base.packages`) will
   then pick the device's package set.
5. `capstan-sys device` on the new hardware must print `match`; AM2-only verbs are refused there by design.
