/* SPDX-License-Identifier: MIT
 * sony_eq.c - see sony_eq.h and README.md.
 * Each band is a band-pass section from the table added back onto its input (x + bp), bands in series.
 * The section runs in double precision with fused multiply-adds, two samples at a time, in exactly the
 * player's order of operations; its state is kept in double inside a call and rounded to float between
 * calls, and bp is rounded to float before it's added (in float) to x. Build with -ffp-contract=off:
 * the fused operations are the explicit fma() calls. */
#include "sony_eq.h"
#include "sony_eq_tables.h"
#include <math.h>
#include <string.h>

#if defined(__clang__)
#pragma clang fp contract(off)
#elif defined(__GNUC__)
#pragma GCC optimize("fp-contract=off")
#endif

int sony_eq_init(sony_eq *e, int rate, const int half_db[SONY_EQ_BANDS])
{
	int r = -1;
	for (int i = 0; i < 6; i++)
		if (sony_eq_rates[i] == rate)
			r = i;
	if (r < 0)
		return -1;
	memset(e, 0, sizeof *e);
	for (int b = 0; b < SONY_EQ_BANDS; b++) {
		int h = half_db[b] > 20 ? 20 : half_db[b] < -20 ? -20 : half_db[b];
		e->c[b] = h ? sony_eq_coef[r][b][20 - h] : NULL;
	}
	return 0;
}

/* One band, one channel: n samples (even) from x (stride 2) into bp (stride 1). */
static void section(const float *c, float st[4], const float *x, float *bp, unsigned n)
{
	const double c0 = c[0], c1 = c[1], c2 = c[2], c3 = c[3], c4 = c[4];
	double x1 = st[0], x2 = st[1], y1 = st[2], y2 = st[3];
	unsigned i = 0;
	for (; i + 1 < n; i += 2) {
		const double xa = x[2 * i], xb = x[2 * (i + 1)];
		double ya = c1 * x1;
		ya = fma(c2, x2, ya);
		ya = fma(c3, y1, ya);
		ya = fma(c4, y2, ya);
		ya = fma(c0, xa, ya);
		double yb = c2 * x1;
		yb = fma(c4, y1, yb);
		yb = fma(c1, xa, yb);
		yb = fma(c0, xb, yb);
		yb = fma(c3, ya, yb);
		bp[i] = (float)ya;
		bp[i + 1] = (float)yb;
		x2 = xa; x1 = xb;
		y2 = ya; y1 = yb;
	}
	if (i < n) {  /* odd tail (end of a stream): first half of a pair only */
		const double xa = x[2 * i];
		double ya = c1 * x1;
		ya = fma(c2, x2, ya);
		ya = fma(c3, y1, ya);
		ya = fma(c4, y2, ya);
		ya = fma(c0, xa, ya);
		bp[i] = (float)ya;
		x2 = x1; x1 = xa;
		y2 = y1; y1 = ya;
	}
	st[0] = (float)x1; st[1] = (float)x2; st[2] = (float)y1; st[3] = (float)y2;
}

void sony_eq_process(sony_eq *e, float *buf, unsigned frames, float *scratch)
{
	for (int b = 0; b < SONY_EQ_BANDS; b++) {
		if (!e->c[b])
			continue;
		for (int ch = 0; ch < 2; ch++) {
			section(e->c[b], e->s[b][ch], buf + ch, scratch, frames);
			for (unsigned i = 0; i < frames; i++)
				buf[2 * i + ch] = buf[2 * i + ch] + scratch[i];
		}
	}
	for (unsigned i = 0; i < 2 * frames; i++)  /* the player clips to +-1 after the EQ */
		buf[i] = buf[i] > 1.0f ? 1.0f : buf[i] < -1.0f ? -1.0f : buf[i];
}
