# Changelog

All notable changes to Capstan are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.9.2] - 2026-12-15

Kernel and power-management release (`6.18.37-capstan618-38`, 67 patches)
unlocking true Cortex-M7 `deep` sleep during screen-off playback, fixing M7
SAI3 clock negotiation, and enabling full CXD3778GF DAC power-down in idle
standby by default.

### Fixed
- **Cortex-M7 Low-Power `deep` Sleep (`0065`, `clk-imx8mp`, `busfreq-imx8mq`):**
  - Kept the system PLLs and `dram_alt` clock active while entering M7-alive
    suspend so ATF can cleanly gate unused clocks and power down the Cortex-A53
    cluster instead of stalling the SoC.
  - The Cortex-A53 cluster now enters full `deep` sleep while the Cortex-M7
    streams audio continuously and wakes Linux automatically over MU1 every
    ~24 s to refill the 32 s audio ring buffer with zero underruns.
- **Cortex-M7 Audio Clocking (`0067`, `imx-cxd3778gf`):**
  - Fixed inverted DAI clock-provider flags sent to the M7 firmware over
    `rpmsg-i2s`, ensuring `SAI3` runs as clock slave to the CXD3778GF instead
    of stalling the TX FIFO during low-power playback.
- **CXD3778GF Suspend/Resume Race (`0066`, `cxd3778gf`):**
  - Flushed pending asynchronous codec resume work before entering suspend so
    rapid wake/sleep cycles stay clean.

### Changed
- **Default M7 Playback Sleep to `deep` (`capstan-sys`, `power.conf`, `docs/LOWPOWER-M7.md`):**
  - Switched `lowpower_sleep` from `s2idle` to `deep` now that M7-alive deep
    sleep and autonomous refill wakes are verified on `6.18.37-capstan618-38`.
- **Full-Off DAC Idle Standby (`0066`, `cxd3778gf`):**
  - Enabled `suspend_full_off=1` by default so the CXD3778GF LDO/AVDD rails
    power down completely during idle/paused sleep (pop-free on sleep and wake;
    still overridable via module parameter).

## [0.9.1] - 2026-12-15

Kernel and low-power platform release (`6.18.37-capstan618-36`, 64 patches)
fixing Cortex-M7 cold-boot auto-loading, aligning SoC power-domain management
with the device's ATF firmware, and adding automatic `400 MT/s` DDR (`FSP1`) /
`100 MHz` GIC `busfreq` scaling for screen-off battery playback.

### Fixed
- **Cortex-M7 `rpmsg-audio-channel` Cold-Boot Auto-Load (`0063`, `imx-i2s-rpmsg-icx`):**
  - Added the missing `MODULE_DEVICE_TABLE(rpmsg, i2s_rpmsg_id_table)` alias
    (`rpmsg:rpmsg-audio-channel`) so `imx-i2s-rpmsg-icx.ko` loads and binds the
    M7 audio channel automatically on every cold boot (~7 s). Previously the
    module had to be loaded manually, leaving `lowpower` (`hw:imxaudiocxd3778,2`)
    unconnected after a reboot.
- **AUDIOMIX LPA Suspend Protection & Balanced Clock Refcounting (`0063`, `0064`):**
  - Guarded `clk-imx8mp-audiomix`, `imx8m_pm_domains`, and `fsl_rpmsg_i2s_icx`
    with a built-in `imx_lpa_is_enabled()` state tracker and `lpa_kept_on`
    refcount balance so `AUDIOMIX` and its clocks stay powered cleanly across
    M7 `s2idle` sleep/wake cycles without leaking clock enable counts.
- **Atomic-Safe `SRC_GPR10` LPA Flag Mapping (`0064`, `imx-pcm-rpmsg-icx`):**
  - Mapped `SRC_GPR10` (`0x30390098`) once at driver probe via `devm_ioremap()`
    instead of calling `ioremap()`/`iounmap()` inside atomic ALSA `pcm_trigger`.

