# Cortex-M7 Low-Power Audio (LPA)

Capstan supports offloading screen-off local PCM playback to the i.MX8M Plus's 800 MHz ARM Cortex-M7 coprocessor (`hw:imxaudiocxd3778,2` / `pcm2p`), letting the quad-core Cortex-A53 cluster enter light sleep (`s2idle`) between 32-second audio buffer refills.

## How it works

1. **Cold-boot M7 firmware:** U-Boot starts the device's `mcu_os_<slot>` firmware on the Cortex-M7 before booting Linux. The 6.18 cold-boot kernel passes `clk_imx8mp.mcore_booted=1` so `clk_disable_unused()` never gates M7 root clocks (GPT1 tick, `AUDIO_AXI`/`AHB`, `UART4`) while unused A53 clocks and power domains still power down.
2. **ALSA rpmsg-i2s (`hw:imxaudiocxd3778,2`):** MPD's `lowpower` output (`/usr/share/capstan/mpd/outputs.conf`) opens `pcm2p` in `RWInterleaved` mode with a **32 s buffer** and **8 s period** (49 MB at 192 kHz / 32-bit, backed by the 96 MiB `audio_reserved` DMA pool). The kernel driver sets the `SRC_GPR9` LPA flag and streams descriptors over MU1 (`30aa0000.mailbox`) to the M7, which feeds SAI3 → LIF-MD6000 → CXD3778GF directly.
3. **Audible-clock switching (`LpClock`):** Because a 32 s buffer runs far ahead of the ear, `capstan-sys` (`capstan_dsp.py`) tracks the audible frame via `CLOCK_MONOTONIC` vs. `trigger_time` + `hw_ptr`:
   - Switches between `bitperfect` and `lowpower` happen only at track boundaries (never mid-track).
   - Leaving `lowpower` (screen on, format change, or pause) seeks MPD to the exact audible offset so buffered audio is never cut or repeated.
   - Hardware playback/volume keys during M7 playback handle the key without lighting the panel.
4. **Light sleep (`s2idle`) between refills:** In `/etc/capstan/power.conf`, `while_lowpower_s = 20` and `lowpower_sleep = s2idle` freeze the A53 cluster once MPD has filled the 32 s M7 buffer with the screen off on battery (`when_plugged = no`). When a period finishes, the M7 wakes Linux via MU1 (`30aa0000.mailbox`); panel and Wi-Fi stay off, MPD tops up the ring, and `capstan-sys` re-enters `s2idle` after `lowpower_resleep_s = 5`.
   - `deep` suspend with an active M7 stream resets the SoC on 6.18; always keep `lowpower_sleep = s2idle`.
   - Optional DDR low-setpoint scaling (`lowpower_ddr_fsp1 = no`) requires the `imx8mp-lpa-deep` module (`dvfs=`) and stays off by default.

## Eligibility & coexistence

| Playback path | Uses Cortex-M7? | Reason |
|---|---|---|
| Local plain stereo PCM (44.1–192 kHz, 16/24/32-bit), screen off, no effects | **Yes** (`hw:...,2`) | Bit-perfect M7 LPA + `s2idle` |
| DSD (native BTL/SE or DSD-to-PCM) | No | M7 SRTM path is PCM-only |
| Any active DSP effect (EQ, PEQ, DCPL, DSEE, Vinyl, Crossfeed, Normalizer) | No | Runs through `capstan-dsp` on `hw:...,0` |
| Hardware DSD Remastering (`remaster`) | No | Feeds LIF-MD6000 FPGA on `hw:...,3` |
| Bluetooth A2DP / USB DAC | No | Does not use SAI3 |
| Streaming (`capstan-stream`: TIDAL / Qobuz) | No | Requires Wi-Fi active & instant seek/pause on `hw:...,0`; handoff cleanly waits for `pcm2p` to close before opening SAI3 |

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
   - Verify `lowpower.active` transitions to `true` and `journalctl -u capstan-sys` logs `s2idle` entry and MU1 refill wakes without audible glitches.
   - Press Pause with the screen off, wake the panel, and confirm playback resumes at the exact heard position.
   - Start a TIDAL/Qobuz track while local playback was on M7 and verify clean SAI3 handoff without `EBUSY`.
4. After 30–60 minutes unplugged, run `capstan-sys battery drain` (or check Settings → Battery → Drain) to compare `screen off (M7)` vs. A53 screen-off mA draw.
