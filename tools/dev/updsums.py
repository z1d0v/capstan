#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Refresh sha256sums=() in Capstan PKGBUILDs for their local source files.

  tools/dev/updsums.py [--check] [packages/<name> ...]   (default: every packages/*/PKGBUILD and the device
                                                          packages, devices/*/*/PKGBUILD)

Local files (no "://") are hashed; entries for downloaded sources keep their pinned value (they are checked by
makepkg, not here), and .sig files stay SKIP. --check exits 1 when a PKGBUILD is out of date (used by CI).
The arrays are read by bash itself, so any PKGBUILD syntax makepkg accepts works.
"""
import hashlib
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
DUMP = r'''source "$1" || exit 1; printf '%s\0' "${#source[@]}" "${source[@]}" "${#sha256sums[@]}" "${sha256sums[@]}"'''


def arrays(pkgbuild: pathlib.Path):
    # bash runs in the PKGBUILD's directory, so it must get an absolute path (a relative one given on the command line
    # would be looked up again from there, fail, and read as "no sources", i.e. always up to date).
    pkgbuild = pkgbuild.resolve()
    out = subprocess.run(["bash", "-c", DUMP, "_", str(pkgbuild)], cwd=pkgbuild.parent,
                         capture_output=True, check=True).stdout.decode().split("\0")
    n = int(out[0])
    src = out[1:1 + n]
    m = int(out[1 + n])
    sums = out[2 + n:2 + n + m]
    return src, sums


def wanted(pkgbuild: pathlib.Path):
    src, sums = arrays(pkgbuild)
    new = []
    for i, s in enumerate(src):
        name, _, url = s.partition("::")
        target = url or name
        if "://" in target:
            new.append(sums[i] if i < len(sums) and sums[i] else "SKIP")
        else:
            f = pkgbuild.parent / name
            new.append(hashlib.sha256(f.read_bytes()).hexdigest())
    return sums, new


def shown(pb: pathlib.Path) -> str:
    """The PKGBUILD's path relative to the repository, or as given when it is outside it."""
    try:
        return str(pb.relative_to(REPO))
    except ValueError:
        return str(pb)


def main(argv):
    check = "--check" in argv
    # Paths on the command line may be relative to the current directory (or name the PKGBUILD itself).
    named = [pathlib.Path(a).resolve() for a in argv if a != "--check"]
    dirs = [d.parent if d.name == "PKGBUILD" else d for d in named] or (sorted((REPO / "packages").glob("*/"))
                                                                     + sorted((REPO / "devices").glob("*/*/")))
    stale = 0
    for d in dirs:
        pb = d / "PKGBUILD"
        if not pb.is_file():
            if named:
                raise SystemExit(f"{d}: no PKGBUILD")
            continue
        old, new = wanted(pb)
        if old == new:
            continue
        stale += 1
        if check:
            print(f"{shown(pb)}: sha256sums out of date")
            continue
        text = pb.read_text()
        body = "\n".join(f"            '{h}'" for h in new).lstrip()
        block = f"sha256sums=({body})"
        text, n = re.subn(r"^sha256sums=\((?:[^()]|\n)*?\)", lambda _, b=block: b, text, count=1, flags=re.M)
        if n != 1:
            raise SystemExit(f"{pb}: no sha256sums=() block")
        pb.write_text(text)
        print(f"{shown(pb)}: updated {len(new)} sums")
    return 1 if (check and stale) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
