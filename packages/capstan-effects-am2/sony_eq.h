/* SPDX-License-Identifier: MIT
 * sony_eq - the NW-WM1AM2 10-band EQ with the player's own coefficient tables (sony_eq_tables.h).
 * 10 octave bands 31.25 Hz .. 16 kHz in series, +-10 dB in 0.5 dB steps, 44.1k..192k. */
#ifndef SONY_EQ_H
#define SONY_EQ_H
#define SONY_EQ_BANDS 10
typedef struct {
	const float *c[SONY_EQ_BANDS];   /* 5 coefficients per band, NULL = band at 0 dB */
	float s[SONY_EQ_BANDS][2][4];    /* per band, per channel: x[n-1], x[n-2], bp[n-1], bp[n-2] */
} sony_eq;
/* half_db: gain per band in 0.5 dB steps, -20..20. Returns 0, or -1 for an unsupported rate. */
int  sony_eq_init(sony_eq *e, int rate, const int half_db[SONY_EQ_BANDS]);
/* Interleaved stereo, in place. The player's routine works on sample pairs; an odd tail is handled too.
 * scratch: at least `frames` floats. */
void sony_eq_process(sony_eq *e, float *buf, unsigned frames, float *scratch);
#endif
