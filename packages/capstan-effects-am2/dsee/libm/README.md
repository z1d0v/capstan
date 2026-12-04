# Bionic-compatible math functions

A copy of the math functions that Android 11's C library (bionic, arm64) uses for `log10`, `log10f`, `cos`, `sin`,
`sincos`, `expf`, `exp2f` and `powf`, built with the same compiler settings so that their results are the same as on
an Android 11 device, bit for bit. glibc's versions can differ in the last bit, and the DSEE plugin needs the exact
results the vendor library gets on its own platform.

The files are unmodified upstream sources, except for the three tiny compatibility headers in `machine/` and `sys/`:

| files | origin | licence |
|---|---|---|
| `e_*.c`, `k_*.c`, `s_*.c`, `k_*.h`, `math_private.h` | FreeBSD msun, as shipped in AOSP `bionic/libm/upstream-freebsd` (android-11.0.0_r1) | Sun Microsystems permissive notice (in each file) |
| `expf.c`, `exp2f.c`, `exp2f_data.c`, `powf.c`, `powf_log2_data.c`, `math_errf.c`, `math_config.h`, `include/mathlib.h` | Arm optimized-routines, as shipped in AOSP `external/arm-optimized-routines` (android-11.0.0_r1) | MIT (Arm Limited) |
| `freebsd-compat.h` | AOSP `bionic/libm/freebsd-compat.h` | Apache-2.0, see `LICENSE.Apache-2.0` |
| `machine/endian.h`, `sys/cdefs.h`, `sys/types.h` | Capstan, so the sources build against glibc headers | MIT |

The functions are compiled with a `bnc_` prefix (`bnc_prefix.h`, see `../build.sh`) so they never replace the system's libm.
Build flags, as in AOSP: the msun files with `-ffp-contract=off`, the Arm files with `-ffp-contract=fast
-DHAVE_FAST_FMA=1 -DWANT_ERRNO=0`, all with `-fno-math-errno -DFLT_EVAL_METHOD=0`.
