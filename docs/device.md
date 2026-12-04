# device.json: the device description

Capstan is a shared core (the player, the UI, settings, the audio engine, `capstan-sys`) plus one small package
per device. The device package installs **`/usr/share/capstan/device.json`**, which says what this hardware has,
so the shared packages read it instead of assuming the Sony NW-WM1AM2. The AM2's is
[devices/am2/capstan-device-am2/device.json](../devices/am2/capstan-device-am2/device.json), installed by
`capstan-device-am2` (which `provides=capstan-device`; exactly one device package is installed).

Readers must treat the file as optional: when it is missing or unreadable, or a key is missing, they use the AM2's
current value, so a system without a device package behaves exactly as before. `capstan-sys` does this through
`capstan_device.py` (`/usr/lib/capstan-sys/capstan_device.py`), which carries the same AM2 values built in
(`packages/capstan-sys/tests/test_device.py` keeps the two equal). Readers ignore keys they don't know.

## Schema 1

| Key | Type | Meaning (AM2 value) |
|---|---|---|
| `schema` | int | Always `1`. A reader that finds another number falls back to its built-in values. A change that breaks readers bumps it; new optional keys do not. |
| `id` | string | Stable machine id, `<vendor>-<model>` lower case (`sony-nw-wm1am2`). |
| `model`, `vendor` | string | For people (`NW-WM1AM2`, `Sony`). |
| `board`, `soc`, `dtb` | string | Board code name, SoC, kernel device-tree name (`icx1298`, `NXP i.MX 8M Plus`, `imx8mp-icx1298`). |
| `dt_compatible` | [string] | `/proc/device-tree/compatible` entries that identify the board; one must match (`fsl,imx8mp-evk`, `fsl,imx8mp`). |
| `dt_model` | string, optional | Must be a substring of `/proc/device-tree/model` too (`ICX1298`). Needed on the AM2: Sony's device tree reuses NXP's EVK compatible, so only the model tells it apart from any other i.MX 8M Plus board. |
| `display` | object | `width`, `height` (panel pixels, 720×1280), `scale` (session default, 2 on sway), `rotation` (0/90/180/270, 0), `connector` (`DSI-1`), `panel` (`ST7703`), `touch` (evdev name, `cyttsp5_mt`), `touch_alt` (other evdev names of the same screen, tried after `touch`: `["cyttsp5"]`, the upstream driver on the 6.18 kernel). |
| `outputs` | [object] | Audio outputs in UI order. `id` (also the route name in `audio.json`: `se`, `btl`), `label` (`3.5 mm`, `4.4 mm balanced`), `kind` (`analog`, `analog_balanced`; later `usb`, `bluetooth`, `speaker`), `jack_control` (the ALSA control with the jack state). |
| `audio` | object | `dac` (`CXD3778GF`), `alsa_card` (`imxaudiocxd3778`). |
| `radios` | object | `wifi` and `bluetooth`, each with `chip` (`QCA9377`) and its kernel name (`iface` `wlan0`, `rfkill` `qca9377-bt`). A radio the device lacks is left out. |
| `keys` | [object] | Hardware keys: `id` (`power`, `volume_up`, `volume_down`, `play_pause`, `next`, `previous`), evdev `code` and `name`, and the `input` device that sends it. |
| `switches` | [object] | Other controls: `id` and the sysfs `path` with its state (`hold`). |
| `battery` | object | `supply` and `charger` (power_supply names), `gauge` and `charger_chip`, `care_mode_path`, `care_default` (battery care on for a fresh install), `charge_voltage_mv` / `care_charge_voltage_mv` (4320 / 4208). |
| `backlight` | object | `device` (`pwm_backlight`), `max` (used only when sysfs can't say, 255), `floor_pct` (never darker, 5), `step_pct` (up/down step, 5). |
| `splash` | object | `background` (the installed splash frame), `device_line` (the model line under the marks), `device_line_file`, and `logos` [{`id`, `file`}]: the device's marks as separate SVGs in `/usr/share/capstan/device/splash/`, each drawn at its place on the 720×1280 splash. |

## Detection

`capstan-sys device` prints `id model` and `--json` prints
`{id, model, vendor, state, matched, dt_model, dt_compatible, description}`. `state` is `match` (this hardware is
the described device), `mismatch` (the device tree says otherwise; exit 1) or `unknown` (no device tree, as on a
development host). Verbs that only make sense on the AM2 (`battery care`, `display mode`,
`dsp dsd-native|dsd-gain|dsd-apply`) are refused with exit 5 and a message on any other hardware.

## Adding a key

Add it to the table above, to the device's `device.json`, and (if a shared package reads it) to that package's
fallback. `tools/dev/check-devices.py` (run by `ci/test.sh`) checks the required keys, the types, and that every
splash file named is shipped. See [devices/README.md](../devices/README.md) for adding a device.
