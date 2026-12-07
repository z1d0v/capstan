# Changelog

All notable changes to Capstan are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.9.0rc1] - 2026-12-07

### Added
- **Unified Library & Streaming Player (`capstan-player-ui`, `capstan-ui`, `capstan-shell`):**
  Replaced the separate streaming UI with a unified mode inside `capstan-player-ui`
  (`Library` offline vs `Streaming` online). Switching modes from Quick Settings
  or the in-app mode pill automatically turns Wi-Fi on and fast-connects to known
  networks (`capstan-sys wifi reconnect`), letting `capstan-radio-autooff` power
  Wi-Fi back down after idle. In Streaming mode, the Library tab shows
  `Albums | Playlists | Tracks` with `TIDAL | Qobuz` at top right, the full-screen
  Player shows a subtle `STREAMING · TIDAL` / `QOBUZ` badge (with live seek and
  spectrum), and switching modes keeps active playback running until you press
  Play on another source.
- **Streaming-aware Sound page (`capstan-player-ui`):** Keeps the identical Sound
  layout while disabling local-MPD-only controls (`Remaster DSD`, `Volume leveling`)
  with a clear `Local only` label when streaming, keeping EQ, PEQ, Crossfeed,
  DSEE, DC Phase Linearizer, Vinyl Processor, and Normalizer active.
- **Manual connect on known Wi-Fi networks (`capstan-settings`, `capstan-sys`):**
  Added a `Connect` button on known disconnected networks in Settings, displayed
  the connected SSID (e.g., `P1`) in Settings hub and Wireless rows, and kicked
  an immediate `iwd` scan on `wifi on` for ~2 s auto-reconnection.

### Changed
- **Player-first across all themes (`capstan-ui`, `capstan-shell`):** All themes
  now open directly into the Player (`template.HOME = False`), keeping the clean
  full-screen Player ↔ floating mini-player + bottom tabs workflow without a
  separate Home launcher page.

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
