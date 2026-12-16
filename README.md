# Capstan

[![Lint](https://github.com/z1d0v/capstan/actions/workflows/lint.yml/badge.svg)](https://github.com/z1d0v/capstan/actions/workflows/lint.yml)
[![Test](https://github.com/z1d0v/capstan/actions/workflows/test.yml/badge.svg)](https://github.com/z1d0v/capstan/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release: 0.9.2](https://img.shields.io/badge/version-0.9.2-c5a059.svg)](VERSION)

**Drive your own device.** A fast, bloat-free Arch Linux ARM operating system
for the **Sony Walkman NW-WM1AM2** and **NW-WM1ZM2** digital audio players.
Capstan replaces Android 11 with a dedicated, local-library music OS — no
Google Play Services, no telemetry, and no background clutter — while keeping
every piece of the Walkman's audiophile hardware working at full potential.

<p align="center">
  <img src="docs/assets/modern-player.png" alt="Modern theme — Player" width="220" />
  &nbsp;&nbsp;
  <img src="docs/assets/modern-spectrum.png" alt="Modern theme — Spectrum analyzer" width="220" />
  &nbsp;&nbsp;
  <img src="docs/assets/washi-spectrum.png" alt="Washi theme — Ink-stroke spectrum analyzer" width="220" />
</p>

## Why Capstan vs. Stock Android?

The NW-WM1AM2 and NW-WM1ZM2 pair a flagship **CXD3778GF S-Master HX** DAC with
a modest quad-core Cortex-A53 / 4 GB RAM SoC that feels heavy under modern
Android. Capstan strips away the phone OS so the player feels like a dedicated
hardware DAP:

| Area | Capstan (`v0.9.2`) | Stock Android 11 |
| --- | --- | --- |
| **Cold boot** | **~11 seconds** straight into the music player | ~45–60 seconds (Android + media scan) |
| **Responsiveness** | Smooth **~60 fps** touch UI, zero Play Services or indexing stutters, logs in RAM | Heavy RAM/CPU overhead, periodic background sluggishness |
| **Audio & DSP** | Direct bit-perfect ALSA to S-Master HX + **16-band Parametric EQ** (AutoEQ import), **BS2B crossfeed**, 10-band EQ, ReplayGain, phase linearizer, normalizer, plus owner-extracted **Vinyl** & **DSEE Ultimate** | Stock Walkman DSP only (no Parametric EQ, no crossfeed, no AutoEQ import) |
| **USB DAC mode** | **Asynchronous bit-perfect** up to **384 kHz PCM** & **DoP DSD64/DSD128** (plus optional PEQ/crossfeed on USB input) | Standard USB DAC mode |
| **Battery & sleep** | Full hardware parity: **Cortex-M7 `deep` sleep** (A53 power-gated between ~24 s refills), automatic **400 MT/s DDR** scaling, **full-off DAC standby**, hardware Wi-Fi power-cut, **Direct DC** desk mode, Battery Care, live mA telemetry — with **zero Android wakelocks** | Cortex-M7 playback & DDR scaling, but Android background services & wakelocks drain standby |
| **Quiet / Studio mode** | Locks CPU clock steady (`1.2 GHz`) and pins audio IRQs to a dedicated core | Not configurable |
| **Safety & rollback** | Installs to **slot A**; **stock Android stays untouched on slot B** | Single OS |

### Honest trade-offs
- **Local library first:** Capstan is built for your local FLAC/WAV/DSD/MP3/AAC library on internal storage and microSD. There are no Android apps or built-in streaming services (you can still feed streaming audio from a phone or PC over Bluetooth or asynchronous USB DAC, or reboot to slot B for stock Android).
- **Manual install:** Requires unlocking the bootloader and flashing via `fastboot` (no one-click installer yet).

## Features

- **Bit-perfect DAC, DSD & Async USB DAC:** Direct ALSA routing to the CXD3778GF on 3.5 mm single-ended and 4.4 mm balanced outputs, with startup volume capping, unplug-to-pause protection, native DSD on balanced output, and an asynchronous bit-perfect USB DAC supporting up to 384 kHz PCM and DoP DSD64/DSD128.
- **Cortex-M7 Low-Power Audio & Deep Sleep:** Screen-off stereo PCM playback offloads to the i.MX8MP Cortex-M7 coprocessor with automatic `400 MT/s` DDR (`FSP1`) scaling and full Cortex-A53 `deep` sleep between 32-second ring refills, plus pop-free full-off CXD3778GF power-down in idle standby.
- **Modular DSP pipeline:** Optional `capstan-dsp` chain with 10-band EQ, 16-band parametric EQ (AutoEQ / EqualizerAPO `.txt` import), Bauer/BS2B headphone crossfeed, DC phase linearizer, dynamic normalizer, ReplayGain, and a `-1 dBFS` limiter — plus owner-extracted vendor wrappers (Vinyl Processor and DSEE Ultimate via `capstan-effects-am2`). Completely bypassed when off so untouched PCM stays bit-perfect.
- **Fast Wayland UI:** `sway` 1.12 with wlroots pixman at ~60 fps on the 720×1280 portrait panel (Hyprland optional), full hardware button support, edge gestures, six themes with matching boot splashes, live spectrum visualizers, and offline artist/album notes.
- **Power & wireless:** Battery Care (4.208 V cap), opt-in Direct DC desktop mode, real coulomb-counter drain telemetry (`capstan-sys battery drain`), BlueALSA A2DP source (LDAC, aptX HD, aptX, AAC, SBC) with per-device AVRCP volume memory, and `iwd` Wi-Fi with automatic idle chip power-off.
- **Reproducible builds & clean IP boundary:** Modern Linux `6.18` patch series (67 patches), Arch `PKGBUILD`s, and rootfs builders. Zero proprietary firmware or vendor trademarks are shipped; `capstan-firmware-extract` extracts required blobs from your own device.

## Repository Layout

| Path | Description |
| --- | --- |
| [packages/](packages/) | Arch `PKGBUILD`s for all `capstan-*` system, audio, DSP, UI, theme, and patched upstream packages |
| [ui/](ui/) | First-party Capstan deck apps (player, settings, shell, widgets, and UI toolkit) |
| [kernel/](kernel/) | Linux 6.18 patch series, device trees, config fragments, and `fetch-and-apply.sh` (in the public release) |
| [devices/](devices/) | Per-device hardware metadata (`device.json`) and install guide ([devices/am2/](devices/am2/)) |
| [boot/](boot/) | Shared reproducible initramfs and `cpio` tooling |
| [image/](image/) | Bootable Arch Linux ARM rootfs image builder and release manifest |
| [themes/](themes/) | Theme generator for the six built-in Capstan themes |
| [tools/](tools/) | Checksum, device validation, and owner-side vendor extraction tools |
| [ci/](ci/) | Host lint, unit tests, and native `aarch64` package build scripts |
| [docs/](docs/) | System, audio, low-power M7, boot, kernel, radio, recovery, and theme guides |

## Quick Start

> **Warning:** Installing Capstan requires unlocking the bootloader and there
> is no one-step installer yet. Read
> [devices/am2/INSTALL.md](devices/am2/INSTALL.md) (unlocking, backups, A/B
> slots, and returning to stock Android) before flashing anything.

```bash
# Run host lint, core tests, and UI tests (no hardware required)
ci/lint.sh && ci/test.sh && ui/tests/run_tests.sh

# Apply the Linux 6.18 patch series onto NXP linux-imx
kernel/fetch-and-apply.sh ../linux-imx

# Build all Arch ARM packages on an aarch64 host and assemble the rootfs image
sudo ci/alarm-root.sh build/alarm /src/ci/build-packages.sh
sudo image/build-image.sh
```

See [docs/BUILD.md](docs/BUILD.md) for the full build walkthrough and
[docs/VENDOR-FILES.md](docs/VENDOR-FILES.md) for extracting proprietary files
from your own device.

## Documentation

- [Install Guide](devices/am2/INSTALL.md) — bootloader unlock, backups, flashing, and Android rollback
- [Build Guide](docs/BUILD.md) — host setup, kernel, `boot.img`, packages, and rootfs image
- [Architecture](docs/ARCHITECTURE.md) — boot chain, services, storage, and security model
- [Audio & DSP](docs/AUDIO.md) — CXD3778GF routing, ALSA/UCM, MPD, DSD, and effects
- [Cortex-M7 Low-Power Audio](docs/LOWPOWER-M7.md) — M7 offload, `400 MT/s` DDR scaling, and `deep` sleep refills
- [System Control](docs/SYSTEM.md) · [Compositor](docs/COMPOSITOR.md) · [Radio](docs/RADIO.md) · [Themes](docs/THEMES.md) · [Recovery](docs/RECOVERY.md) · [Vendor Files](docs/VENDOR-FILES.md)
- [Documentation Index](docs/README.md) · [Changelog](CHANGELOG.md)

## Status

Capstan **v0.9.2** runs day to day on the Sony NW-WM1AM2 (and targets the
NW-WM1ZM2):

- **Working:** Linux `6.18.37-capstan618-38` eMMC/microSD boot (~11 s to UI),
  per-theme boot splash, bit-perfect PCM/DSD, Cortex-M7 low-power audio with
  `deep` sleep and automatic `400 MT/s` DDR `busfreq`, asynchronous USB DAC
  (384 kHz + DoP DSD), full-off DAC idle standby, Quiet/Studio mode, Direct DC,
  modular DSP (10-band EQ, PEQ, crossfeed, ReplayGain, phase linearizer,
  normalizer, Vinyl, DSEE), ~60 fps `sway` touch UI with six themes and
  spectrum visualizers, Wi-Fi, and Bluetooth A2DP.
- **In progress:** One-step installer, hardware-verified LDAC testing, and
  additional hardware targets.

## Contributing & License

Contributions, bug reports, and device ports are welcome — see
[CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

Copyright (C) 2026 z1d0v. Licensed under the [MIT License](LICENSE) for
Capstan's code, CC0-1.0 for original artwork, and upstream licenses for
patched third-party components (see [NOTICE](NOTICE)).

*Independent open-source project — not affiliated with or endorsed by Sony
Group Corporation. "Sony", "Walkman", "NW-WM1AM2", and "NW-WM1ZM2" are
trademarks of Sony Group Corporation, used solely to identify compatible
hardware; see [docs/TRADEMARKS.md](docs/TRADEMARKS.md).*
