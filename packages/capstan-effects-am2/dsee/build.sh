#!/bin/sh
# SPDX-License-Identifier: MIT
# Build the DSEE plugin: OUTDIR/dsee-am2.so, plus OUTDIR/obj/*.o (the same code, for the test helpers).
#   CC=... CFLAGS=... LDFLAGS=... dsee/build.sh OUTDIR [extra compiler flags ...]
# The math functions in libm/ are built with the flags their upstream uses on Android (see libm/README.md):
# they must give bit-identical results, so never build them with -ffast-math or another -ffp-contract.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
pkg=$(dirname "$here")
out=$1
shift
cc=${CC:-cc}
lm=$here/libm
mkdir -p "$out/obj"
base="-fPIC -fvisibility=hidden -O2 -fno-math-errno -DFLT_EVAL_METHOD=0 -include $lm/bnc_prefix.h -I$lm -w"
msun="-D__BIONIC_LP32_USE_LONG_DOUBLE -D_BSD_SOURCE -include freebsd-compat.h -ffp-contract=off"
arm="-I$lm/include -ffp-contract=fast -DHAVE_FAST_FMA=1 -DWANT_ERRNO=0 -DWANT_VMATH=0 -DUSE_GLIBC_ABI=0"
for f in e_log10 e_log10f s_cos s_sin s_sincos k_cos k_sin e_rem_pio2 k_rem_pio2; do
  # shellcheck disable=SC2086
  $cc ${CFLAGS:-} $base $msun -c "$lm/$f.c" -o "$out/obj/m_$f.o"
done
for f in expf exp2f exp2f_data powf powf_log2_data math_errf; do
  # shellcheck disable=SC2086
  $cc ${CFLAGS:-} $base $arm -c "$lm/$f.c" -o "$out/obj/m_$f.o"
done
for f in dsee dsee_gate vendorlib sha256; do
  # shellcheck disable=SC2086
  $cc ${CFLAGS:-} -std=c11 -O2 -D_DEFAULT_SOURCE -Wall -Wextra -ffp-contract=off -fPIC -fvisibility=hidden -I"$here" "$@" \
    -c "$here/$f.c" -o "$out/obj/$f.o"
done
# shellcheck disable=SC2086
$cc ${CFLAGS:-} -std=c11 -O2 -D_DEFAULT_SOURCE -Wall -Wextra -ffp-contract=off -fPIC -fvisibility=hidden -shared -I"$pkg" \
  "$@" ${LDFLAGS:-} -o "$out/dsee-am2.so" "$pkg/plugin_dsee.c" "$out"/obj/*.o -lm
