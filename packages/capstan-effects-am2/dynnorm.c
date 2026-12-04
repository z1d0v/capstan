/* SPDX-License-Identifier: MIT */
#include "dynnorm.h"
#include <math.h>
#include <string.h>

int dynnorm_init(dynnorm *d, double fs, int mode) {
    memset(d, 0, sizeof *d);
    int fam48;
    if (fs == 44100 || fs == 88200 || fs == 176400) fam48 = 0;
    else if (fs == 48000 || fs == 96000 || fs == 192000) fam48 = 1;
    else return -1;                                     /* the player's 6 rates only */
    d->fs = fs;
    d->block = fs <= 48000 ? 8 : fs <= 96000 ? 16 : 32;
    /* time constants: attack tau 10 ms, release tau 8 s, per block period */
    double tb = d->block / fs;
    (void)fam48;
    d->att = 1.0 - exp(-tb / 0.010);
    d->rel = exp(-tb / 8.0);
    double U = mode ? -25.0 : -22.0, L = mode ? -26.0 : -23.0;
    d->upper_ln = U / 20.0 * log(10.0); d->lower_ln = L / 20.0 * log(10.0);
    d->slope_hi = 0.6;      /* 2.5:1 */
    d->slope_lo = 0.425;
    d->makeup = pow(10.0, (mode ? 10.0 : 12.0) / 20.0);
    d->env = 0.0; d->gain = 1.0;
    return 0;
}

static double gain_for_env(const dynnorm *d, double env) {
    double l = log(env > 1e-9 ? env : 1e-9), g = 0.0;
    if (l > d->upper_ln)      g = -(l - d->upper_ln) * d->slope_hi;
    else if (l < d->lower_ln) g = -(d->lower_ln - l) * d->slope_lo;
    if (g < -7.0) g = -7.0;                 /* gain reduction is capped at e^-7 */
    return exp(g);
}

double dynnorm_static_out_db(const dynnorm *d, double in_db) {
    double env = pow(10.0, in_db / 20.0);
    return in_db + 20.0 * log10(gain_for_env(d, env) * d->makeup);
}

static inline float sat(double x, int soft) {
    if (!soft) return (float)(x > 1.0 ? 1.0 : x < -1.0 ? -1.0 : x);
    /* soft knee above -3 dBFS (Capstan's option; the player hard-saturates) */
    const double k = 0.7071;
    double a = fabs(x); if (a <= k) return (float)x;
    double y = k + (1.0 - k) * tanh((a - k) / (1.0 - k));
    return (float)(x < 0 ? -y : y);
}

void dynnorm_process_f32(dynnorm *d, float *b, int frames) {
    for (int i = 0; i < frames; i++) {
        if (d->pos == 0) {
            /* the block peak is taken on the *current* block, then its gain applied to it */
            double pk = 0.0; int n = d->block; if (i + n > frames) n = frames - i;
            for (int k = 0; k < n; k++) { double a = fabs(b[2 * (i + k)]), c = fabs(b[2 * (i + k) + 1]); if (a > pk) pk = a; if (c > pk) pk = c; }
            if (pk > d->env) d->env += (pk - d->env) * d->att; else d->env *= d->rel;
            d->gain = gain_for_env(d, d->env) * d->makeup;
        }
        b[2 * i]     = sat(b[2 * i] * d->gain, d->soft_limit);
        b[2 * i + 1] = sat(b[2 * i + 1] * d->gain, d->soft_limit);
        if (++d->pos >= d->block) d->pos = 0;
    }
}
