# Display diagnostics

Small on-device probes used while bringing up Hyprland on the i.MX8MP display stack. They only open
`/dev/dri/...` and allocate a buffer; nothing is written to the device.

| Script | Checks |
|---|---|
| `dmabuf-mmap-test.py [card]` | a dumb buffer on the imx-drm card can be exported as a dmabuf and mmapped |
| `egl-import-test.py` | that dmabuf imports into Mesa EGL on the GBM platform, the way Hyprland does it |

Run them as the session user on the device: `python3 dmabuf-mmap-test.py`.

## Bluetooth audio

| Script | Checks |
|---|---|
| `bt-stack-check.sh [--hashes]` | capstan-bluealsa's files match the package (`pacman -Qkk`), `bluetooth.service` wants BlueALSA and `capstan-bt-codec`, both are `Requisite=`/`PartOf=bluetooth.service`, the bluealsad options, the policy in `/etc/capstan/bluetooth.conf` and the user's MPD include. Read-only: it never pairs, connects or plays; addresses are masked |

Run it as the session user on the player: `bash bt-stack-check.sh`.
