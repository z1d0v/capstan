/* SPDX-License-Identifier: MIT
 * Capstan 10-band EQ (public, designed from scratch): RBJ-cookbook peaking biquads at the octave centres
 * 31.25 Hz .. 16 kHz, one octave wide (Q = sqrt(2)), +-10 dB in 0.5 dB steps, run in series in double
 * precision. No internal preamp: the host applies the headroom pre-gain (minus the largest boost).
 * Settings: eq_bands=g1,...,g10 (dB). */
#include "capstan-dsp-plugin.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define BANDS 10
static const double fc[BANDS] = {31.25, 62.5, 125, 250, 500, 1000, 2000, 4000, 8000, 16000};

typedef struct { double b0, b1, b2, a1, a2, z[2][2]; } biquad;
typedef struct { biquad bq[BANDS]; int n; } eq;

static int parse_bands(const char *s, double g[BANDS])
{
	for (int i = 0; i < BANDS; i++) {
		char *end;
		double v = strtod(s, &end);  /* the host runs in the C locale */
		if (end == s || v < -10.0 || v > 10.0)
			return -1;
		g[i] = round(v * 2.0) / 2.0;
		s = end;
		if (i < BANDS - 1) {
			if (*s != ',')
				return -1;
			s++;
		}
	}
	return *s ? -1 : 0;
}

static void *create(unsigned rate, const char *const *kv)
{
	double g[BANDS];
	if (rate < 8000 || parse_bands(capstan_dsp_kv(kv, "eq_bands", "0,0,0,0,0,0,0,0,0,0"), g))
		return NULL;
	eq *e = calloc(1, sizeof *e);
	if (!e)
		return NULL;
	for (int b = 0; b < BANDS; b++) {
		if (g[b] == 0.0 || fc[b] >= 0.45 * rate)
			continue;
		double A = pow(10.0, g[b] / 40.0), w0 = 2.0 * M_PI * fc[b] / rate;
		double alpha = sin(w0) / (2.0 * M_SQRT2), c = cos(w0), a0 = 1.0 + alpha / A;
		biquad *q = &e->bq[e->n++];
		q->b0 = (1.0 + alpha * A) / a0;
		q->b1 = -2.0 * c / a0;
		q->b2 = (1.0 - alpha * A) / a0;
		q->a1 = q->b1;
		q->a2 = (1.0 - alpha / A) / a0;
	}
	return e;
}

static void process(void *h, float *buf, unsigned frames)
{
	eq *e = h;
	if (!e->n)
		return;
	for (unsigned i = 0; i < frames; i++)
		for (int ch = 0; ch < 2; ch++) {
			double x = buf[2 * i + ch];
			for (int b = 0; b < e->n; b++) {  /* transposed direct form II */
				biquad *q = &e->bq[b];
				double y = q->b0 * x + q->z[ch][0];
				q->z[ch][0] = q->b1 * x - q->a1 * y + q->z[ch][1];
				q->z[ch][1] = q->b2 * x - q->a2 * y;
				x = y;
			}
			buf[2 * i + ch] = (float)x;
		}
}

static void destroy(void *h) { free(h); }

static const char *const caps[] = {"eq", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "eq-rbj", "eq", caps, 10, create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
