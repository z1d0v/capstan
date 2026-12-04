#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Compare device .ko files with rebuilt ones: vermagic and every imported-symbol modversions CRC
# (via modprobe --dump-modversions).
import sys
import os
import subprocess
dev, out = sys.argv[1], sys.argv[2]
built = {}
for r, _, fs in os.walk(out):
    for f in fs:
        if f.endswith('.ko'): built.setdefault(f, os.path.join(r, f))
def vm(p): return subprocess.run(['/sbin/modinfo', '-F', 'vermagic', p], capture_output=True, text=True).stdout.strip()
def crcs(p):
    o = subprocess.run(['/sbin/modprobe', '--dump-modversions', p], capture_output=True, text=True).stdout
    return {ln.split()[1]: ln.split()[0] for ln in o.splitlines() if len(ln.split()) == 2}
ok = fail = miss = 0; tot = 0
for f in sorted(x for x in os.listdir(dev) if x.endswith('.ko') and not x.startswith('._')):
    if f not in built: print('MISSING', f); miss += 1; continue
    a, b = os.path.join(dev, f), built[f]
    ca, cb = crcs(a), crcs(b); bad = [s for s in ca if s in cb and ca[s] != cb[s]]; tot += len(ca)
    good = vm(a) == vm(b) and not bad
    print(('PASS' if good else 'FAIL'), f, len(ca), 'crcs', ('' if not bad else 'mismatch:' + ','.join(bad[:5])))
    ok += good; fail += (not good)
print(f'pass {ok}  fail {fail}  not built {miss}  crcs checked {tot}')
