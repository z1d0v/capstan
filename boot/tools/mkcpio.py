#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Deterministic newc cpio for the Capstan initramfs, plus a per-entry comparison.

  mkcpio.py build STAGEDIR OUT.cpio [--dev PATH:c:MAJ:MIN:MODE ...] [--mtime N] [--entry-mtime PATH=N ...]
                                     [--like REF.cpio]
  mkcpio.py compare A.cpio B.cpio

build: every file and directory under STAGEDIR, names sorted (bytewise), owner 0:0, inode numbers counted
from 1, mtime N (default SOURCE_DATE_EPOCH or 0), nlink like a real filesystem (2 + subdirectories for a
directory), device fields 0, the archive zero-padded to a multiple of 512 like GNU cpio. --dev adds a
character device node (it can't be created rootless in STAGEDIR). Symlinks are stored as symlinks.
--entry-mtime gives one entry its own fixed mtime (a pinned input whose released image carries that timestamp).
--like copies the per-entry host metadata (inode, mtime, nlink, device of the build filesystem) from a reference
archive for entries with the same name, so content can be checked byte for byte against an archive that
was made with GNU cpio on some machine.

compare: lists entries that exist in only one archive or whose mode/content differ, then the metadata-only
differences (inode, mtime, device, nlink) as a count. Exit 0 when the content of every entry matches.
"""
import argparse
import os
import stat
import sys

MAGIC = b"070701"
FIELDS = ("ino", "mode", "uid", "gid", "nlink", "mtime", "filesize", "devmajor", "devminor",
          "rdevmajor", "rdevminor", "namesize", "check")


def parse(data: bytes) -> dict:
    off, out = 0, {}
    while True:
        h = data[off:off + 110]
        if h[:6] != MAGIC:
            raise ValueError(f"bad cpio header at {off}")
        f = dict(zip(FIELDS, (int(h[6 + 8 * i:14 + 8 * i], 16) for i in range(13)), strict=True))
        n0 = off + 110
        name = data[n0:n0 + f["namesize"] - 1].decode()
        d0 = (n0 + f["namesize"] + 3) & ~3
        end = (d0 + f["filesize"] + 3) & ~3
        if name == "TRAILER!!!":
            return out
        out[name] = (f, data[d0:d0 + f["filesize"]])
        off = end


def header(f: dict, name: bytes) -> bytes:
    return MAGIC + b"".join(b"%08X" % f[k] for k in FIELDS) + name


def entry(f: dict, name: str, body: bytes) -> bytes:
    nm = name.encode() + b"\0"
    f = dict(f, namesize=len(nm), filesize=len(body))
    h = header(f, nm)
    h += b"\0" * (-len(h) % 4)
    return h + body + b"\0" * (-len(body) % 4)


def build(args: argparse.Namespace) -> None:
    root = args.stagedir
    mtime = args.mtime if args.mtime is not None else int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    items = {".": os.lstat(root)}
    for dp, dns, fns in os.walk(root):
        for n in dns + fns:
            p = os.path.join(dp, n)
            items[os.path.relpath(p, root)] = os.lstat(p)
    devs = {}
    for spec in args.dev or []:
        path, kind, ma, mi, mode = spec.split(":")
        if kind != "c":
            raise SystemExit(f"only character devices: {spec}")
        devs[path] = (stat.S_IFCHR | int(mode, 8), int(ma), int(mi))
    names = sorted(set(items) | set(devs), key=lambda s: s.encode())
    subdirs = {n: 0 for n in names}
    for n in names:
        if n != "." and n in items and stat.S_ISDIR(items[n].st_mode):
            parent = os.path.dirname(n) or "."
            subdirs[parent] += 1
    ref = parse(open(args.like, "rb").read()) if args.like else {}
    pinned = {}
    for spec in args.entry_mtime or []:
        path, _, n = spec.partition("=")
        if path not in names or not n.isdigit():
            raise SystemExit(f"--entry-mtime: bad spec or no such entry: {spec}")
        pinned[path] = int(n)
    out = bytearray()
    for ino, n in enumerate(names, 1):
        f = dict.fromkeys(FIELDS, 0)
        f.update(ino=ino, mtime=pinned.get(n, mtime), nlink=1)
        if n in devs:
            f["mode"], f["rdevmajor"], f["rdevminor"] = devs[n]
            body = b""
        else:
            st = items[n]
            perm = stat.S_IMODE(st.st_mode)
            if stat.S_ISDIR(st.st_mode):
                f["mode"], f["nlink"], body = stat.S_IFDIR | perm, 2 + subdirs[n], b""
            elif stat.S_ISLNK(st.st_mode):
                f["mode"], body = stat.S_IFLNK | 0o777, os.readlink(os.path.join(root, n)).encode()
            elif stat.S_ISREG(st.st_mode):
                f["mode"] = stat.S_IFREG | perm
                body = open(os.path.join(root, n), "rb").read()
            else:
                raise SystemExit(f"unsupported file type: {n}")
        if n in ref:
            for k in ("ino", "mtime", "devmajor", "devminor", "nlink"):
                f[k] = ref[n][0][k]
        out += entry(f, n, body)
    t = dict.fromkeys(FIELDS, 0)
    t["nlink"] = 1
    out += entry(t, "TRAILER!!!", b"")
    out += b"\0" * (-len(out) % 512)
    with open(args.out, "wb") as fh:
        fh.write(out)
    print(f"{args.out}: {len(names)} entries, {len(out)} bytes")


def compare(args: argparse.Namespace) -> int:
    a, b = (parse(open(p, "rb").read()) for p in (args.a, args.b))
    bad = 0
    for n in sorted(set(a) - set(b)):
        print(f"only in {args.a}: {n}")
        bad += 1
    for n in sorted(set(b) - set(a)):
        print(f"only in {args.b}: {n}")
        bad += 1
    meta = 0
    for n in sorted(set(a) & set(b)):
        (fa, da), (fb, db) = a[n], b[n]
        what = []
        if fa["mode"] != fb["mode"]:
            what.append(f"mode {fa['mode']:o} -> {fb['mode']:o}")
        if (fa["rdevmajor"], fa["rdevminor"]) != (fb["rdevmajor"], fb["rdevminor"]):
            what.append("rdev")
        if da != db:
            what.append(f"content ({len(da)} -> {len(db)} bytes)")
        if what:
            print(f"differs: {n}: {', '.join(what)}")
            bad += 1
        elif any(fa[k] != fb[k] for k in ("ino", "mtime", "devmajor", "devminor", "nlink", "uid", "gid")):
            meta += 1
    print(f"{len(a)} / {len(b)} entries; {bad} differ in name, mode or content; {meta} differ only in metadata")
    return 0 if bad == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build")
    b.add_argument("stagedir")
    b.add_argument("out")
    b.add_argument("--dev", action="append")
    b.add_argument("--mtime", type=int)
    b.add_argument("--entry-mtime", action="append")
    b.add_argument("--like")
    c = sp.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    args = ap.parse_args()
    if args.cmd == "build":
        build(args)
        return 0
    return compare(args)


if __name__ == "__main__":
    sys.exit(main())
