/* SPDX-License-Identifier: MIT
 * dynnorm - the NW-WM1AM2 "Dynamic Normalizer":
 *  - detector: max |L|,|R| over blocks of 8/16/32 samples (44.1-48k / 88.2-96k / 176.4-192k)
 *  - envelope: attack tau 10 ms (one-pole on the block peak, only when rising),
 *              release tau 8 s (multiplicative decay) -> a slow "recent peak" tracker
 *  - static curve in log domain: above U compress with slope 0.6 (2.5:1),
 *    below L expand downward with slope 0.425, unity between L and U
 *  - makeup gain after the gain stage, then saturate
 *  - mode 0: U=-22 dBFS L=-23 dBFS makeup +12 dB;  mode 1 ("gentle"): U=-25 L=-26 makeup +10 dB
 *  - per-block gain (no interpolation), no look-ahead, continuous (not per track). */
#ifndef DYNNORM_H
#define DYNNORM_H
typedef struct {
    double fs; int block;
    double att, rel;          /* per-block coefficients */
    double upper_ln, lower_ln, slope_hi, slope_lo, makeup;
    double env;               /* linear peak envelope */
    int    pos; double blkpeak; double gain;
    int    soft_limit;        /* 1 = our improvement: look-ahead-free soft clip instead of hard saturate */
} dynnorm;
int  dynnorm_init(dynnorm *d, double fs, int mode);
void dynnorm_process_f32(dynnorm *d, float *interleaved_stereo, int frames);
double dynnorm_static_out_db(const dynnorm *d, double in_peak_db);   /* steady-state transfer */
#endif
