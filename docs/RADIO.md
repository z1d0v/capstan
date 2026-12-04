# Wi-Fi and Bluetooth

The NW-WM1AM2 / WM1ZM2 has a Qualcomm QCA9377: Wi-Fi on SDIO (host `30b40000.mmc`, power switch `WLAN_EN`) and
Bluetooth on UART3 (`/dev/ttymxc2`, power switch rfkill `qca9377-bt`). Both radios are **off by default**, and
nothing starts at boot until the user switches a radio on. Both are part of the base image (capstan-radio is in
`image/base.packages`). The settings UI drives them through `capstan-sys`
([SYSTEM.md](SYSTEM.md) §9). Packages: capstan-radio (plumbing) and capstan-sys (the verbs).

| | Status (17 Nov 2026, NW-WM1AM2) |
|---|---|
| Wi-Fi driver | Sony's stock qcacld-2.0 `wlan.ko` loads in about 1 s and makes `wlan0` (+ `p2p0`). Unloads cleanly |
| Wi-Fi scan | works, both through iwd and `iw` (2.4 and 5 GHz) |
| Wi-Fi connect | works: WPA2-Personal on 2.4 GHz, DHCP through systemd-networkd, DNS; iwd rejoins a known network after `on` and after a reboot (WPA3-Personal should work; enterprise/WPS need more kernel options) |
| Wi-Fi country | user setting, `capstan-sys wifi country`; `auto` (the timezone's country, else world `00`) by default |
| Bluetooth | `hci0` comes up through capstan-bt-uart; bluetoothd 5.88 powers it; LE + BR/EDR discovery work |
| Bluetooth audio (A2DP source) | capstan-bluealsa 5.0.0-4: LDAC, aptX HD, aptX, AAC, SBC; verified with an aptX HD headphone on the NW-WM1AM2 (see "Bluetooth audio" below) |

## Using it

```
capstan-sys wifi on            # loads wlan, brings wlan0 up, starts iwd
capstan-sys wifi scan          # JSON with "scan": [...]
iwctl station wlan0 connect "<SSID>"   # joining a network is iwd's job (or its D-Bus API); iwd keeps it
capstan-sys wifi country       # current country, and the one the timezone suggests
capstan-sys wifi country PT    # or 00 (world), or auto (the default: the timezone's country)
capstan-sys wifi off           # stops iwd, unloads wlan, cuts the chip's power
capstan-sys bluetooth on       # capstan-bt-uart + bluetoothd; `bt` works as a short name
capstan-sys bluetooth scan     # 10 s discovery
capstan-sys bluetooth off      # stops both, blocks the rfkill switch
```

`on` and `off` are remembered in `/var/lib/capstan/wifi_enabled` / `bluetooth_enabled` (`1`/`0`; a missing file is
off). The capstan-sys daemon switches a remembered `on` back on when it starts. A radio left off isn't started at
boot; the only thing done for it is cutting the Wi-Fi chip's power (`power_off_when_off`, below). A failed `on` is
rolled back (driver unloaded, chip powered off) and not remembered.

## Wi-Fi

- Driver: Sony's `wlan.ko` from the user's own firmware, in `/usr/lib/modules/<krel>/extra/stock/`. It can't be
  rebuilt from the public source. It's blacklisted (capstan-base `capstan.modprobe`), so only `capstan-sys wifi on`
  loads it: `modprobe wlan model_index=<m> channel_index=<c>` with the values from `/etc/capstan/radio.conf`
  (defaults 1 and 0). It reads `qwlan30.bin`, `bdwlan30_0<m>0<c>.bin` and `wlan/qcom_cfg_0<m>0<c>.ini` from
  `/usr/lib/firmware` ([VENDOR-FILES.md](VENDOR-FILES.md)).
- On a 6.x kernel (the 6.18 port) the driver is mainline `ath10k_sdio` with the linux-firmware QCA9377 files
  (capstan-firmware-qca9377). capstan-sys picks the path from `/proc/sys/kernel/osrelease` (major 6 or later:
  ath10k; anything else, including an unreadable release, keeps the 5.4 path above); `status` shows it as
  `driver`. `wifi on` loads `ath10k_sdio` if it isn't loaded, binds the SDIO host (WLAN_EN on; ath10k probes the
  card by itself and makes `wlan0` in 1-3 s), then runs the same country, AF_ALG, iwd and networkd steps. `wifi off`
  stops iwd and unbinds the host, which removes the card and `wlan0` and turns WLAN_EN off; with
  `power_off_when_off = no` it only unbinds ath10k from the card, and `on` binds it again. On 6.x
  `driver_loaded` means ath10k is bound to the card.
