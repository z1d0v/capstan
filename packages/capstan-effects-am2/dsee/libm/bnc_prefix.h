/* SPDX-License-Identifier: MIT
 * Capstan: included before each libm source (-include) so its functions get a bnc_ prefix and never stand in
 * for the system's libm. <math.h> comes first so the system declarations keep their own names. */
#pragma once
#include <math.h>
#define log10 bnc_log10
#define log10f bnc_log10f
#define cos bnc_cos
#define sin bnc_sin
#define sincos bnc_sincos
#define expf bnc_expf
#define exp2f bnc_exp2f
#define powf bnc_powf
