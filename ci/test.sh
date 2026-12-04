#!/bin/bash
# SPDX-License-Identifier: MIT
# Host-side tests: capstan-input gestures, the capstan-compositor helper, the MPD ReplayGain sidecar parser,
# capstan-sys display modes, dsp, session and wifi/bluetooth verbs, capstan-bt-uart's QCA setup, capstan-dsp and its plugins (bit-exact references), the
# vendor-file extractor, theme trees are fresh (regenerate and diff), sha256sums up to date, every theme stages
# with its palette files, the initramfs builder's cpio writer round-trips, and a splash host build compiles.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== capstan-input gestures"
python3 -m unittest discover -s packages/capstan-input/tests -p 'test_*.py'
echo "== capstan-session: capstan-compositor (fake sway IPC, fake hyprctl), packaging"
python3 -m unittest discover -s packages/capstan-session/tests -p 'test_*.py'
echo "== capstan-sys display modes (fake sysfs), dsp verbs (fake MPD), device.json and detection (fake device tree)"
python3 -m unittest discover -s packages/capstan-sys/tests -p 'test_*.py'
echo "== capstan-sys wifi/bluetooth verbs run in the capstan-sys tests above; capstan-bt-uart (fake QCA controller on a pty)"
python3 -m unittest discover -s packages/capstan-radio/tests -p 'test_*.py'
echo "== capstan-clock (boot guard, connect checks, once-per-hour limit; fake clock and RTC) and the host's capstan-time-server"
python3 -m unittest discover -s packages/capstan-clock/tests -p 'test_*.py'
(cd ui/tools/library && python3 -m unittest tests.test_timeserve)
echo "== capstan-radio-autooff (idle timers per radio, what counts as use, never back on, switches, CLI)"
python3 -m unittest discover -s packages/capstan-radio-autooff/tests -p 'test_*.py'
echo "== capstan-bluealsa (capstan-bt-codec: output switching, AVRCP buttons)"
python3 -m unittest discover -s packages/capstan-bluealsa/tests -p 'test_*.py'
echo "== capstan-levels (host build against a fake MPD: panel-off hold, idle lifecycle, spectrum)"
python3 -m unittest discover -s packages/capstan-levels/tests -p 'test_*.py'
echo "== capstan-base ships the repository VERSION (/usr/share/capstan/VERSION, the About page)"
cmp VERSION packages/capstan-base/VERSION
echo "== image/MANIFEST names the repository VERSION and every package at its PKGBUILD version (versions are per package)"
python3 - <<'PY'
import pathlib, re, sys
want = {}
for pk in [*pathlib.Path("packages").glob("*/PKGBUILD"), *pathlib.Path("ui").glob("*/PKGBUILD"), *pathlib.Path("devices").glob("*/*/PKGBUILD")]:
    t = pk.read_text()
    n, v, r = (re.search(rf"^{k}=(\S+)", t, re.M).group(1) for k in ("pkgname", "pkgver", "pkgrel"))
    e = re.search(r"^epoch=(\d+)", t, re.M)
    if "$" not in n + v and not n.startswith("("):
        want[n] = (f"{e.group(1)}:" if e else "") + f"{v}-{r}"
m = pathlib.Path("image/MANIFEST").read_text()
have = dict(re.findall(r"^package\s+(\S+)\s+(\S+)", m, re.M))
bad = sorted(f"{n}: MANIFEST {have.get(n)} != PKGBUILD {v}" for n, v in want.items() if have.get(n) != v)
bad += sorted(f"{n}: in MANIFEST, no PKGBUILD" for n in have if n not in want)
ver = pathlib.Path("VERSION").read_text().split()[0]
if not re.search(rf"^release\s+capstan {re.escape(ver)} ", m, re.M):
    bad.append(f"release line does not name VERSION {ver}")
# Since 0.8.0 a package moves only when it changes, so the release and its packages may differ
# (capstan-theme 0.8.0-1 next to capstan-audio 0.7.0-5). The one rule: a package on the release's own
# line (same major.minor, e.g. 0.8.x) is never ahead of the release that ships it. Upstream versions
# (5.0.0, 1.12, 0.20.2, ...) are free.
def key(v):
    return tuple(int(x) for x in v.split("."))
