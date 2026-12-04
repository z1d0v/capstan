# Vendor files

A few files Capstan needs are Sony's and can't be redistributed. They're never in this repository, in a package
or in a published image. Each owner copies them from their own device.
`tools/vendor/vendor-files.sha256` lists them with their sha256 for firmware 1.09.00, and
`tools/vendor/check-vendor-files.sh DIR` checks a copy against it, and `tools/vendor/capstan-firmware-extract` makes one.

| File(s) | Used by | Without it |
|---|---|---|
| `dsd_rme_fw.bit` (MD6000 FPGA) | initramfs (`devices/am2/mkbootimg.sh`, `FIRMWARE_DIR`) and `/usr/lib/firmware` | no DSD playback and no "remaster" path; PCM still works |
| `ov_1298*.tbl`, `ov_dsd_1298*.tbl`, `tc_1298.tbl` | `capstan-dac-tables` → `/var/lib/capstan/dac/` | the driver's volume tables stay empty: the service is skipped and volume control doesn't work properly |
| `cyttsp5_fw.bin` | touch controller driver (firmware loader) | not tested without it |
| `qwlan30.bin`, `otp30.bin`, `utf*.bin`, `bdwlan30*.bin` | Wi-Fi (QCA9377) | no Wi-Fi |
| `wlan/qcom_cfg*.ini` (driver settings, `/vendor/firmware/wlan/` on stock) | Wi-Fi: wlan.ko reads `wlan/qcom_cfg_0<model>0<n>.ini` at load | wlan.ko fails to start |
| `wlan.ko` (Sony's stock qcacld module; it can't be rebuilt from the public source) | Wi-Fi, in `/usr/lib/modules/<krel>/extra/stock/`, loaded by `capstan-sys wifi on` ([RADIO.md](RADIO.md)) | no Wi-Fi |
| `nvm_tlv_3.2.bin`, `rampatch_tlv_3.2.tlv` | Bluetooth (`capstan-bt-uart`, capstan-radio) | no Bluetooth |
| `libIzmEffectProcessor.so`, `DseeAi_ICX1293.bin`, `DseeAi_ICX1293.dcfg` (optional) | DSEE Ultimate (`dsee-am2` in capstan-effects-am2) → `/var/lib/capstan/vendor/dsee/` | no DSEE Ultimate: the setting isn't offered; everything else works |
| `vinylcoeff.csv` (optional, `/vendor/etc/` on stock) | Vinyl (`vinyl-am2` in capstan-effects-am2, the Vinyl Processor sound adjustment) → `/var/lib/capstan/vendor/vinyl/` | no Vinyl Processor (`dsp vinyl` exits 4); everything else works |

On the stock Android system the firmware is under `/vendor/firmware` and the DAC tables are under
`/vendor/usr/share/audio_dac`. DSEE Ultimate's library is `/system/lib64/libIzmEffectProcessor.so` and its model
and config are in `/vendor/etc/`. Android's `dacdat` writes the tables into `/proc/icx_audio_cxd3778gf_data` at boot,
and `capstan-dac-tables` does the same.

## Getting them

`tools/vendor/capstan-firmware-extract` copies the files out of your own player's firmware and checks each one
against the manifest. It matches files by content, so folder names in your dump don't matter, and writes them to
a folder laid out like the target root. It never writes to the source, refuses an output folder inside this
repository, and ships nothing but the manifest.

```sh
# from a device dump (adb pull of /vendor/firmware and /vendor/usr/share/audio_dac, or a backup of them)
tools/vendor/capstan-firmware-extract ~/walkman-dump ~/capstan-vendor
# from a vendor partition image (ext4 or EROFS, raw or Android sparse)
tools/vendor/capstan-firmware-extract vendor_a.img ~/capstan-vendor
# from a super image, or read-only from the player's own super partition on a running Capstan system
tools/vendor/capstan-firmware-extract super.img ~/capstan-vendor
sudo tools/vendor/capstan-firmware-extract /dev/disk/by-partlabel/super ~/capstan-vendor
```

| Source | Notes |
|---|---|
| directory, `.tar`, `.tar.gz`, `.tar.xz`, `.zip` | any layout; every regular file is hashed |
| vendor image | ext4 needs `debugfs` (e2fsprogs), EROFS needs `fsck.erofs` (erofs-utils) |
| super image or block device | the vendor partition (`--partition`, default `vendor_a`, then `vendor`) is read from the dynamic-partition metadata, and the system partition's `lib64` folder (`system_a`, then `system`) for DSEE's library. Read only: Capstan never writes `super`. Don't use it in the middle of a stock OTA update, while a snapshot merge is pending |
| Sony's update packages | not supported: they're encrypted. Dump the files from the device instead |

The DSEE files and `vinylcoeff.csv` are optional (the manifest's `#@optional` section): they are copied when found and reported as
`[optional]` when not, and never change the exit status.

Exit status 0 means every required file was found and verified. A file whose name matches but whose content doesn't (a newer
firmware release) is reported and not copied; `--accept-different` copies it anyway, marked unverified, and
`--allow-missing` makes missing files non-fatal. The tests use made-up files only (`tools/vendor/tests/`).

Then:

```sh
tools/vendor/check-vendor-files.sh ~/capstan-vendor     # optional second check
FIRMWARE_DIR=~/capstan-vendor/usr/lib/firmware devices/am2/mkbootimg.sh build
FIRMWARE_DIR=~/capstan-vendor/usr/lib/firmware sudo -E image/build-image.sh
# DAC tables: copy var/lib/capstan/dac/* to the device, then: sudo systemctl start capstan-dac-tables
# DSEE Ultimate (optional): copy var/lib/capstan/vendor/dsee/* to the same folder on the device
```

Keep that folder private, and don't share images built with it.
