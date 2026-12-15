# Capstan 6.18 kernel patches

These patches target NXP's linux-imx tag `lf-6.18.37-2.1.0` (the NXP 6.18.37
release; there is no tag named exactly `lf-6.18.37`). They add support for the
Sony Walkman NW-WM1AM2 / NW-WM1ZM2 (ICX1298). The patches are GPL-2.0, like
the kernel they apply to. This directory is not a kernel tree: NXP's source
already lives at [github.com/nxp-imx/linux-imx](https://github.com/nxp-imx/linux-imx).

The series is the `capstan618-38` branch: 67 commits on that tag, including a
BC1.2 re-run at gadget pull-up, configurable f_uac2 streaming alt-setting names, a sleeping (not
busy-waiting) samsung-dsim video check, `cyttsp5` boot reset-sentinel/sysinfo retry hardening,
USB-C dock suspend current retention (`bq25898_icx_charger`), Cortex-M7 `rpmsg-audio-channel`
cold-boot auto-loading, ATF-managed `fsl,imx8m-pm-domain` power domains (all 19 domains),
automatic `400 MT/s` DDR (`FSP1`) / `100 MHz` GIC `busfreq` scaling, M7 LPA `deep` sleep
(`SYS_PLL1`/`SYS_PLL2`/`dram_alt` retention + unflipped `rpmsg-i2s` DAI clock flags), and
full-off `cxd3778gf` idle standby by default.

| Path | What it is |
|---|---|
| [patches/](patches/) | 67 patches, applied in order with `git am` |
| [dts/](dts/) | Board DTS (the source of truth after the patches; five files) |
| [config/capstan618.fragment](config/capstan618.fragment) | Config fragment merged on top of `imx_v8_defconfig` |
| [config/capstan618_defconfig](config/capstan618_defconfig) | Full defconfig from that merge |
| [fetch-and-apply.sh](fetch-and-apply.sh) | Shallow-clone the NXP tag and apply the patches |

## Fetch and apply

From the Capstan repo root, clone into a directory *outside* this repository:

```sh
kernel/fetch-and-apply.sh ../linux-imx
```

The script checks that the five files in `dts/` match the tree after `git am`.
It does not build the kernel.

To configure a build afterwards, merge the fragment:

```sh
mkdir -p ../kobj-618
KCONFIG_CONFIG=../kobj-618/.config ARCH=arm64 \
  ../linux-imx/scripts/kconfig/merge_config.sh -O ../kobj-618 -m \
  ../linux-imx/arch/arm64/configs/imx_v8_defconfig \
  kernel/config/capstan618.fragment
```

`CONFIG_EXTRA_FIRMWARE` embeds `imx/sdma/sdma-imx7d.bin` (from linux-firmware).
Set `CONFIG_EXTRA_FIRMWARE_DIR` at build time to a directory that contains
that file at `imx/sdma/sdma-imx7d.bin`. The fragment leaves the directory
unset on purpose.