line = ".".join(ver.split(".")[:2]) + "."
for n, v in want.items():
    up = v.split(":", 1)[-1].rsplit("-", 1)[0]
    if up.startswith(line) and re.fullmatch(r"\d+\.\d+\.\d+", up) and key(up) > key(ver):
        bad.append(f"{n}: {up} is ahead of the release {ver}")
if bad:
    sys.exit("image/MANIFEST is stale:\n  " + "\n  ".join(bad))
lines = sorted({u for u in (v.split(":", 1)[-1].rsplit("-", 1)[0] for v in want.values()) if u.startswith(line)})
print(f"MANIFEST: {len(have)} packages, release {ver}; Capstan package versions in use: {', '.join(lines)}")
PY
echo "== capstan-platform (capstan-usb-mode UAC2 names, MTP config, gadget product string)"
python3 -m unittest discover -s packages/capstan-platform/tests -p 'test_*.py'
echo "== capstan-theme (one wallpaper restart per theme set: path unit, refresh unit, CLI)"
python3 -m unittest discover -s packages/capstan-theme/tests -p 'test_*.py'
echo "== capstan-boot (capstan-growroot root/music partition planner on sparse MBR images)"
python3 -m unittest discover -s packages/capstan-boot/tests -p 'test_*.py'
echo "== capstan-library-sync (fake sysfs, fake MPD and player bus, fake HTTP)"
python3 -m unittest discover -s packages/capstan-library-sync/tests -p 'test_*.py'
echo "== capstan-audio-route (safe start volume cap)"
python3 -m unittest discover -s packages/capstan-audio/tests -p 'test_*.py'
echo "== capstan-modules-late (capstan-accel-off: BMA422 kept in suspend, bma4xy blacklisted)"
python3 -m unittest discover -s packages/capstan-modules-late/tests -p 'test_*.py'
echo "== capstan-mpd ReplayGain sidecar parser (host C++)"
t=$(mktemp -d)
c++ -std=c++20 -Wall -Wextra -Werror -O1 -o "$t/rg" packages/capstan-mpd/tests/test_capstan_replaygain.cxx
"$t/rg"; rm -rf "$t"
echo "== capstan-dsp host and public plugins"
python3 packages/capstan-dsp/tests/test_capstan_dsp.py
python3 packages/capstan-dsp/tests/test_source_stage.py
python3 packages/capstan-dsp/tests/test_remaster.py
echo "== capstan-effects-am2 plugins (bit-exact references)"
cmp packages/capstan-dsp/capstan-dsp-plugin.h packages/capstan-effects-am2/capstan-dsp-plugin.h
python3 packages/capstan-effects-am2/tests/test_effects_am2.py
python3 packages/capstan-effects-am2/tests/test_vinyl.py
echo "== DSEE Ultimate plugin (gating natively; plugin and library tests when an aarch64 toolchain is configured)"
python3 packages/capstan-effects-am2/tests/test_dsee.py
echo "== capstan-firmware-extract (synthetic fixtures)"
python3 -m unittest discover -s tools/vendor/tests -p 'test_*.py'
echo "== capstan-fastboot and the initramfs wm-fastboot share the misc logic"
diff <(grep -v -e '^#' -e reboot devices/am2/initramfs/wm-fastboot) <(grep -v -e '^#' -e reboot packages/capstan-boot/capstan-fastboot)
echo "== themes are fresh"
CAPSTAN_PREVIEW_DIR=$(mktemp -d) python3 themes/generate.py >/dev/null
# Rasterized text-glyph icon PNGs vary slightly across host FreeType/librsvg versions;
# verify all generated manifests, palettes, SVGs, configs and metadata stay exact.
git diff --exit-code --stat -- 'packages/capstan-theme-*/' ':!packages/capstan-theme-*/*/icons/*.png' || { echo "theme trees are stale: run themes/generate.py and commit"; exit 1; }
git checkout -- 'packages/capstan-theme-*/*/icons/*.png' 2>/dev/null || true
echo "== themes stage as installed (build-time palettes included)"
st=$(mktemp -d)
tools/dev/stage-themes.sh "$st" >/dev/null
for id in midnight-gold tokyo-night; do
  for f in theme.toml colors.toml colors.json sway.conf; do [ -s "$st/$id/$f" ] || { echo "missing $id/$f"; exit 1; }; done
