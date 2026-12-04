# Sony NW-WM1AM2 (and NW-WM1ZM2)

| | |
|---|---|
| SoC | NXP i.MX 8M Plus (4× Cortex-A53, Vivante GC7000UL) |
| Board | `icx1298`, device tree `imx8mp-icx1298-*` (Sony's GPL release; compatible `fsl,imx8mp-evk`, model `ICX1298`) |
| Display | 5" 720×1280 ST7703 on DSI-1, cyttsp5 touch |
| Audio | CXD3778GF DAC, 3.5 mm (`se`) and 4.4 mm balanced (`btl`) |
| Radios | QCA9377 Wi-Fi (SDIO) and Bluetooth (UART) |

The device description is [capstan-device-am2/device.json](capstan-device-am2/device.json)
([docs/device.md](../../docs/device.md)).

## What is here

| Path | What it is |
|---|---|
| [capstan-device-am2/](capstan-device-am2/) | The device package: `/usr/share/capstan/device.json` and the splash's Sony/Walkman marks |
| [kernel/](kernel/) | Kernel recipe: Sony's 5.4.233 GPL source pinned in `kernel.env`, `build-kernel.sh`, config fragments, patches, ABI checks ([docs/KERNEL.md](../../docs/KERNEL.md)) |
| [initramfs/](initramfs/) | The initramfs init and its fastboot/module helpers |
| [mkbootimg.sh](mkbootimg.sh), [boot.env](boot.env) | Reproducible Android boot.img (kernel + initramfs + splash) ([docs/BOOT.md](../../docs/BOOT.md)) |
| [tools/qemu-test.sh](tools/qemu-test.sh) | Runs the staged initramfs under qemu |
| [INSTALL.md](INSTALL.md) | Unlocking, backups, slots, flashing and going back to Android |

The cpio writer the boot image uses is shared, in [boot/tools/mkcpio.py](../../boot/tools/mkcpio.py). Kernel work
files go to `devices/am2/kernel/work/` (ignored by git); boot images still go to `build/boot/`.
