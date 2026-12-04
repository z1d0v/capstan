#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check every device package (devices/<device>/capstan-device-<device>/): device.json is a valid schema 1
description (docs/device.md) and every splash file it names is shipped by the PKGBUILD.

  tools/dev/check-devices.py        exit 1 on any problem
"""
import json
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
ASSET_PREFIX = "/usr/share/capstan/device/splash/"
REQUIRED = ("schema", "id", "model", "vendor", "dt_compatible", "display", "outputs", "radios", "keys",
            "battery", "backlight", "splash")


def pkg_sources(pkgdir):
    out = subprocess.run(["bash", "-c", 'source PKGBUILD; printf "%s\\n" "${source[@]}"'], cwd=pkgdir,
                         capture_output=True, text=True, check=True).stdout
    return set(out.split())


def check(pkgdir):
    errs = []
    p = pkgdir / "device.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{p}: {e}"]
    for k in REQUIRED:
        if k not in d:
            errs.append(f"{p}: missing {k}")
    if errs:
        return errs
    if d["schema"] != 1:
        errs.append(f"{p}: schema {d['schema']!r}, expected 1")
    if pkgdir.name != "capstan-device-" + pkgdir.parent.name:
        errs.append(f"{pkgdir}: the package directory must be capstan-device-{pkgdir.parent.name}")
    if not (isinstance(d["dt_compatible"], list) and d["dt_compatible"]):
        errs.append(f"{p}: dt_compatible must be a non-empty list")
    disp = d["display"]
    if not all(isinstance(disp.get(k), int) and disp[k] > 0 for k in ("width", "height")):
        errs.append(f"{p}: display width/height must be positive integers")
    if disp.get("rotation") not in (0, 90, 180, 270):
        errs.append(f"{p}: display rotation must be 0, 90, 180 or 270")
    ids = [o.get("id") for o in d["outputs"]]
    if len(ids) != len(set(ids)) or not all(ids):
        errs.append(f"{p}: outputs need unique ids")
    for k in d["keys"]:
        if not (k.get("id") and isinstance(k.get("code"), int)):
            errs.append(f"{p}: key {k} needs an id and an integer code")
    srcs = pkg_sources(pkgdir)
    sp = d["splash"]
    files = [lg["file"] for lg in sp.get("logos", [])]
    if sp.get("device_line_file"):
        files.append(sp["device_line_file"])
    for f in files:
        if not f.startswith(ASSET_PREFIX):
            errs.append(f"{p}: splash file {f} is not under {ASSET_PREFIX}")
            continue
        rel = f[len(ASSET_PREFIX):]
        if not (pkgdir / rel).is_file() or rel not in srcs:
            errs.append(f"{pkgdir}: {rel} named in device.json but not shipped (file and PKGBUILD source)")
    return errs


def main():
    pkgs = sorted(pb.parent for pb in REPO.glob("devices/*/capstan-device-*/PKGBUILD"))
    if not pkgs:
        print("no device packages", file=sys.stderr)
        return 1
    errs = [e for d in pkgs for e in check(d)]
    for e in errs:
        print(e, file=sys.stderr)
    if not errs:
        print("devices ok: " + ", ".join(str(d.relative_to(REPO)) for d in pkgs))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
