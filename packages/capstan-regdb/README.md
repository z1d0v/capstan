# capstan-regdb

The wireless regulatory database (`/usr/lib/firmware/regulatory.db` + `.p7s`) from upstream wireless-regdb
2023.09.01, ISC licence, downloaded from kernel.org at build time (sha256 pinned in the PKGBUILD). It replaces
Arch's `wireless-regdb` (`provides`/`conflicts`) in the image.

Why this version: cfg80211 on Sony's Linux 5.4 accepts a `regulatory.db` only if its PKCS#7 signature verifies
with a key compiled into the kernel. The upstream key there is Seth Forshee's (CN=sforshee, serial
00b28ddf47aef9cea7). Upstream releases from 2024.01.23 on are signed by Chen-Yu Tsai's key (CN=wens), which 5.4
doesn't know, so with Arch's package the database is rejected and the Wi-Fi country stays `00`.

Checked offline against the kernel's own certificate (`net/wireless/certs/sforshee.hex`), using only that
certificate:

```
openssl smime -verify -binary -inform DER -nointern -noverify \
  -in regulatory.db.p7s -content regulatory.db -certfile sforshee.pem -out /dev/null
```

2023.09.01: "Verification successful"; 2024.01.23 and later: signer not found (CN=wens).

Sony's kernel also trusts a second, Sony-specific key, and the player's firmware has its own Sony-signed
`regulatory.db`. That file is Sony's and is not shipped; a player that already has it in `/usr/lib/firmware`
(copied by hand, not owned by any package) keeps working without this package. To install capstan-regdb there,
move those two files aside first, or pacman reports a file conflict.

Updating: the 5.4.233-capstan1 kernel (docs/KERNEL.md) has the wens certificate built in, so it accepts current
wireless-regdb releases as well as this one and Sony's. This package stays on 2023.09.01 while boot.img images with
the older v8 kernel (which only has the old key) may still be booted, for example as a rollback.

Linux 6.18 (the 6.x port) has both upstream keys (CN=sforshee and CN=wens) and accepts this package. It rejects
Sony's own `regulatory.db`: that file's signer is also named CN=sforshee but is a different, Sony-made key (serial
44:dc:75:0f:...; upstream's is 00b28ddf47aef9cea7), which only Sony's 5.4 trusts. So on a player that still has
Sony's two files, 6.18 loads no database and every country falls back to `00`. Installing capstan-regdb (moving
Sony's files aside first) fixes it; no kernel change is needed. Checked 22 Nov 2026: `iw reg set PT` gives
`country PT: DFS-ETSI` on 6.18.37-capstan618-13 and on 5.4.233-capstan1k with this package.