done
# Hand-made standalone themes: manifest, palette, preview and fonts; no inherits (0.8.0).
for id in modern atlas-liner; do
  for f in theme.toml colors.toml fonts/OFL.txt; do [ -s "$st/$id/$f" ] || { echo "missing $id/$f"; exit 1; }; done
  ! grep -q '^inherits' "$st/$id/theme.toml" || { echo "$id must not inherit"; exit 1; }
done
[ -s "$st/atlas-liner/preview.png" ] || { echo "missing atlas-liner/preview.png"; exit 1; }
# Tokyo Night (0.8.0): the default wallpaper named by [wallpaper] file ships as a portrait raster.
w=$(sed -n 's/^file = "\(backgrounds\/[a-z0-9-]*\)".*/\1/p' "$st/tokyo-night/theme.toml")
[ -s "$st/tokyo-night/$w-portrait-720x1280.png" ] || { echo "tokyo-night: default wallpaper $w missing"; exit 1; }
# Sage bureau and Washi (0.8.0): standalone, own fonts and licences, the default wallpaper named by [wallpaper] file.
for id in sage-bureau washi; do
  for f in theme.toml colors.toml preview.png LICENSE; do [ -s "$st/$id/$f" ] || { echo "missing $id/$f"; exit 1; }; done
  ls "$st/$id"/fonts/OFL*.txt >/dev/null 2>&1 || { echo "missing $id/fonts/OFL*.txt"; exit 1; }
  ! grep -q '^inherits' "$st/$id/theme.toml" || { echo "$id must not inherit"; exit 1; }
  w=$(sed -n 's/^file = "\(backgrounds\/[a-z0-9-]*\)".*/\1/p' "$st/$id/theme.toml")
  [ -s "$st/$id/$w-portrait-720x1280.png" ] || { echo "$id: default wallpaper $w missing"; exit 1; }
done
echo "== capstan-theme CLI and shipped themes"
CAPSTAN_THEMES_DIR=$st python3 -m unittest discover -s themes -p 'test_*.py'
rm -rf "$st"
echo "== sha256sums"
python3 tools/dev/updsums.py --check
python3 -m unittest discover -s tools/dev/tests -p 'test_*.py'
echo "== mkcpio round trip"
t=$(mktemp -d)
mkdir -p "$t/s/bin" "$t/s/etc"; printf 'x\n' > "$t/s/etc/a"; printf '#!/bin/sh\n' > "$t/s/bin/b"; chmod 755 "$t/s/bin/b"
python3 boot/tools/mkcpio.py build "$t/s" "$t/a.cpio" --dev dev/null:c:1:3:644 --mtime 0
python3 boot/tools/mkcpio.py build "$t/s" "$t/b.cpio" --dev dev/null:c:1:3:644 --mtime 0
cmp "$t/a.cpio" "$t/b.cpio"
(cd "$t" && mkdir x && cd x && cpio -id --quiet --no-absolute-filenames < ../a.cpio 2>/dev/null || true; cmp etc/a ../s/etc/a)
python3 boot/tools/mkcpio.py compare "$t/a.cpio" "$t/b.cpio"
echo "== device packages: device.json schema 1"
python3 tools/dev/check-devices.py
echo "== capstan-splash compiles (host)"
mkdir -p "$t/inc/drm" && cp packages/capstan-splash/drm*.h "$t/inc/drm/"
cc -Os -Wall -Wextra -Wno-unused-parameter -D__user= -I"$t/inc" -Ipackages/capstan-splash -o "$t/splash" packages/capstan-splash/capstan-splash.c
python3 packages/capstan-splash/capstan-splash-pack modern "$t/fallback-modern.pack" --png packages/capstan-splash/splash-modern.png
"$t/splash" render --mode 720x1280 --progress 0 "$t/fallback-modern.pack" "$t/out.xrgb8888"
echo "== capstan-splash theme packs: pack, check, render, hint / late2 / cache scripts"
python3 ci/test-splash-packs.py "$t/splash"
echo "== capstan-splash timing recorder: root-fs boots recorded and paced"
python3 ci/test-splash-record.py "$t/splash"
rm -rf "$t"
echo "all tests passed"
