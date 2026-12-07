# AM2 audio path survey (live, read-only)

> **Current interface (14 Nov 2026, later the same evening):** volume tables are loaded by `capstan-dac-tables`, and routing/volume are owned by `capstan-audio-route`. See [§9 Capstan audio routing helper](#9-capstan-audio-routing-helper-interface-for-sony-player-dev). The survey below is the earlier read-only snapshot and is kept for background.

14 Nov 2026, about 20:10 WET. Done on the running Linux (kernel 5.4.233-g7b0072644ca0-ab68, Sony's own modules) over SSH. **No state changes:** no PCM opened, no mixer value written, no modules touched. The only things read were `/proc`, `/sys`, the device tree, `amixer contents`, `dmesg`, and the two Sony volume-table proc nodes (read-only `dd`).
Background (static analysis of Sony's GPL code and the Android HAL) is in `notes/audio-path-map.md`. The prototype player and UCM are in `player-audio/`.

## 0. Headline findings
1. **The volume tables are empty, so `master volume` currently does nothing.** `/proc/icx_audio_cxd3778gf_data/ovt` (15730 B) has only 3 non-zero bytes: the "OFF" table at volume 0 = `33 33 33` (mute). Every other entry, including SE/BTL at every volume, is `00 00 00 00 00`. `ovt_dsd` (6292 B) is all zero.
   - The vendor `.ko` from Android has the same empty table. On Android, `/vendor/bin/dacdat` (or `load_sony_driver`, SELinux domain `system_tool`) writes `/vendor/usr/share/audio_dac/ov_*.tbl`, `ov_dsd_*.tbl` and `tc_*.tbl` into these proc nodes at boot. That's the same scheme as the older Walkmans (wampy MAKING_OF_VOLUME_TABLES.md).
   - With the tables empty: SDIN1/SDIN2 volume = 0x00 (0 dB), PLAYVOL = 0x00 (the loudest end; for "Play", lower = louder), PHV_L/R (headphone stage) = 0x00, which is the same value the driver writes for *hp mute*. HPOUT3_CTRL3 = 0.
   - Most likely result: silence, or an unpredictable level that doesn't follow `master volume`. DSD fader = 0.
   - **Don't play any sound until the AM2 tables are loaded.** We don't have the files yet: `/vendor/usr/share/audio_dac/` wasn't in the dump.
2. **The FPGA (LIF-MD6000) is not programmed.** At boot, `RME FW write` failed 6/6 times with `imx-sdma 30bd0000: sdma firmware not ready!` → `SPI transfer failed: -22`.
   - Cause: `imx_sdma` loads in the initramfs at about 30 s, where `imx/sdma/sdma-imx7d.bin` isn't present, so it falls back to ROM scripts. Those can't do ecspi DMA, so the 163 KB bitstream SPI burst fails.
   - `dsd_rme_fw.bit` is fine: it's in the ramdisk and in `/lib/firmware`. `sdma-imx7d.bin` exists in the rootfs (`/lib/firmware/imx/sdma/`) but not in the ramdisk.
   - Consequences:
     - Native DSD and DSD Remastering (D3) can't work now.
     - Hi-res PCM on D0 probably can't either, if the FPGA really sits in series, which `md6000_setup_params()` running for every D0 hw_params strongly suggests.
     - **D1 (SAI5 → SDIN2, "standard") doesn't use the FPGA** and is the only path testable today.
   - Fix (needs a boot-image change, so a flash, so the owner's OK): add `imx/sdma/sdma-imx7d.bin` to the ramdisk next to `dsd_rme_fw.bit` (done since boot-v4; `devices/am2/mkbootimg.sh` stages it).
   - There is no runtime fix that avoids touching modules (`imx_sdma` would have to reload, and SAI/micfil depend on it).
3. alsa-utils 1.2.16 **is installed** (aplay, amixer, alsactl, speaker-test), plus alsa-ucm-conf and our own UCM profile and `/etc/asound.conf` (from `player-audio/`). Not installed: pipewire, wireplumber, mpd, sox, ffmpeg, mpv. The only other audio-related packages are flac, libpulse (as a library) and mpdecimal (a Python dependency).
4. `alsa-restore.service` (static) ran at boot from `/var/lib/alsa/asound.state` (saved 19:13). Its noise-cancel writes are what log the harmless `cxd3778gf_put_noise_cancel_mode()... only while output_device is headphone` lines at 61 s.

## 1. Cards and PCMs
`/proc/asound` is minimal (CONFIG_SND_VERBOSE_PROCFS off: `card1/` has only `id`, there are no `pcm*/info` or `hw_params` files, and no codec proc files).

| card | id | driver |
|---|---|---|
| 0 | imxaudiomicfil | imx-audio-micfil (PDM mic, capture only: `00-00 micfil hifi`). Not used |
| 1 | imxaudiocxd3778 | imx-audio-cxd3778gf (CXD3778GF S-Master HX + LIF-MD6000) |

| PCM | link / stream | CPU side | Codec DAI | Feeds | Formats / rates (driver constraint lists) |
|---|---|---|---|---|---|
| **hw:1,0** (pcmC1D0p) | CXD3778GF_ICX / cxd3778gf-hires-out | SAI3 (30c30000), via the MD6000 [I] | ICX (SDIN1) | 3.5 mm SE **or** 4.4 mm BTL, whichever `headphone amp` selects | S16_LE, S24_LE, S32_LE, DSD_U8, DSD_U16_LE, **DSD_U32_LE**; 2 ch; machine list 11025 22050 44100 48000 88200 96000 176400 192000 352800 384000 (+2822400, not usable) |
| **hw:1,1** (pcmC1D1p / C1D1c) | CXD3778GF_STD / cxd3778gf-standard | SAI5 (30c50000) | STD (SDIN2) | same analogue output, mixed in the codec | S16/S24/S32_LE, 2 ch, codec rate list; capture S16 44.1k only. **No FPGA** |
| hw:1,2 (pcmC1D2p) | CXD3778GF_ICX_LOW_POWER | rpmsg-i2s (Cortex-M7 LPA) | ICX | — | Cortex-M7 low-power PCM offload (`lowpower` MPD output on cold-boot 6.18 LPA kernel; see [LOWPOWER-M7.md](LOWPOWER-M7.md)) |
| **hw:1,3** (pcmC1D3p) | CXD3778GF_ICX_PCMDSD / cxd3778gf-pcmdsd-out | SAI3 → MD6000 PCM2DSD | ICX (DSD mode) | BTL only | **352800 / 384000 S32_LE only** (8fs PCM in, DSD256 out) = "DSD Remastering" |

- `aplay -L`: `null`, `sysdefault:CARD=imxaudiocxd3778`, plus `walkman_hires` (hw:1,0), `walkman_remaster` (hw:1,3) and `walkman_std` (dmix 48k S32 on hw:1,1, the default) from `/etc/asound.conf`.
- The exact hw_params weren't dumped: `aplay --dump-hw-params` opens the PCM, and the startup/hw_params path powers the codec and FPGA. That's for the first test session.

### Formats, DSD, DoP
- **Native DSD: yes, as `DSD_U32_LE`** (also DSD_U8/U16_LE) on hw:1,0. The ALSA rate is the DSD bit rate / 32: 88200 = DSD64, 176400 = DSD128, 352800 = DSD256. DSD512 isn't possible.
  - **`DSD_U32_BE` is not offered:** neither the SAI nor the codec advertise it. The machine driver's `is_dsd()` lists U32_BE, but the constraints never allow it.
  - **BTL (4.4 mm) only.** Correction (15 Nov 2026, see §10): the codec does not *refuse* native DSD on SE. It logs "Cannot use DSD native by SE because of cxd3778gf's hardware limitation" and carries on, but in DSD mode the volume-table lookup gives SE the OFF (mute) table, so native DSD on 3.5 mm is silent by design.
  - It needs the FPGA, which isn't working yet (see 0.2).
- **DoP: there's no DoP decoder in hardware.** A DoP stream sent to hw:1,0 would just be played as PCM, which is loud noise. The player (MPD `dop no`, or our `wmplay`) must unpack DSF/DFF to native DSD_U32_LE. On SE, it must convert DSD to PCM (Sony uses 176.4k at −6 dB).
- **Remastering is not in the hi-res path.** On D0, the MD6000 is programmed as an I2S PCM pass-through (`md6000_setup_params` I2S case). PCM→DSD256 happens only when hw:1,3 is opened at 352.8k/384k, so it's strictly opt-in. For a bit-perfect player, **ignore D3** unless you want remastering.
- **Crystals:** 22.5792 MHz (44.1k family) on GPIO4_11 and 24.576 MHz (48k family) on GPIO4_12. They're switched by the codec driver inside hw_params; the codec is the I2S clock master and the SAI is a slave. A rate-family change = close and reopen the PCM with the timed mute armed.

## 2. Mixer controls, card 1 (`amixer -c 1 contents`, current values)
All are `*_EXT`, so they go through C handlers rather than regmap. **None has a dB TLV**, so ALSA and MPD see raw integers.

| Control | Range | Now | Role |
|---|---|---|---|
| **master volume** | 0-120 | 0 | **The hardware volume.** PCM: codec SDIN1/SDIN2/PLAY/PHV registers from the ovt table. DSD: MD6000 fader from ovt_dsd. **Ineffective until the tables are loaded** |
| l balance volume / r balance volume | 0-88 | 0 / 0 | Attenuation per side (×4 on S-Master) |
| master gain | 0-30 | 30 | Only sets CODEC_RECVOL (record path), not playback |
| **output device** | off, headphone, line, speaker, fixedline | off | Powers the output path. Music = `headphone` |
| **headphone amp** | normal, smaster-se, smaster-btl | smaster-se | **Selects the jack: smaster-se = 3.5 mm, smaster-btl = 4.4 mm** |
| headphone smaster se gain mode | normal, high | normal | SE gain (LG/HG table) |
| headphone smaster btl gain mode | normal, high | normal | BTL gain (LG/HG table) |
| headphone smaster gain mode | normal, high | normal | Deprecated alias of the BTL one |
| **analog playback mute** | bool | **on** | Analogue output mute. Use it around every routing change |
| analog stream mute | bool | off | |
| playback mute | bool | off | Digital PLAYVOL mute (0x33) |
| capture mute | bool | off | |
| fader mute sdin1 / sdin2 | "0"/"1" | 0 / 0 | Per-input faders (SDIN1 = D0, SDIN2 = D1) |
| timed mute / std timed mute / icx timed mute / dsd timed mute | 0-10000 ms | 0 | One-shot timed mutes to arm before stream/rate changes (anti-pop) |
| dsd remastering mute | bool | on | DSD encoder mute and MD6000 fader (the HAL never uses it) |
| dsd timed mute default | — | — | Module parameter `timed_mute_ms`: DSD64/128/256 = 80 ms |
| sound effect | bool | off | Swaps to the "effect" headroom table. Keep off |
| playback latency | normal, low | normal | Changes the crystal-switch and mute sequencing |
| jack mode | headphone, antenna | headphone | |
| **jack status se** | none, 3pin, 4pin, 5pin, antenna | none | 3.5 mm detection, read-only use |
| **jack status btl** | none, btl | none | 4.4 mm detection |
| headphone detect mode | polling, select, interrupt | interrupt | |
| standby / deep early suspend | bool | off / off | Power management |
| analog input device | off, tuner, mic, line, directmic | off | Unused |
| noise cancel * / user ambient gain / base noise cancel * / nc ignore jack state / noise cancel headphone type | various | off/0/15/other | No NC on this board (TYPE_Z) |
| debug test | 0-100 | 0 | Don't touch |

Card 0 (micfil): CH0-7 Volume 0-7 (6), Clock Source, HWVAD*, MICFIL quality and DC remover. Irrelevant.

Module parameters: `snd_soc_cxd3778gf.fade_amount=1`, `monvol_wait_ms=150`, `timed_mute_ms` (reading it logs `DSD064/128/256=80 ms`), `snd_pcm.maximum_substreams=4`, `snd.cards_limit=1`.

### Android → Linux mapping (from the HAL RE, `notes/audio-path-map.md` §3)
| Android (izm key / HAL) | Linux control |
|---|---|
| izm_master_volume | master volume |
| izm_l/r_balance_volume | l/r balance volume |
| izm_output_device = hp_se / hp_btl / none | `analog playback mute` on → `output device` headphone/off + `headphone amp` smaster-se/smaster-btl → `analog playback mute` off |
| izm_headphone_smaster_{se,btl}_gain_mode | headphone smaster {se,btl} gain mode |
| izm_high_timed_mute / izm_std_timed_mute / izm_timed_mute / dsd_timed_mute | icx / std / timed / dsd timed mute |
| izm_fader_mute_sdin1/2 | fader mute sdin1/2 |
| izm_jack_status_se/btl | jack status se/btl |
| izm_power off | master volume mute, analog playback mute, output device off |
| izm_dsd_remastering on + hp_btl | open hw:1,3 at 8fs (no control) |
| sound effect (internal) | sound effect |
| DSEE AI, DCPL, ClearPhase, VPT, EQ, Vinyl, DynamicNormalizer | userspace DSP (libIzmEffectProcessor). There's no kernel equivalent; we rebuild what we want |
| dacdat / load_sony_driver at boot | write ov/ov_dsd/tc tables to `/proc/icx_audio_cxd3778gf_data/{ovt,ovt_dsd,tct}` (**missing on Linux**) |

## 3. Device tree (live)
- `sound-cxd3778gf`: compatible `fsl,imx-audio-cxd3778gf`, model `imx-audio-cxd3778gf`, audio-cpu = sai@30c30000 (SAI3), sai@30c50000 (SAI5), rpmsg-i2s; audio-codec = i2c@30a40000/cxd3778gf; reserved memory audio@0x81000000.
- `cxd3778gf` @ i2c3 (bus 2) 0x4e, `sony,cxd3778gf`. Device ID 0x2B rev 0x02 (dmesg). `hp-debounce-interval` 50 ms, `pwm_phdly_se` 8, `pwm_phdly_btl` 3. GPIOs, all on GPIO4 (base 96):
  - power rails: au_avdd_pwr_en 0; se −2V 3, −3V 4, +2V 5; btl 5V 6, 7V 7
  - da_ldo_en 8, da_xrst 9, da_xint 10
  - osc_fs441_en 11, osc_fs480_en 12
  - **da_hp_xdet 13** (IRQ "cxd3778gf_headphone_detect", 3 edges since boot) and **hp_btl_det 14** (IRQ "cxd3778gf_btl_detect", 0)
  - hp_se_xmute 15, hp_se_mute_cp_on 16, hp_btl_mute_off 17, hp_btl_mute_on 18
- `lif_md6000_rme` @ i2c3 0x41 (`sony,lif-md6000-rme`, runtime registers) and `rme_write@0` on ecspi2 (30830000, `lattice,lifmd6000`, 20 MHz), with GPIO5 cs 13, en 3, rst 4, wkup 5. This is the one that loads the bitstream.
- SAI3: `fsl,dataline = <0 3 3>`, `fsl,dataline,dsd = <0 0xff 3>`, pinctrl `default` (cxd3778gf_hi_res_grp) and `dsd` (cxd3778gf_dsd_grp), mclk parent 22.5792 MHz. SAI5: async, dataline `<0 f f>`, 49.152 MHz, pinctrl cxd3778gf_guidance_grp.
- `ext-osc-22m` (22.5792 MHz, sclk0) and `ext-osc-24m` (24.576 MHz, sclk1) are fixed clocks used for documentation only. `rpmsg-i2s` is `sony,imx8mp-rpmsg-i2s` with LPA and a 96 MB DMA buffer.
- Other sound nodes: `sound-micfil` (active, card 0), `sound-bt-sco` (simple-audio-card, no card registered), `sound-xcvr`, `sound-hdmi` (disabled).

## 4. Modules loaded (by wm-init, in this order)
snd_soc_fsl_micfil, snd_soc_imx_micfil, snd_soc_fsl_sai, snd_soc_fsl_utils, snd_soc_bt_sco, snd_soc_simple_card(_utils), snd_soc_fsl_dsp(_audiomix), snd_soc_fsl_rpmsg_i2s, snd_soc_imx_rpmsg, **snd_soc_lif_md6000_rme**, **snd_soc_cxd3778gf**, **imx_cxd3778gf**, plus imx_pcm_dma_common, imx_sdma, imx_pcm_rpmsg, imx_i2s_rpmsg, spi_imx. `snd-soc-cxd3778gf.ko` sha256 `24b4b4ba…9c21`, vermagic 5.4.233-g7b0072644ca0-ab68.

## 5. dmesg (audio)
```
42.29 CXD3778GF: starting driver...   42.97 device ID = 0x2B, revision = 0x02
43.05 DAI_CXD3778GF_ICX <-> 30c30000.sai / STD <-> 30c50000.sai / ICX <-> rpmsg-i2s / ICX <-> 30c30000.sai mapping ok
43.07 input: imx-audio-cxd3778gf Headphone (event2: the machine driver's dummy jack, always "inserted")
41.78 Enter md6000_spi_probe
46.84 RME FW write first entry : read FW file
46.84 imx-sdma 30bd0000.dma-controller: sdma firmware not ready!
46.84 LIF_MD6000_RME spi0.0: SPI transfer failed: -22 / RME FW write failed. (retry 1..5, all fail, last at 52.12)
30.33 imx-sdma 30bd0000: Direct firmware load for imx/sdma/sdma-imx7d.bin failed with error -2 ... 32.38 using ROM firmware
61.48 cxd3778gf_put_noise_cancel_mode(): only while output_device is headphone (alsa-restore, harmless)
```
SAI3 and SAI5 IRQ counts are 0: no stream has ever run.

## 6. Jack detection
| Node | Meaning | Now |
|---|---|---|
| extcon3 (2-004e, `HEADPHONE`) | **3.5 mm SE**: `headphone_extcon_dev`, registered first. Set to 1 for 3/4/5-pin plugs, 0 for none/antenna | 0 |
| extcon4 (2-004e, `HEADPHONE`) | **4.4 mm BTL**: `headphone_btl_extcon_dev`, registered second (values 2/3 in the driver) | 0 |
| extcon5 (2-004e, `MECHANICAL`) | amp µC (ucom) status / device-check error. Not a jack | 0 |
| extcon6 (sound-cxd3778gf, `LINE-OUT`) | machine driver LINE_OUT, always 1. Not a jack | 1 |
| `jack status se` / `jack status btl` | the same information as kcontrols (se also gives 3pin/4pin/5pin/antenna) | none / none |
| GPIO4_13 / GPIO4_14 | raw detect IRQs (SE / BTL) | — |
| input event2 | dummy, always inserted. **Don't use it** | — |

**Telling the jacks apart:** extcon3 vs extcon4, or equivalently `jack status se` vs `jack status btl`. Both read 0/none now, so nothing is plugged in, or this is still to confirm with a plug (a read-only check). A udev rule or a tiny watcher on the extcon `change` uevents can drive the UCM device or `headphone amp` selection. PipeWire's JackControl needs boolean kcontrols, and these are enums.

## 7. Safe first-sound plan (nothing done yet)
**Gate 0, prerequisites; don't skip:**
- (a) Get the AM2 tables: `adb pull /vendor/usr/share/audio_dac/` from Android (slot b), plus `/vendor/bin/load_sony_driver` and `dacdat` to learn which file and region AM2 uses (icx1298, wampy's `dacdat auto <product> <modelid> <region>`). Alternatively, read the vendor image read-only from `super`.
- (b) Write `ovt`, `ovt_dsd` and `tct` with `dd` into `/proc/icx_audio_cxd3778gf_data/`. That's volatile, so it's reversible by rebooting. Read them back and check, for example, that SE_LG vol 1 is much quieter than vol 60.
- (c) For D0/DSD/D3 only: the FPGA fix (sdma firmware in the ramdisk). That needs a flash, so the owner's OK.

**Test tone** (generated on the device, no sox needed): 1 kHz, −40 dBFS (amplitude 328/32767), 2 s, 44.1 kHz, S16_LE, stereo, 20 ms fade in/out:
```
python3 - <<'P'
import math,struct,wave
r,f,n=44100,1000,2*44100; a=10**(-40/20)*32767
w=wave.open('/home/<user>/tone_1k_m40_441.wav','wb'); w.setnchannels(2); w.setsampwidth(2); w.setframerate(r)
fr=bytearray()
for i in range(n):
    g=min(1,i/882,(n-1-i)/882); s=int(round(a*g*math.sin(2*math.pi*f*i/r))); fr+=struct.pack('<hh',s,s)
w.writeframes(bytes(fr)); w.close()
P
```
**Mixer sequence**: headphones *off the ears* / IEMs out, a cheap headphone first, and the jack confirmed with `jack status se|btl`:
```
C='amixer -q -c imxaudiocxd3778 cset'
$C name='analog playback mute' on
$C name='master volume' 0
$C name='sound effect' off
$C name='headphone smaster se gain mode' normal      # btl: 'headphone smaster btl gain mode' normal
$C name='playback latency' normal
$C name='output device' headphone
$C name='headphone amp' smaster-se                    # 4.4 mm: smaster-btl
$C name='master volume' 5                             # only meaningful once tables are loaded; start at 1-5
$C name='std timed mute' 200                          # D1; use 'icx timed mute' 200 for D0
$C name='analog playback mute' off
```
**Play:**
1. D1 first (no FPGA): `aplay -D hw:imxaudiocxd3778,1 /home/<user>/tone_1k_m40_441.wav`
2. After the FPGA fix, D0 (bit-perfect): `aplay -D hw:imxaudiocxd3778,0 tone_1k_m40_441.wav`
3. Then the same on 4.4 mm with `smaster-btl`.
4. DSD only after that: a short −20 dB DSD64 DSF through `player-audio/src/wmplay -j btl -v 5` → DSD_U32_LE 88200 on hw:1,0.

**Afterwards:** `analog playback mute` on, `master volume` 0, `output device` off. Keep a copy of `alsactl store -f /tmp/before.state` from before the test for restoring.

## 8. Pop / loud-output risks
- **Empty volume tables:** level is unknown and doesn't follow `master volume`; even volume 0 isn't mute on SE/BTL (only the OFF table is). Gate 0 is mandatory.
- Changing `headphone amp` or `output device`, or enabling the BTL 5 V/7 V or SE ±2/3 V rails, while unmuted: always wrap with `analog playback mute`, like the HAL does.
- Rate-family switches (crystal change) and first stream open: arm `icx/std/dsd timed mute` first, and close/reopen per family.
- **DoP or wrongly packed DSD sent as PCM = full-scale noise.** Never send DoP. Bit order matters (DSF is LSB-first, so bit-reverse into U32_LE MSB-first).
- `headphone smaster * gain mode high` and BTL are both louder: test SE normal-gain first.
- PlayVol 0x00 is the loudest code. Anything that writes raw tables (wampy-style editors) can produce full-scale output. Validate tables before writing them.
- `alsa-restore` at boot re-applies the last saved state. Make sure what's saved is muted (`output device off`, `analog playback mute on`, `master volume 0`), which is the case now.
- Sending D0/D3 audio without the FPGA programmed: behaviour unknown (likely silence or I2C errors). Avoid until it's fixed.

## 9. Capstan audio routing helper (interface for the UI)

`capstan-audio-route` is the single owner of the CXD3778GF output route and
`master volume`. It runs as a systemd system service
(`/usr/bin/capstan-audio-route daemon`, unit
`capstan-audio-route.service`), watches the headphone jacks, and applies a
mute-safe switch. The session user (group `audio`) talks to it without root.

Do not write the mixer from the player, MPD, or Hyprland: change volume and
mute through this helper (or the volume keys, which already call it). MPD
should open the PCM only; keep its mixer off.

### Jack detection

Read-only; never written.

| Source | 3.5 mm SE | 4.4 mm BTL |
|---|---|---|
| kcontrol `jack status se` | `none`, `3pin`, `4pin`, `5pin`, `antenna` | — |
| kcontrol `jack status btl` | — | `none`, `btl` |
| extcon (cxd3778gf i2c `2-004e`) | first HEADPHONE extcon (`extcon3`) | second HEADPHONE extcon (`extcon4`) |

A 3.5 mm plug is present when `jack status se` is `3pin`, `4pin` or `5pin`.
`antenna` is not treated as headphones. A 4.4 mm plug is present when
`jack status btl` is `btl`. If both are inserted, **4.4 mm (BTL) wins**.
The machine driver's dummy input `imx-audio-cxd3778gf Headphone` is always
"inserted" and must not be used.

The helper listens for extcon `change` uevents (50 ms driver debounce, plus
80 ms in userspace) and also polls the kcontrols every 2 s.

### Routes applied (gain follows the stored preference, default `normal`)

| Selection | `output device` | `headphone amp` | gain control |
|---|---|---|---|
| 3.5 mm / `se` | `headphone` | `smaster-se` | `headphone smaster se gain mode` = stored (`normal` or `high`) |
| 4.4 mm / `btl` | `headphone` | `smaster-btl` | `headphone smaster btl gain mode` = stored (`normal` or `high`) |
| nothing / `off` | `off` | left unchanged | — |

Every switch is mute-safe:

1. `analog playback mute` on
2. `master volume` 0
3. change the route (`sound effect` is also forced off)
4. `std timed mute` 200
5. unmute and restore `master volume` **only if** a route is active and the user has not muted

Hardware volume is never raised above the stored user level. On boot it
starts at 0; if a jack is already present the stored level is then applied
inside the wrap above.

### Unplug pause

When the route goes from a live output (`se` or `btl`) to `off` (headphones
pulled out, or `route off`) while MPD is playing, the helper sends MPD
`pause 1` (loopback 127.0.0.1:6600, 0.3 s timeout) **before** step 1 above,
like Sony's own player. Without it MPD stayed in `play` writing to a closed
output: the time froze and play had to be pressed twice after re-plugging.
Plugging back in never resumes playback. The same pause happens when the
service starts with no live output. It is skipped if MPD has an enabled output
other than `bitperfect` and `dsp` (a Bluetooth or USB output does not depend
on the jack). If MPD is down or slow, the helper logs `MPD unavailable` and
routes as before. The jack control names come from
`/usr/share/capstan/device.json` (`outputs[].jack_control`), with the AM2's
names as the fallback.

### CLI

```
capstan-audio-route vol up|down|set N|get|mute|unmute|status
capstan-audio-route route auto|se|btl|off
capstan-audio-route gain normal|high|get
```

`up` / `down` take an optional step count (default 1). The same words also
work without the `vol` prefix (`capstan-audio-route status`, etc.).

| Command | Effect |
|---|---|
| `vol up` / `vol down` | step the stored level; hardware follows only when a route is active and not user-muted |
| `vol set N` | set 0–120, **capped at 60 until a route is active** |
| `vol get` | print the stored user volume (one integer) |
| `vol mute` / `vol unmute` | user mute; unmute is refused unless a route is active |
| `vol status` | JSON on stdout (same object as the status file, plus `"ok"`) |
| `route auto` | follow the jacks (default; not persisted across restart) |
| `route se` / `route btl` / `route off` | manual override, mute-safe; useful for a listening test |
| `gain normal` / `gain high` | mute-safe change of the *active* route's `headphone smaster {se,btl} gain mode` (mute, change, `std timed mute` 200, unmute). Persisted in `/var/lib/capstan/gain` and reused on the next route apply. If no route is active, the value is stored only. |
| `gain get` | print the stored preference (`normal` or `high`) |

Volume keys (evdev 115 / 114) are handled by `capstan-input`: 1 step on press,
then a hold repeat of 2 steps per 100 ms after a 250 ms delay. The hold
switch still locks the keys (no volume change, existing "Hold ON" notice).
Volume needs no OSD event of its own: `capstan-osd` watches this status
file, which is rewritten atomically (write `audio.json.tmp`, then rename)
after every change. Media keys and hold-switch changes are a separate
event file; see [INPUT.md](INPUT.md).

### Status JSON

Printed by `vol status`, and always mirrored to `/run/capstan/audio.json`
(mode 644, rewritten after every change). Stable keys:

```json
{
  "ok": true,
  "route": "off",
  "route_mode": "auto",
  "jack_se": "none",
  "jack_btl": "none",
  "output_device": "off",
  "headphone_amp": "smaster-se",
  "gain": "normal",
  "gain_se": "normal",
  "gain_btl": "normal",
  "volume": 0,
  "user_volume": 20,
  "volume_cap": 60,
  "muted": true,
  "user_mute": false,
  "analog_playback_mute": true,
  "active": false
}
```

| Field | Meaning |
|---|---|
| `route` | last applied route: `off`, `se`, or `btl` |
| `route_mode` | `auto` or a manual override |
| `jack_se` / `jack_btl` | raw kcontrol values |
| `volume` | hardware `master volume` (0–120) |
| `user_volume` | stored preference |
| `volume_cap` | 60 when idle, 120 when a route is active |
| `muted` | analog mute, or user mute, or no active route |
| `user_mute` | the sticky user mute flag |
| `gain` | stored preference, `normal` or `high`, applied to the active route |
| `gain_se` / `gain_btl` | live kcontrol values |
| `active` | output path is on |

### State files

| Path | Role |
|---|---|
| `/var/lib/capstan/volume` | persisted user level, one integer, default **20** if the file is missing |
| `/etc/capstan/audio.conf` | `[volume] startup_cap` (default **60**, 0 = off): when a route comes up (boot, plug-in, 3.5 ↔ 4.4 mm) a stored level above it is lowered to it first, so a level left high for one pair of headphones never greets the next |
| `/var/lib/capstan/muted` | `0` or `1`, the user mute flag |
| `/var/lib/capstan/gain` | `normal` or `high`, default **normal** if the file is missing |
| `/run/capstan/audio.json` | live status JSON (not persisted) |
| `/run/capstan/audio.sock` | UNIX socket, `0660 root:audio`. The CLI uses this; `capstan-input` does too |

Unprivileged access is the socket (group `audio`). If the daemon is down,
The `capstan` group also has a NOPASSWD sudoers rule limited to
`/usr/bin/capstan-audio-route`, and the binary then talks to the
mixer directly.

### Listening test (after this helper is running)

No flash, no reboot. End muted. Volume 20 is about −53.5 dB; 30 is about
−47 dB and was "low but hearable" with a −20 dBFS tone. Keep headphones off
the ears for the first tone.

```bash
# 1. Confirm the helper and that nothing has been forced
capstan-audio-route vol status

# 2. Plug in 3.5 mm. Status should flip to route=se, active=true.
#    Hardware volume becomes the stored level (20 on a fresh install).
#    Or, without relying on the jack:
capstan-audio-route vol set 0
capstan-audio-route route se
capstan-audio-route vol set 20          # only after mute/status look right

# 3. A short quiet tone on the plain SAI5 path, then the bit-perfect path:
#    (reuse the existing -40 dBFS 1 kHz / -20 dBFS files under /home/<user>)
aplay -D hw:imxaudiocxd3778,1 /tmp/tone_1k_m40_441.wav
aplay -D hw:imxaudiocxd3778,0 /tmp/tone_1k_m40_441.wav

# 4. Optional: 4.4 mm, once a balanced cable is available
#    capstan-audio-route route btl     # or just plug it in (BTL wins if both)

# 5. Always end muted, volume 0, output off:
capstan-audio-route vol set 0
capstan-audio-route route off
# or unplug, then:
capstan-audio-route route auto
capstan-audio-route vol status
# Check: analog playback mute on, master volume 0, output device off.
```

To hand volume back to the jacks after a manual `route se|btl|off`, run
`capstan-audio-route route auto`.

## 10. Native DSD: findings and a quiet test plan (15 Nov 2026, read-only)

Done over SSH with nothing played and the mixer untouched (before and after: `output device` off,
`analog playback mute` on, `master volume` 0). The only device access was opening hw:…,0 and hw:…,3
for `snd_pcm_hw_params_any` + `hw_refine` (no hw_params set, nothing written; probe:
the probe script). No holder of `/dev/snd/pcmC1D*` existed (MPD paused, device closed).
This kernel has no per-PCM procfs (`/proc/asound/card1` only has `id`).

### What the hardware path accepts (hw:imxaudiocxd3778,0, bit-perfect, SAI3 → MD6000 → codec)
- Formats: S16_LE, S24_LE, S32_LE, **DSD_U8, DSD_U16_LE, DSD_U32_LE**; DSD_U32_BE rejected (-22). 2 ch only.
- Rates (machine ∩ codec lists): 11025 … 384000 and 2822400. Every DSD format accepts 44.1k–384k.
- The codec reads the DSD rate from the ALSA **frame rate**: 88200 = DSD64, 176400 = DSD128,
  352800 = DSD256 (`dsdif_fs_change`). So DSD64 must be sent as **DSD_U32_LE @ 88200**, DSD128 as
  DSD_U32_LE @ 176400. DSD_U8/U16 at other rates would be mis-clocked.
- The FPGA is programmed since boot-v4 (`RME FW write success`), so the D0 DSD path is now possible.
- hw:…,3 (DSD remastering, PCM→DSD256 in the MD6000): 352800/384000 only. Not involved in native DSD.

### 3.5 mm (SE) vs 4.4 mm (BTL)
- Native DSD on **SE plays silence by design**: `get_table_index()` returns `MASTER_VOLUME_TABLE_OFF` for
  any DSD stream unless the amp is `smaster-btl`; the DSD tables (`ovt_dsd`) exist for BTL only
  (DSD64/128/256 × LG/HG). Sony's own spec matches: native DSD on the balanced jack only; on 3.5 mm
  DSD is converted to PCM. **So no, an audible native-DSD test needs the 4.4 mm cable.**
- What *can* be tested on 3.5 mm: (1) the native path running end to end (stream opens, DSD_ENABLE set,
  no errors) while the output stays muted by the OFF table — a safe "silent" functional test; and
  (2) DSD files audibly via MPD's DSD→PCM conversion.

### The DSD files
11 DSF files, all 2 ch, 1-bit LSB-first, block 4096: 2 × DSD64 (2.8224 MHz: Adam Agee & Jon Sousa,
Elephant Revival) and 9 × DSD128 (5.6448 MHz: Patricia Barber, *Clique!*). No DFF, no DSD256.

### MPD (capstan-mpd 0.24.19, `-Ddsd=true`, dsf + dsdiff decoders)
- Current output (the UI's `~/.config/mpd/mpd.conf` includes `/usr/share/capstan/mpd/outputs.conf`):
  `hw:imxaudiocxd3778,0`, `dop "no"`, `auto_* no`, `mixer_type none`, and `allowed_formats` as below.
  `dop no` is right: there is **no DoP decoder** in this hardware; DoP would be played as loud PCM noise.
  Never enable DoP here.
- **Bug found (stock MPD):** for native DSD MPD tries `DSD_U8` first, and this PCM accepts DSD_U8. DSD64
  would open as DSD_U8 @ 352800, which the codec clocks as **DSD256**; DSD128 asks 705600, `set_rate_near`
  lands on 384000. Fix built, not installed: **capstan-mpd 0.24.19-2** with
  `0001-alsa-prefer-DSD_U32-over-DSD_U8.patch` (tries DSD_U32_LE first → 88200 / 176400). Package in
  `packages/capstan-mpd/` and staged on the device in `/var/lib/am2-backups/pkgs/`. Installing it
  restarts MPD (the UI's service), so it waits for their go-ahead.
- SE needs DSD-to-PCM. The CXD3778GF opens a native DSD stream on the 3.5 mm jack but then refuses it
  (`dsdif_pass_change(): Cannot use DSD native by SE because of cxd3778gf's hardware limitation`) and
  the jack is silent. Sony's software converts DSD to PCM on SE; Capstan does the same. MPD's dsd2pcm
  emits S24_P32 at one PCM sample per DSD byte (MPD counts DSD in bytes, not bits): 352800 Hz for DSD64,
  705600 Hz for DSD128. 705.6 kHz is not a rate this DAC takes (max PCM 384 kHz), so DSD128 is then
  resampled 705.6 to 352.8 kHz. The bitperfect output ships with

  `allowed_formats "352800:32:2 *:16:* *:24:* *:32:* *:f:*"`

  MPD's BestMatch (first matching mask, else the first entry; `AlsaOutputPlugin.cxx`, `AudioFormat::MatchMask`)
  leaves every 16/24/32-bit and float PCM format unchanged and sends unmatched DSD to 352.8 kHz / 32
  (a lossless pad from dsd2pcm's S24_P32). Confirmed on the device: DSD128 plays as 352.8 kHz / 32, with
  MPD at about 75% of one core.

- Native DSD on 4.4 mm (BTL) is **off by default** until a supervised cable test has passed
  (`/etc/capstan/audio.conf` `[dsd] native_btl = off`). `capstan-sys dsp dsd-native btl` turns the hook
  on; capstan-sys then clears `allowed_formats` at runtime (`outputset`, next device open) only while
  `jack status btl` is `btl`. capstan-audio-route calls `capstan-sys dsp dsd-apply` on a jack change;
  `dsp restore` does the same at MPD start. Unplugging, or `dsp dsd-native off`, puts the conversion
  list back. Status: `dsd_mode` is `pcm` or `native`; `dsd` stays true for a DSD source even after
  conversion. Do not enable the hook without a 4.4 mm cable test.

- DSD on the 3.5 mm jack is quieter than PCM at the same volume number if you leave the converter's
  level alone: MPD's dsd2pcm maps 0 dB SACD (50% modulation) to −6 dBFS. Sony's stock player offers
  "Gain during DSD playback" at 0 dB or −3 dB, and ships at **−3 dB**, which is 3 dB louder than
  MPD. `/etc/capstan/audio.conf` `[dsd] pcm_gain_db = 3` (0 = off, max 6) matches that factory
  level. `capstan-sys dsp dsd-gain <dB>|off` changes it. The boost runs only when the source is DSD
  and `dsd_mode` is `pcm`, through capstan-dsp with the existing −1 dBFS limiter, so peaks cannot
  clip. PCM, and native DSD on 4.4 mm, stay bit-perfect. Status field: `dsd_gain_db`.

- **Switching outputs at a DSD <-> PCM track change** (capstan-sys 0.1.0-15). The dsp guard
  (`capstan_dsp.Dsp.guard_loop`) waits on `idle player output` and moves MPD between `bitperfect` and
  `dsp` when the source changes. MPD reopens its output for the new format at the same moment; an
  output enabled during that reopen made `MultipleOutputs::Open` throw the generic "Failed to open
  audio output", and `Player::OpenOutput` then pauses MPD with the error still set (`pause 0` does
  not clear it; only play/seek or `clearerror` do). Seen on 16 Nov 2026 at 23:08:37, 23:21:14 and
  23:31:03 and on 17 Nov at 12:25:04 and 12:43:05 (WET), every one a .dsf/.flac boundary; DSD -> DSD and PCM -> PCM
  changes never failed. The guard now pauses, switches, `clearerror`s and resumes, checking that the
  elapsed time moves. An output-error pause with a live route is resumed (budget 3/min); a pause
  without an error (player, unplug) is left alone. Journal lines start with `dsp guard:`.

### Proposed quiet tests (headphones off the ears first; end muted)
A. **Silent native-DSD path check on 3.5 mm** (after capstan-mpd -2 is installed; no sound expected):
   1. `capstan-audio-route vol set 0`, plug 3.5 mm, `capstan-audio-route vol status` (route=se).
   2. In MPD, `outputset 0 allowed_formats ""`, play the DSD64 Elephant Revival track 5 s, stop.
   3. Expect: MPD log `format=DSD_U32_LE`, 88200 Hz; dmesg shows the SE limitation line once; codec
      read-back (`build/audio-debug/am2-probe.py`, read-only I2C) shows DSD_ENABLE bit0 = 1 and the OFF
      table (PHV mute) — i.e. silent. Any audible output here = stop and investigate.
B. **Audible DSD on 3.5 mm via PCM conversion** (the shipped default):
   1. Leave `allowed_formats` at the shipped list (or `capstan-sys dsp dsd-apply`).
   2. `capstan-audio-route vol set 20` (about -53.5 dB) only after status shows route=se, then play DSD64 for
      10 s; then a DSD128 track (watch CPU: libsamplerate on the 705.6 to 352.8 resample).
   3. Expect MPD `format=S32_LE` 352800 Hz. Then `vol set 0`, `route off` / unplug.
C. **Native DSD audible** only on 4.4 mm (balanced cable): same as A with route=btl and vol 5→20, DSD64 then
   DSD128, starting at the lowest volume; `dsd timed mute` is applied by the driver (80 ms).
Always finish with `capstan-audio-route vol set 0` + `route off` (or `route auto` after unplugging) and
check `analog playback mute` on, `master volume` 0, `output device` off.

## 11. ReplayGain, the DSP path and the sidecar format

### MPD configuration (for the UI's `~/.config/mpd/mpd.conf`)
Replace the file's own `audio_output` blocks with two includes:

```
include "/usr/share/capstan/mpd/outputs.conf"
include_optional "/var/lib/capstan/mpd/replaygain.conf"
include_optional "/etc/capstan/mpd/bluetooth.conf"
```

The third line adds the disabled `bluetooth` output (capstan-bluealsa 5.0.0-5; [RADIO.md](RADIO.md), "Bluetooth audio").

`outputs.conf` (capstan-audio) defines **`bitperfect`**, the direct output
(`hw:imxaudiocxd3778,0`, `mixer_type none`, `dop no`, `auto_* no`,
`allowed_formats "352800:32:2 *:16:* *:24:* *:32:* *:f:*"`) and the default,
and **`dsp`**, a pipe output (`format "*:32:2"`, disabled by default) into `capstan-dsp`. Exactly one is enabled;
`capstan-sys dsp ...` switches them (docs/SYSTEM.md §8). The UI should address outputs by name, not by index, and
leave enabling/disabling them to capstan-sys. `replaygain.conf` is written by capstan-sys
(`replaygain`, `replaygain_preamp`, `replaygain_missing_preamp`, `replaygain_limit "yes"`).

### ReplayGain and bit-perfect
- With `replaygain "off"` MPD's replay-gain filter is a no-op: the volume factor is unity and the PCM is passed
  through unchanged. Combined with `mixer_type none` on the output there is no software volume either, so
  **mode off is bit-identical**. Nothing in the current UI mpd.conf (`mixer_type none`, no `replaygain`, no
  `volume_normalization`) breaks that; the packaged `/etc/mpd.conf` (capstan-mpd) has no outputs, mixer or
  replaygain settings at all. `tests/test_dsp.py` checks both files.
- With a mode on, MPD scales the samples in software (`replay_gain_handler` defaults to `software` with
  `mixer_type none`); that is a 32-bit multiply, not bit-perfect, and works on either output.
- `replaygain_limit "yes"` keeps the gain from pushing a track's peak above full scale.
- The mode is set live (`replay_gain_mode`); preamp and fallback are config-only, so changing them restarts MPD
  and is refused while it plays.

### The DSP path
`capstan-dsp` (packages/capstan-dsp) runs: headroom pre-gain (minus the largest EQ boost) → EQ → DC Phase
Linearizer → Dynamic Normalizer → limiter (−1 dBFS, no soft clip), then writes S32_LE to the same hw device at
the stream's own rate (above the DAC's 384 kHz, e.g. DSD128 converted to 705.6 kHz PCM, it first halves the rate
with halfband FIRs, so the chain and the device run at 352.8 kHz; packages/capstan-dsp/README.md). Effects are plugins: Capstan's own EQ and the limiter in capstan-dsp, the player's own
DC Phase Linearizer, EQ and Dynamic Normalizer in capstan-effects-am2 (its README explains each). With no
effect on, S32 passes through bit for bit. **DSD never takes the DSP path**: the capstan-sys daemon moves MPD to
`bitperfect` as soon as a DSD track starts and back to `dsp` at the next PCM track.

**DSEE Ultimate** (`capstan-sys dsp dsee on|off`, plugin `dsee-am2` in capstan-effects-am2) runs before all of
that as capstan-dsp's source stage, with the player's own library and model taken from the owner's firmware
(docs/VENDOR-FILES.md). It follows the player's rules: 44.1/48 kHz stereo tracks only, any bit depth; lossy ones
get the restoration model for their codec and bitrate, lossless ones are only upscaled; hi-res, 32 kHz and below,
and DSD are left alone. While it processes a track the device runs at 4× the stream rate (176.4/192 kHz); a track
it doesn't process plays at its own rate, bit-perfect. The host learns where each track starts from capstan-mpd's
0004 patch (a control pipe with byte offsets) and asks MPD for the track's format and bitrate. Latency is about
36 ms; a seek restarts it from silence; codec changes between tracks crossfade over 20 ms. `dsp status` reports
`dsee: {enabled, active}`, `active` meaning the current track is being processed.
CPU: about 80 % of the DSEE path is the vendor library itself (lossy models about 1.8× the lossless upscaler);
the profile and `tests/dsee-prof.c` are in packages/capstan-effects-am2/README.md ("CPU").

Known limits: the switch between outputs reopens the device (a short gap), which is why turning the first effect
on while playing is refused; a forced DSD switch happens just after the track has started.

### `.capstan-replaygain` sidecar (capstan-mpd 0.24.19-3)
For files without ReplayGain tags (formats or libraries where writing tags isn't wanted), a sidecar file in the
album directory carries the values. MPD reads it only when ReplayGain is enabled, only for local files, and only
when the file has no APE ReplayGain; ReplayGain tags read by the decoder plugins are submitted later and win.

Format: UTF-8, tab-separated, one file per line, written atomically (temp file + rename):

```
#capstan-rg 1
01 Intro.flac	-6.52	0.988312	-7.10	0.999969
02 Song.flac	-8.01	1.000000		
```

- The first line must be exactly `#capstan-rg 1`; anything else (another version, trailing space, no header)
  and the whole file is ignored.
- Every line has exactly five tab-separated fields: `filename`, `track_gain_db`, `track_peak`, `album_gain_db`,
  `album_peak`. A line with more or fewer fields is ignored. An empty field means "not set".
- `filename` is the basename, raw UTF-8, matched byte for byte (no normalisation, no case folding).
- Gains in dB with 2 decimals, peaks linear (1.0 = full scale) with 6 decimals. The decimal separator is always
  `.`, parsed independently of the locale; a comma decimal makes the line invalid. A leading `+` is accepted.
- The first matching line wins.

Tests: `packages/capstan-mpd/tests/test_capstan_replaygain.cxx` (unknown version, 3/4/6-field lines, comma
decimal, empty fields, UTF-8 names, header variants, a `de_DE` locale) and the scripted MPD check in
`tools/dev/mpd-replaygain-check.sh` (an untagged sine FLAC: gain applied from the sidecar, bit-identical output
with mode off, tags taking precedence, an unknown header ignored). MPD will not start under qemu-user (its
startup check sees qemu's own threads), so run the check natively: on the player, or against a host build of the
patched source with `PATH=<build dir>:$PATH tools/dev/mpd-replaygain-check.sh`.

On-device scanning: `capstan-rg-scan` (capstan-library-sync 0.6.0-5, `capstan-library-rg.timer`) writes
these sidecars while the player is charging or plugged in, at idle priority, and never writes tags into
the audio files. A pass stops if you unplug, including mid-track, and defers while the low-power output
is playing. ReplayGain 2.0 / BS.1770-4, −18 LUFS reference; album gain uses the standard double-gated
loudness over all of the album's 400 ms blocks. The stored peak is a **sample peak**, not a true peak, so
`replaygain_limit "yes"` (already the capstan-sys default) cannot catch every inter-sample clip. The
scanner does not change the volume path, the DAC tables, or CEW. Default ReplayGain mode stays off until
you turn it on. `rg = no` in `library-sync.conf` disables it. New albums noticed by library-sync (NAS /
Auto-Import or any other import into the library) are queued and scanned at once if the player is charging,
otherwise at the next charge, through the same idle-priority unit.


## 12. Bluetooth output (capstan-bluealsa 5.0.0-4, capstan-audio 0.1.0-9)

Bluetooth is a third MPD output next to `bitperfect` and `dsp` ([RADIO.md](RADIO.md), "Bluetooth audio"). The codec
policy is **LDAC > aptX HD > aptX > AAC > SBC**, picked on each A2DP connection by `capstan-bt-codec`
(`/etc/capstan/bluetooth.conf`). With `auto_switch = yes` MPD switches to `enable only bluetooth` on connect (it never
starts playing), and with `pause_on_disconnect = yes` a disconnect pauses MPD before it returns to `bitperfect`, so
playback never lands on the jack by surprise.

While MPD's `bluetooth` output is enabled and `/run/capstan/bluetooth.json` says connected, `capstan-audio-route`
changes the headphone's AVRCP absolute volume (UI 0..120 -> 0..127, `bluealsactl volume|mute`) for `vol up|down|set`,
`mute` and `unmute`. The DAC volume, `user_volume`, the startup cap and the tables are untouched; `{"target":"wired"}`
forces the DAC. The audio-route start-up pause (§9, "Unplug pause") is skipped for the same reason.

`audio.json` in that mode: top-level `route` is `bluetooth`, `active` is true, and `volume`, `volume_cap` (120),
`muted` and `user_mute` are the headphone's; the DAC's own values are under `wired`; `user_volume` stays the DAC's.
Extra keys: `volume_target`, `bt_device`, `bt_name`, `bt_volume`, `bt_volume_raw`, `bt_muted`. In wired mode the file is
unchanged and has no `wired` key.