### Changed
- **ATF-Managed SoC Power Domains (`0064`, `imx8mp-icx1298-coldboot.dts`):**
  - Replaced direct `gpcv2` (`gpc@303a0000`) register writes with all 19
    `fsl,imx8m-pm-domain` nodes (`domain-index` 0–18 routed via `IMX_SIP_GPC`),
    including `hsiomix` (`active-wakeup; rpm-always-on;`) and
    `IMX8MP_CLK_HSIO_ROOT` in `init-on-array`, keeping ATF's power-domain state
    in sync with Linux across screen-off and sleep transitions.
- **Automatic `400 MT/s` DDR (`FSP1`) & `100 MHz` GIC `busfreq` Scaling (`0063`, `0064`):**
  - Added `enable-ddr-400mts` (`FSP1 = 400 MT/s` via `sys_pll1_800m` and
    `dram_alt_src = 400 MHz`) and `enable-gic-100mts` (`gic_div = 100 MHz`)
    support to `drivers/soc/imx/busfreq-imx8mq.c`, enabled both in
    `imx8mp-icx1298-coldboot.dts`, and added live diagnostics at
    `/sys/devices/platform/busfreq/status`.
  - When unplugged with the screen off, LPDDR4 now drops automatically from
    `2400 MT/s` to `400 MT/s` (and GIC from `500 MHz` to `100 MHz`) instead of
    attempting the `100 MT/s` `FSP2` setpoint, and restores cleanly to
    `2400 MT/s` on screen-on or USB attach.
- **Documentation & Version Alignment (`capstan-base`, `capstan-sys`, `docs/LOWPOWER-M7.md`):**
  - Updated `docs/LOWPOWER-M7.md`, `image/MANIFEST`, and `kernel/README.md` for
    `6.18.37-capstan618-36` (64 patches), noting that idle/paused sleep uses
    `deep` while active M7 playback stays on `s2idle` (the device's ATF `bl31`
    hangs on `PSCI SYSTEM_SUSPEND` when `SRC_GPR10 = 0x500`).

## [0.9.0] - 2026-12-09

Focused, local-library-first release bringing Cortex-M7 low-power audio offload,
asynchronous bit-perfect USB DAC with DoP DSD, Quiet/Studio clock and IRQ
isolation, a player-first UX across every theme, and Linux `6.18.37-capstan618-34`
hardware hardening.

### Added
- **Cortex-M7 Low-Power Audio Offload (LPA) & Drain Telemetry (`capstan-sys`, `capstan-settings`, `docs/LOWPOWER-M7.md`):**
  - Offloads screen-off stereo PCM playback to the i.MX8MP Cortex-M7 (`lowpower`
    ALSA output) while putting the Cortex-A53 cluster into `s2idle` on a 20 s
    wake-and-refill cadence, waiting for the initial LP buffer fill before the
    first suspend and preserving `DRAINING` recovery on wake.
  - Added live M7 vs. A53 screen-off current telemetry (`lowpower_avg_ma` vs.
    `a53_screen_off_avg_ma`) in `capstan-sys battery drain`, rich `lowpower`
    status reporting in `capstan-sys dsp status`, an optimistic Low-Power Audio
    toggle and drain readout in Settings → Battery, and dedicated architecture
    documentation in `docs/LOWPOWER-M7.md`.
- **Asynchronous USB DAC with DoP DSD64/DSD128 & 384 kHz (`capstan-platform`):**
  - `capstan-usb-mode` now configures mainline `f_uac2` in `asynchronous` sync
    mode for standalone USB DAC (`uac2` / `uac2-dsp`), advertises PCM rates up
    to `384 kHz` (`44.1`–`384 kHz`), disables the host software volume/mute
    feature unit, and falls back to `adaptive` automatically when paired with
    `mtp` to stay within the DWC3 IN-endpoint budget.
  - `capstan-uac2-bridge` drives mainline `f_uac2`’s `"Capture Pitch 1000000"`
    asynchronous feedback control (`±0.01%` / `±100 ppm` hysteresis steps) so
    the host paces audio to the Walkman’s crystal with zero dropped/inserted
    samples and zero resampling, and auto-detects DoP markers (`0x05`/`0xFA`
    across 8 periods before opening the DAC so DoP never plays as PCM noise) to
    unpack DSD64 (`176.4 kHz`) and DSD128 (`352.8 kHz`) into native
    `DSD_U32_LE` at `88.2` / `176.4 kHz` (`--dop auto|off`).
