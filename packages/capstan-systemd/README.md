# capstan-systemd: systemd 259.5 for kernel 5.4

systemd 260 and later need Linux 5.10. On the Walkman's Sony 5.4 kernel they stop at
"Failed to mount early API filesystems" (seen in qemu with 262.2). 259.5 is the last release
that boots, so Capstan builds it from Arch Linux ARM's packaging and pins it.

The upstream packaging files are not stored here. `prepare.sh` fetches them from
archlinuxarm/PKGBUILDs at commit `866d491574`, checks each one against `alarm-866d491574.sha256`
and applies `capstan-systemd.patch`:

- `arch=('x86_64' 'aarch64')`
- only `systemd`, `systemd-libs` and `systemd-sysvcompat` are built (no resolvconf, tests or ukify packages)
- `-Dman=disabled -Dp11kit=disabled -Dbpf-framework=disabled -Dinstall-tests=false -Dtests=false`
  (the man-page moves get `|| true`)
- `-Wno-error=discarded-qualifiers` for GCC 16
- `capstan-sbsign-openssl4.patch`: `systemd-sbsign` uses `ASN1_STRING_set0()`, because OpenSSL 4 made
  `ASN1_STRING` opaque (LGPL-2.1-or-later, like systemd)

```sh
./prepare.sh build && cd build && makepkg
```

The package names stay `systemd*`, so it replaces the stock packages one for one. Images pin it with
`IgnorePkg = systemd systemd-libs systemd-sysvcompat`. **Never remove that pin:** `pacman -Syu`
would bring back a systemd that doesn't boot.

Licence: the packaging is Arch Linux ARM's (0BSD, see the fetched LICENSE). systemd is LGPL-2.1-or-later.
`capstan-systemd.patch` is MIT; `capstan-sbsign-openssl4.patch` is LGPL-2.1-or-later.
