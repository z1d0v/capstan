#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check that prebuilt (vendor) kernel modules will load on a new kernel build, and what changed in its ABI.

    abicheck.py NEW_OUT [--old OLD_Module.symvers] [--ko MODULE.ko ...]

NEW_OUT is a kernel build dir (Module.symvers, include/config/kernel.release, and its modules). For each --ko file:
  * vermagic: the part after the release must be identical to the new kernel's (with CONFIG_MODVERSIONS the kernel
    ignores the release itself for modules that carry CRCs, see same_magic() in kernel/module.c);
  * every symbol in its __versions table must be exported by the new build (vmlinux or one of its modules) with the
    same CRC; module_layout included.
With --old, every symbol in both symvers files must keep its CRC; symbols that left vmlinux (now in a module) or are
new are listed. Exit status 1 on any mismatch.
"""
import argparse
import os
import subprocess
import sys


def symvers(path):
    d = {}
    for line in open(path):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 3:
            d[p[1]] = (p[0].lower().replace("0x", "").zfill(8), p[2])
    return d


def modinfo(ko, field):
    return subprocess.run(["/sbin/modinfo", "-F", field, ko], capture_output=True, text=True, check=True).stdout.strip()


def versions(ko):
    cmd = ["/sbin/modprobe", "--dump-modversions", ko]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    d = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 2:
            d[p[1]] = p[0].lower().replace("0x", "").zfill(8)
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("new_out")
    ap.add_argument("--old")
    ap.add_argument("--ko", nargs="*", default=[])
    a = ap.parse_args()
    new = symvers(os.path.join(a.new_out, "Module.symvers"))
    rel = open(os.path.join(a.new_out, "include/config/kernel.release")).read().strip()
    # vermagic tail of the new kernel, taken from any module it built
    tail = None
    for r, _, fs in os.walk(a.new_out):
        for f in fs:
            if f.endswith(".ko") and tail is None:
                vm = modinfo(os.path.join(r, f), "vermagic")
                if vm.startswith(rel + " "):
                    tail = vm[len(rel):]
    if tail is None:
        sys.exit("no module of the new build found")
    print(f"new kernel: {rel}, vermagic tail '{tail.strip()}', {len(new)} exported symbols")
    bad = 0
    if a.old:
        old = symvers(a.old)
        changed = sorted(s for s in old if s in new and old[s][0] != new[s][0])
        gone = sorted(s for s in old if s not in new)
        added = sorted(s for s in new if s not in old)
        moved = sorted(s for s in old if s in new and old[s][1] != new[s][1])
        print(f"vs old: {len(old)} symbols; CRC changed {len(changed)}, removed {len(gone)}, added {len(added)}, "
              f"moved between vmlinux/modules {len(moved)}")
        for s in changed:
            print(f"  CRC CHANGED {s}: {old[s][0]} -> {new[s][0]} ({new[s][1]})")
        for s in gone:
            print(f"  removed {s} ({old[s][1]})")
        for s in added:
            print(f"  added {s} ({new[s][1]})")
        for s in moved:
            print(f"  moved {s}: {old[s][1]} -> {new[s][1]}")
        bad += len(changed) + len(gone)
    for ko in a.ko:
        vm = modinfo(ko, "vermagic")
        vt = vm[vm.index(" "):] if " " in vm else ""
        ver = versions(ko)
        miss = sorted(s for s in ver if s not in new)
        mism = sorted(s for s in ver if s in new and new[s][0] != ver[s])
        ok_tail = vt == tail
        status = "PASS" if ok_tail and ver and not miss and not mism else "FAIL"
        bad += status == "FAIL"
        print(f"{status} {os.path.basename(ko)}: vermagic '{vm}' (tail {'same' if ok_tail else 'DIFFERENT'}), "
              f"{len(ver)} CRCs, {len(mism)} mismatched, {len(miss)} not exported")
        if not ver:
            print("  no __versions table: the kernel would compare the full vermagic and refuse it")
        for s in mism:
            print(f"  CRC MISMATCH {s}: module {ver[s]} kernel {new[s][0]}")
        for s in miss:
            print(f"  NOT EXPORTED {s}")
    sys.exit(1 if bad else 0)


main()