- **Quiet / Studio Mode Steady CPU Clock & 6.18 IRQ Pinning (`capstan-sys`):**
  - Engaging Quiet mode now holds `scaling_max_freq` at a steady `1.2 GHz` to
    eliminate DVFS and PMIC I2C voltage hops during playback, restoring
    `cpuinfo_max_freq` on exit (with zero battery impact in `mode="auto"`).
  - Updated audio IRQ pinning (`AUDIO_IRQ_KEYWORDS`) to match Linux 6.18
    audiomix SDMA2 (`30e10000`) and SAI3 (`audio-controller`) IRQs on CPU 3,
    and re-applies the Quiet profile when `DdrFsp` releases.
- **Linux `6.18.37-capstan618-34` Kernel Hardening (62 patches):**
  - `cyttsp5` touchscreen boot reliability fix (`0061`): ignores stray
    boot-time reset sentinels (`size == 0`) outside `launch-app`, clears stale
    `cmd_done` completions before every command, and retries `get_sysinfo` when
    sensing geometry is zeroed.
  - `bq25898_icx_charger` USB-C dock/hub suspend fix (`0062`): retains 1.5 A /
    3 A USB-C PD current offers across USB link suspend (`ignore_usb_suspend=Y`,
    default on; standard 100/500 mA ports unchanged), fixing charging and
    Direct DC through docks and hubs.
- **Manual Wi-Fi Connect & Faster Reconnection (`capstan-settings`, `capstan-sys`):**
  - Added a `Connect` action on known disconnected networks in Settings,
    surfaced the connected SSID in the Settings hub and Wireless rows, and
    triggered an immediate `iwd` scan on `wifi on` for ~2 s auto-reconnection.

### Changed
- **Player-first UX across every theme (`capstan-ui`, `capstan-shell`):** All
  six shipped themes now open directly into the full-screen Player
  (`template.HOME = False`), keeping the streamlined Player ↔ floating
  mini-player + bottom navigation workflow without a separate Home launcher.
- **Leaner 6.18 kernel image (`capstan618_defconfig`):** Dropped unused
  `CONFIG_TEE` / `CONFIG_OPTEE` from the 6.18 kernel defconfig (~130 KiB
  smaller uncompressed `Image`; the WM1AM2 uses Sony Trusty rather than OP-TEE,
  and Capstan’s minimal SNVS RTC/power-key fast-SMC in patch `0014` stays
  intact).

### Removed
- **Online streaming integration (`capstan-stream`, TIDAL, Qobuz):** Completely
  removed all online streaming code, UI, Settings pages, Quick Settings mode
  toggle, daemon hooks, tests, and documentation across Capstan (−7,551 lines
  across 93 files) to focus strictly on a fast, bit-perfect local-library DAP
  and USB DAC. Restored the clean local Library header and preserved the
  generic `/run/capstan/playback.d/` hook, Wi-Fi, Bluetooth, USB DAC, and
  Cortex-M7 LPA.

## [0.8.1] - 2026-12-07

### Added
- **On-device Wi-Fi joining (`capstan-sys`):** Implemented `wifi connect`,
  `wifi known`, `wifi forget`, and `wifi autoconnect` over `/run/capstan/sys.sock`
  backed by `iwd` (writing `0600` profiles atomically without placing passphrases
  on `argv` or in logs, rolling back failed profiles, waiting for `systemd-networkd`
  DHCP IPv4, and reporting `ip` and security types in status/scan output).

