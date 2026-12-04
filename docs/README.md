# Capstan documentation

Start with [BUILD.md](BUILD.md) to build everything, [INSTALL.md](../devices/am2/INSTALL.md) to put it on a player, and [ARCHITECTURE.md](ARCHITECTURE.md) for how the parts fit.

| Doc | Covers |
|---|---|
| [BUILD.md](BUILD.md) | Host setup and the full build: kernel, boot.img, packages, image |
| [INSTALL.md](../devices/am2/INSTALL.md) | Unlocking the bootloader, backups, slots, first install, vendor audio files, defaults, updates, no SSH after a reboot, going back to Android |
| [device.md](device.md) | `/usr/share/capstan/device.json`: the per-device description the shared packages read; adding a device is [devices/README.md](../devices/README.md) |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Boot chain, system layout, session, where each piece lives in the tree |
| [KERNEL.md](KERNEL.md) | Building the Sony 5.4 kernel, config fragment, reproducibility |
| [BOOT.md](BOOT.md) | boot.img, the initramfs and its `wm.*` options, flashing and recovery |
| [SPLASH.md](SPLASH.md) | The boot splash program |
| [IMAGE.md](IMAGE.md) | The root filesystem image, the microSD layout and the eMMC root tree |
| [PACKAGES.md](PACKAGES.md) | Every capstan-* package, packaging conventions, the image package lists |
| [SYSTEM.md](SYSTEM.md) | Services, users, logging and system helpers on the device |
| [COMPOSITOR.md](COMPOSITOR.md) | The sway session (default), the Hyprland fallback, switching, and the `capstan-compositor` helper |
| [AUDIO.md](AUDIO.md) | DAC, routing, ALSA/UCM and MPD |
| [RADIO.md](RADIO.md) | Wi-Fi and Bluetooth: the `capstan-sys` verbs, iwd, the Bluetooth UART bring-up, Bluetooth audio design |
| [INPUT.md](INPUT.md) | Buttons, touch gestures and the on-screen keyboard |
| [THEMES.md](THEMES.md) | The theme contract, the built-in themes and how to write one |
| [MUSIC-PARTITION.md](MUSIC-PARTITION.md) | The shared music partition and how Capstan uses it |
| [RECOVERY.md](RECOVERY.md) | Recovery ladder (capstan-fastboot, rescue shell, CAPSTAN_RESCUE card, card rebuild), the eMMC boot image and moving the root to the eMMC |
| [RELEASE-0.7.0.md](RELEASE-0.7.0.md) | What 0.7.0 brings (boot, power, eMMC root, DAC wake, Bluetooth packaging, UI), with measurements |
| [VENDOR-FILES.md](VENDOR-FILES.md) | Sony files you extract from your own device |
| [TRADEMARKS.md](TRADEMARKS.md) | Use of Sony and Walkman names and marks |
| [notes/](notes/) | Dated design notes, kept for history |

The UI has its own docs in [ui/README.md](../ui/README.md) and [ui/INSTALL.md](../ui/INSTALL.md).
