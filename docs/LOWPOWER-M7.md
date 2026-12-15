# Cortex-M7 Low-Power Audio (LPA)

Capstan supports offloading screen-off local PCM playback to the i.MX8M Plus's 800 MHz ARM Cortex-M7 coprocessor (`hw:imxaudiocxd3778,2` / `pcm2p`), letting the quad-core Cortex-A53 cluster enter full `deep` sleep (`PSCI SYSTEM_SUSPEND`) between 32-second audio buffer refills.

## How it works

1. **Cold-boot M7 firmware & auto-load (`6.18.37-capstan618-38`):** U-Boot starts the device's `mcu_os_<slot>` firmware on the Cortex-M7 before booting Linux. The 6.18 cold-boot kernel passes `clk_imx8mp.mcore_booted=1` so `clk_disable_unused()` never gates M7 root clocks (GPT1 tick, `AUDIO_AXI`/`AHB`, `UART4`), while all 19 SoC power domains (`domain-index` 0–18) are managed through ATF (`IMX_SIP_GPC`) so unused A53 domains power down cleanly. `imx-i2s-rpmsg-icx.ko` exports the `rpmsg:rpmsg-audio-channel` modalias and auto-loads on every cold boot (~7 s).
2. **ALSA rpmsg-i2s (`hw:imxaudiocxd3778,2`):** MPD's `lowpower` output (`/usr/share/capstan/mpd/outputs.conf`) opens `pcm2p` in `RWInterleaved` mode with a **32 s buffer** and **8 s period** (49 MB at 192 kHz / 32-bit, backed by the 96 MiB `audio_reserved` DMA pool). The kernel driver sets the `SRC_GPR9`/`SRC_GPR10` LPA flags and streams descriptors over MU1 (`30aa0000.mailbox`) to the M7, which feeds SAI3 → LIF-MD6000 → CXD3778GF directly.
3. **Audible-clock switching (`LpClock`):** Because a 32 s buffer runs far ahead of the ear, `capstan-sys` (`capstan_dsp.py`) tracks the audible frame via `CLOCK_MONOTONIC` vs. `trigger_time` + `hw_ptr`:
   - Switches between `bitperfect` and `lowpower` happen only at track boundaries (never mid-track).
   - Leaving `lowpower` (screen on, format change, or pause) seeks MPD to the exact audible offset so buffered audio is never cut or repeated.
   - Hardware playback/volume keys during M7 playback handle the key without lighting the panel.
4. **Automatic `400 MT/s` DDR (`FSP1`) & `100 MHz` GIC `busfreq` scaling:** When unplugged with the screen off (whether playing on M7 or A53), the kernel's `busfreq-imx8mq` driver (`enable-ddr-400mts`, `enable-gic-100mts`) automatically scales LPDDR4 from `2400 MT/s` down to `400 MT/s` and GIC from `500 MHz` down to `100 MHz`, and restores `2400 MT/s` immediately on screen-on or USB attach. Live state is exposed at `/sys/devices/platform/busfreq/status`.
5. **Deep sleep (`deep`) between refills:** In `/etc/capstan/power.conf`, `while_lowpower_s = 20` and `lowpower_sleep = deep` power-gate the Cortex-A53 cluster once MPD has filled the 32 s M7 buffer with the screen off on battery (`when_plugged = no`). `clk-imx8mp-audiomix` and `imx8m_pm_domains` keep `AUDIOMIX` powered cleanly across suspend/resume, while `busfreq-imx8mq` holds `SYS_PLL1`/`SYS_PLL2` and `dram_alt_root` into suspend so ATF can gate unused CCM roots and power down the PLLs cleanly. After ~24 s (3 periods), the M7 autonomously wakes Linux via MU1 (`30aa0000.mailbox`); panel and Wi-Fi stay off, MPD tops up the 32 s ring, and `capstan-sys` re-enters `deep` sleep after `lowpower_resleep_s = 5`.
   - Both idle/paused suspend (`sleep_mode = deep`) and active M7 playback (`lowpower_sleep = deep`) use `deep` sleep; idle standby also powers down the CXD3778GF LDO/AVDD rails (`suspend_full_off=1`).
   - Because kernel `busfreq` already handles automatic `400 MT/s` `FSP1` scaling on screen-off battery playback, leave `lowpower_ddr_fsp1 = no`.

## Eligibility & coexistence

| Playback path | Uses Cortex-M7? | Reason |
|---|---|---|
| Local plain stereo PCM (44.1–192 kHz, 16/24/32-bit), screen off, no effects | **Yes** (`hw:...,2`) | Bit-perfect M7 LPA + `deep` sleep |
| DSD (native BTL/SE or DSD-to-PCM) | No | M7 SRTM path is PCM-only |
| Any active DSP effect (EQ, PEQ, DCPL, DSEE, Vinyl, Crossfeed, Normalizer) | No | Runs through `capstan-dsp` on `hw:...,0` |
| Hardware DSD Remastering (`remaster`) | No | Feeds LIF-MD6000 FPGA on `hw:...,3` |
| Bluetooth A2DP / USB DAC | No | Does not use SAI3 |

## Enabling & measuring

- **Settings UI:** **Settings → Battery → Low-power audio** (automatically hidden on non-LPA kernels where `pcm2p` is absent).
- **CLI:**
  ```sh
  capstan-sys dsp lowpower on        # persist [lowpower] mode = screen-off in /etc/capstan/audio.conf
  capstan-sys dsp lowpower off       # disable
  capstan-sys dsp status             # inspect lowpower.{mode,available,active,pending,reason,sleep_s,ddr_fsp1}
  capstan-sys battery drain reset    # reset A/B drain ring
  capstan-sys battery drain          # compare discharging.lowpower_avg_ma vs a53_screen_off_avg_ma
  ```

## Supervised verification checklist

1. Confirm cold-boot 6.18 LPA device exists: `ls -d /proc/asound/imxaudiocxd3778/pcm2p` and `grep mcore_booted /proc/cmdline`.
2. Enable Low-power audio (`capstan-sys dsp lowpower on` or Settings → Battery).
3. Start a 44.1 kHz or 96 kHz FLAC album on battery (unplugged), turn the screen off, and let a track boundary pass:
   - Verify `lowpower.active` transitions to `true` and `journalctl -u capstan-sys` logs `deep` sleep entry and MU1 refill wakes without audible glitches.
   - Press Pause with the screen off, wake the panel, and confirm playback resumes at the exact heard position.
4. After 30–60 minutes unplugged, run `capstan-sys battery drain` (or check Settings → Battery → Drain) to compare `screen off (M7)` vs. A53 screen-off mA draw.