### Fixed
- **Stream-to-library playback handoff (`capstan-player`, `capstan-widgets`,
  `capstan-shell`):** Switching from a playing or paused stream back to a local
  library track now synchronously stops the stream and immediately updates the
  full-screen player, home mini-player, and lock/shade chrome instead of staying
  stuck on the paused stream.
- **Wi-Fi capability probe (`capstan-shell`):** Tightened `probe_wifi_connect()`
  so older `capstan-sys` daemons without `connect` are accurately detected.

## [0.8.0] - 2026-12-04

Initial public release of Capstan for the Sony NW-WM1AM2 and NW-WM1ZM2.

### Added
- **Six built-in themes:** Modern (default, dark and bright modes), Midnight
  Gold, Tokyo Night, Atlas Liner, Sage Bureau, and Washi — all frameless with
  sentence-case typography, custom SIL OFL fonts, and original CC0 artwork.
- **Per-theme boot splashes:** Every theme ships its own splash pack with
  accent-matched progress bar and root-fs boot timing pacing, falling back to
  Modern's dark Capstan splash (`fallback-modern.pack`).
- **Live spectrum & waveform visualizers:** Socket-activated `capstan-levels`
  service with per-theme visualizer styles, including real 512-point waveform
  rendering for Scope, parked when paused or idle.
- **System-wide touch gestures:** Unified top-edge swipe down to Quick Settings
  across every Capstan app (`capstan_ui.shadepull`), bottom-edge swipe up to
  Home, and swipe-down refresh on Wi-Fi and library views.
- **Streaming integration:** Optional `capstan-stream` integration in Home and
  Settings (TIDAL & Qobuz account status, in-app login, per-service quality,
  and independent stream DSEE toggle) without reading credential files from
  the shell.
- **Linux 6.18 patch series (60 patches):** NXP `lf-6.18.37-2.1.0` support for
  ICX1298 including CXD3778GF native DSD, PIO MD6000 FPGA loading, SDMA
  runtime suspend, BQ25898 Direct DC control, Type-C detach hardening, and
  Bluetooth NVM MAC programming.
- **Audio & power refinements:** Direct DC battery bypass with 40%→60%
  maintenance top-up guard, Quiet/Studio power profile, and `capstan-boot`
  deferred-start UI readiness (`capstan-ui-ready`).

### Changed
- **Independent brand identity:** Removed all Sony/Walkman logos and marks from
  boot splashes, device packages, themes, and the live UI (replaced with
  Capstan's geometric capstan/pinch-roller emblem); renamed USB product strings
  to `"Capstan Audio Player"` and the compatibility effects package to
  `capstan-effects-am2`.
- **Per-package versioning:** Individual packages advance only when modified,
  tracked in `image/MANIFEST` and verified in CI.
- **Consolidated UI tree:** First-party deck apps (`ui/`) live directly in the
  main repository alongside system packages and CI.

## [0.7.0] - 2026-11-30

### Added
- Internal eMMC rootfs support (`PARTLABEL=userdata`) with microSD rescue card
  fallback and ~11 s boot to first UI frame.
- Idle DAC standby and instant wake-on-playback via `capstan-audio` socket.
- `capstan-radio-autooff` idle timers for Wi-Fi and Bluetooth, plus `iwd`
  regulatory domain selection.
- Hardware-accelerated pixman `sway` 1.12 session as the default compositor
  (with Hyprland retained as an optional fallback).

## [0.6.0] - 2026-11-28

### Added
- Core Arch Linux ARM OS milestone for the Sony NW-WM1AM2: bit-perfect
  CXD3778GF 3.5 mm / 4.4 mm routing, safe startup volume cap, unplug-to-pause,
  native DSD, modular `capstan-dsp` chain, BlueALSA A2DP audio, on-device
  library indexer, reproducible `boot.img` / rootfs builders, and owner-side
  `capstan-firmware-extract` tooling.
