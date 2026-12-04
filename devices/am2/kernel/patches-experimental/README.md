# Experimental AM2/ZM2 Kernel Patches (Opt-In)

Patches in this directory are **not** applied automatically by `build-kernel.sh`
until verified on hardware:

1. **`0001-fsl-sai-dsd-msb-first.patch`** (Sony 5.4 kernel):
   - Switches i.MX8MP SAI3 PDM/DSD transmission from LSB-first (`MF=0, FBT=0`) to
     standard ALSA `DSD_U32_LE` MSB-first (`MF=1, FBT=31`), with a runtime
     `snd_soc_fsl_sai.dsd_msb_first` toggle for on-device A/B verification.
   - **On Capstan's 6.18 kernel (`lf-6.18.37`):** upstream `fsl_sai.c` already
     sends PDM/DSD MSB-first by default; simply remove `fsl,pdm-lsb-first;` from
     `&sai3` in `imx8mp-icx1298.dts`.

2. **`0002-bq25898-direct-dc-mode.patch`** (Sony 5.4 & 6.18 `bq25898_icx_charger.c`):
   - Exposes a read/write `direct_dc` sysfs attribute (default `0`). When set to
     `1`, masks `CHG_CONFIG` so VBUS powers the system directly while battery
     charging pauses and the battery stays connected as backup.