- `wifi status` has `ssid` and `bssid` of the network wlan0 is on, read with `iw dev wlan0 link` (read-only
  nl80211, no root needed) only while the state is `connected`; otherwise both are null. Each `wifi scan` entry has
  `associated` (iw's "-- associated" marker), so the UI can mark the current network without a second call.
- iwd needs the kernel's AF_ALG sockets (`CONFIG_CRYPTO_USER_API_HASH`, `_SKCIPHER`). Sony's config doesn't have
  them; `devices/am2/kernel/config.fragment` builds them as modules (`af_alg`, `algif_hash`, `algif_skcipher`), which
  load on Sony's kernel ([KERNEL.md](KERNEL.md)). Without them iwd exits at start, and on the player they were
  not loaded on demand when iwd started. So capstan-radio loads them at boot
  (`/usr/lib/modules-load.d/capstan-iwd.conf`, about 60 KB, nothing else uses them) and `wifi on` runs
  `modprobe -a af_alg algif_hash algif_skcipher` before it starts iwd.
- iwd settings (`/etc/iwd/main.conf`, capstan-radio): `EnableNetworkConfiguration=false` (addresses come from
  systemd-networkd, `60-wlan.network`, DHCP) and `[DriverQuirks] DefaultInterface=*` (qcacld can't create
  interfaces). A drop-in starts iwd with `--nointerfaces p2p0`. Known networks (and their passphrases) live in
  iwd's own `/var/lib/iwd/`, readable by root only; iwd rejoins the best known network whenever Wi-Fi comes on.
- Addressing: networkd reads `.network` files only when it starts or reloads, so a `wlan0` that appears after
  capstan-radio was installed or upgraded would stay "unmanaged" (no DHCP) until the next boot. The package's
  install script runs `networkctl reload`, and `wifi on` checks `networkctl list wlan0` and, if wlan0 isn't
  managed, runs `networkctl reload` and `networkctl reconfigure wlan0`. Status field `network_setup` is
  networkd's SETUP column (`configured` once DHCP is done).
- Power: `power_off_when_off = yes` (the default) makes `wifi off` unbind the SDIO host after unloading the driver,
  which turns `WLAN_EN` off, as Sony's firmware does; `wifi on` binds it again. The daemon does the same at boot
  when Wi-Fi is off, so the chip is never powered without a reason. `power_off_when_off = no` leaves the host
  bound and the chip powered.

### Country (regulatory domain)

The country decides which channels and transmit power the radio may use. With the world domain (`00`) the radio
gets 2.4 GHz channels 1-11 (12-13 passive only) and passive-only 5 GHz, so some 5 GHz networks may not show up or
may refuse to connect. Nothing else changes: not sound, not battery.

- Default: `auto`, and the first boot asks nothing. Capstan has no SIM or GPS to guess from, so `auto` takes the
  country of the configured timezone (`/etc/localtime` → tzdata's `zone.tab`, e.g. Europe/Berlin → DE; the first
  code of `zone1970.tab` as a fallback) and the world rules (`00`) when the timezone has none (e.g. UTC, the
  image's default). `auto` is stored as `auto`, so the country follows a later timezone change. It is changed on
  the settings app's Wi-Fi page (country picker, ui/), or with `capstan-sys wifi country CC|00|auto`.
- Setting: `[wifi] country` in `/etc/capstan/radio.conf` (a missing or unreadable value means `auto`).
  `capstan-sys wifi country CC` saves an ISO 3166 alpha-2 code (checked against tzdata's `iso3166.tab`); `00` (or
  `world`) fixes the world rules; `auto` goes back to the timezone. The file keeps its comments when it changes.
  `capstan-sys wifi country` (or `... suggest`) changes nothing and reports `country` (in effect),
  `country_setting` (`auto` or the code), `suggested_country`, `timezone` and `regdom` (the kernel's current one).
- Applied with `iw reg reload` + `iw reg set CC` at every `wifi on` (and at once if Wi-Fi is on), then read back
  with `iw reg get`. Sony's driver config has `gCountryCodePriority=1`, so qcacld follows the country set through
  cfg80211. A failed `iw reg set` is a warning in the reply (`warnings`), not an error: Wi-Fi still comes on with
  the world rules. A country that doesn't take while Wi-Fi is on is saved anyway; the reply says `ok: false`.
- Boot: cfg80211 asks for `regulatory.db` at about 9 s, before the root filesystem is mounted. The direct load
  fails and the request waits in the sysfs fallback (`/sys/class/firmware/regulatory.db`) until it times out at
  about 24 s; the timeout drops the database and resets the country to `00`, even one set in the meantime, and
  every later `iw reg set` is ignored until `iw reg reload`. capstan-sys answers that pending request with
  `/usr/lib/firmware/regulatory.db` (the user-helper protocol udev used to speak) before it sets the country, and
  checks the country again at the end of `wifi on`. Tested on the player: PT after a reboot, Wi-Fi back on and
  joined about 1.4 s after capstan-sys starts.
- The database: cfg80211 accepts a `regulatory.db` only if its signature verifies with a key compiled into the
  kernel. Sony's 5.4 has the original upstream key (CN=sforshee) and a Sony one; upstream wireless-regdb is signed
  with a new key (CN=wens) since 2024.01.23, so Arch's `wireless-regdb` is rejected and the country stays `00`.
  The image ships [capstan-regdb](../packages/capstan-regdb/) instead: upstream wireless-regdb 2023.09.01 (ISC),
  the last release signed with the original key, checked against the kernel's own certificate. It `provides` and
  `conflicts` with `wireless-regdb` and installs only `regulatory.db` and its `.p7s`. The player's firmware has
  its own Sony-signed copy; that file is Sony's, so it isn't shipped (a player that already has it keeps it, see
  the package's README).
  The 5.4.233-capstan1 kernel ([KERNEL.md](KERNEL.md)) also trusts the wens key, so current wireless-regdb releases
  verify there too; capstan-regdb stays on 2023.09.01 while the older kernel may still be booted.

## Bluetooth

Linux 5.4's built-in `hci_qca` loads the patch and NVM, but the generic HCI init then sends *Read Default
Erroneous Data Reporting* (0x0c5a), which this controller advertises and then rejects, so the adapter never
registers. Newer kernels have a quirk for this; Sony's 5.4 doesn't, and the Bluetooth core is built in. So
`capstan-bt-uart` (capstan-radio, unit `capstan-bt-uart.service`, started only by `capstan-sys bluetooth on`) does
the QCA setup in userspace, the same steps as `btqca.c`:

1. 115200 baud with RTS/CTS, QCA's baud-rate command, then 3 Mbaud on both ends;
2. read the controller version and pick the patch and NVM (`rampatch_tlv_3.2.tlv`, `nvm_tlv_3.2.bin`, or Linux's
   `qca/rampatch_<ver>.bin` names);
3. download both in 243-byte TLV segments. The NVM is edited like btqca does, except that in-band sleep and deep
   sleep are off (plain H4 has no IBS);
4. HCI Reset, then the board's public address from `androidboot.btmacaddr` on the kernel command line.

It then attaches a pty with `btattach -P h4` and relays bytes between the pty and the UART. The only change on
the way is clearing the 0x0c5a bit in the *Read Local Supported Commands* reply. The kernel sees a plain H4
adapter, `hci0`. Without in-band sleep, the controller doesn't doze between packets; it is powered off (rfkill)
whenever Bluetooth is off.

bluetoothd runs with Arch's defaults: the adapter isn't discoverable or pairable until something asks for it.

On a 6.x kernel (the 6.18 port) none of that is needed: mainline `hci_qca` is a serdev driver on UART3
(`qcom,qca9377-bt`, enable GPIO3_27) and registers `hci0` at boot with the same patch and NVM files
(`qca/rampatch_00230302.bin`, `qca/nvm_00230302.bin`). It powers the chip (enable GPIO high) and loads them
whenever `hci0` is brought up, and drops the GPIO when it is brought down. There is no `qca9377-bt` rfkill switch
and no `capstan-bt-uart`; capstan-sys picks this path from the kernel release, as for Wi-Fi. `bluetooth on` unblocks
hci0's own rfkill switch, starts bluetoothd (which powers the adapter, about 3 s with the patch download) and
restarts `bluetooth.target`, because `hci0` never disappears on 6.x and so the target would not start BlueALSA and
capstan-bt-codec again after an `off`. `bluetooth off` powers the adapter down, stops bluetoothd (BlueALSA and
capstan-bt-codec are `PartOf` it) and soft-blocks hci0's rfkill. Status shows `driver: hci_qca`.
The board address (`androidboot.btmacaddr`) isn't applied on 6.x yet: the kexec command line doesn't carry it, so
the adapter uses the NVM's default address and devices paired under 5.4 aren't known there.

## Bluetooth audio

Bluetooth audio is built: **BlueALSA** (bluez-alsa 5.0.0, A2DP source only) in the `capstan-bluealsa` package, plus
`capstan-bt-codec`, a small policy daemon. It is in the base image (`image/base.packages`). MPD stays the only audio
client and the outputs stay plain ALSA; no sound server runs. PipeWire was the alternative: it adds a mixer between
MPD and the DAC and several user services, so it was not used.

| Piece | What it does |
|---|---|
| `bluealsad -S -p a2dp-source --all-codecs --initial-volume=40 --ldac-quality=high --ldac-abr` | `bluealsa.service`, the A2DP source. Built with `--enable-aac --enable-aptx --enable-aptx-hd --with-libfreeaptx --enable-ldac` (libfdk-aac, libfreeaptx, libldac, sbc) |
| `/usr/bin/capstan-bt-codec` | `capstan-bt-codec.service`: sets the codec per connection, switches MPD's output, keeps the volume, reads the headphone's buttons, writes `/run/capstan/bluetooth.json` |
| `/etc/capstan/mpd/bluetooth.conf` | MPD's `bluetooth` output block (disabled by default) |
| `/etc/capstan/bluetooth.conf` | the policy (below); a backup file, so edits survive upgrades |
| `bluetooth.service.d/capstan-bluealsa.conf` | `Wants=bluealsa.service capstan-bt-codec.service`: bluetoothd itself pulls the audio stack in (5.0.0-9) |

Both services are `Requisite=` and `PartOf=bluetooth.service`: they run only after `capstan-sys bluetooth on` and
stop with it. Nothing about Bluetooth runs at boot while Bluetooth is off. Since 5.0.0-9 the `bluetooth.service`
drop-in starts them with bluetoothd, so the stack comes up the same way on a fresh image and on an upgraded root whose
enable links differ (capstan-base's `80-capstan.preset` still enables them under `bluetooth.target` and
`bluetooth.service`; that is now a second path, not the one that matters). Check an installed player with
`tools/diag/bt-stack-check.sh` (read-only: package file hashes, the units' wiring, the MPD include; it never pairs,
connects or plays).

### Codec policy

On every A2DP connection capstan-bt-codec picks the best codec the headphone offers, in this order:

```
LDAC > aptX HD > aptX > AAC > SBC
```

(`[codec] order` in `bluetooth.conf`.) A single device can be pinned in `[devices]` (`MAC = codec`) or with
`capstan-bt-codec set <MAC> <LDAC|aptX-HD|aptX|AAC|SBC|auto>` (`/var/lib/capstan/bt-codec/<MAC>`, which wins over
`[devices]`, which wins over `order`). LDAC runs at 990 kbps (909 kbps at 44.1 kHz) with adaptive bit rate fallback.
The codec in use is in `bluetooth.json`. Example: a headphone with aptX HD as its best codec gets aptX HD.

### Auto-switch and pause on disconnect (`[output]`)

- `auto_switch = yes` (default): once the codec is set on a new connection, MPD gets `enable only bluetooth`
  (it never starts playing by itself). While MPD's `bluetooth` output is enabled, capstan-sys's dsp guard leaves
  the outputs alone.
- `pause_on_disconnect = yes` (default): on a disconnect, a drop, BlueALSA going away or `capstan-sys bluetooth off`,
  MPD **pauses first**, then goes back to `bitperfect` (`enableoutput bitperfect`, the rest disabled), so music
  never jumps to the headphone jack. `no` keeps playing on the wired output.

### Volume and buttons

While Bluetooth is MPD's output, `capstan-audio-route` sends volume changes to the headphone as AVRCP absolute volume
(UI 0..120 -> 0..127) and leaves the DAC volume, its cap and the tables alone; `audio.json` reports route `bluetooth`
and the DAC's values under `wired`. The level is kept per device in `/var/lib/capstan/bt-volume/<MAC>` and restored
on connect. The headphone's play/pause/next/previous keys are sent to MPD, and ignored unless Bluetooth is the output.
Details: [AUDIO.md](AUDIO.md) §12.

Bit-perfect over Bluetooth doesn't exist: every A2DP codec re-encodes, and LDAC at 990 kbps is still lossy (aptX
Lossless needs Qualcomm's own stack). The best Capstan can do is "bit-perfect up to the encoder": MPD sends the
track's own rate and depth to the codec (LDAC takes 44.1/48/88.2/96 kHz at up to 32 bits), with no resampling,
software volume or DSP unless the user turns them on. DSD has to become PCM first (`dsp dsd-native` is wired-only).
Coexistence: Wi-Fi on 2.4 GHz shares the antenna with Bluetooth, so streaming while Wi-Fi is busy on 2.4 GHz can
stutter; 5 GHz avoids it.

Status: LDAC is untested on hardware (no LDAC headphone yet); aptX HD is confirmed.

MPD's `bluetooth` output block (`alsa`, device `bluealsa`, `mixer_type none`, disabled by default) is shipped by
capstan-bluealsa (5.0.0-5) as `/etc/capstan/mpd/bluetooth.conf`. The user's `~/.config/mpd/mpd.conf` pulls it in with
`include_optional "/etc/capstan/mpd/bluetooth.conf"` (AUDIO.md §11). The image ships that user `mpd.conf` in /etc/skel
(image/files/mpd-user.conf), so a fresh image's user has the bluetooth output; an existing user's own file needs the include.

## Files

| Path | From | Role |
|---|---|---|
| `/usr/lib/capstan-sys/capstan_radio.py` | capstan-sys | the `wifi` and `bluetooth` verbs |
| `/usr/lib/capstan-radio/capstan-bt-uart`, `capstan-bt-uart.service` | capstan-radio | Bluetooth UART bring-up and H4 relay |
| `/etc/capstan/radio.conf` | capstan-radio | wlan options, `power_off_when_off` (yes), `country` (auto), `start_bluetoothd` |
| `/usr/bin/capstan-bt-codec`, `bluealsa.service` (+ `capstan.conf` drop-in), `capstan-bt-codec.service`, `bluetooth.service.d/capstan-bluealsa.conf`, `/etc/capstan/bluetooth.conf`, `/etc/capstan/mpd/bluetooth.conf` | capstan-bluealsa | Bluetooth audio and codec policy |
| `/usr/lib/firmware/regulatory.db`, `.p7s` | capstan-regdb | regulatory database the 5.4 kernel can verify |
| `/usr/lib/modules-load.d/capstan-iwd.conf` | capstan-radio | AF_ALG modules for iwd, loaded at boot |
| `/etc/iwd/main.conf`, `iwd.service.d/capstan.conf` | capstan-radio | iwd for qcacld |
| `/usr/lib/systemd/network/60-wlan.network` | capstan-radio | DHCP on wlan0 |
| `/var/lib/capstan/{wifi,bluetooth}_enabled` | capstan-sys | the user's on/off |
| `/run/capstan/radio.json` | capstan-sys | `{"wifi": {...}, "bluetooth": {...}}`, rewritten after every switch |
