/* SPDX-License-Identifier: MIT
 * capstan-dsp plugin "eq.am2": the player's own 10-band EQ (sony_eq.c). Takes priority over the
 * public eq-rbj plugin; at rates it doesn't support (below 44.1k, 352.8k/384k) the host falls back to eq-rbj.
 * Settings: eq_bands = g1,...,g10 in dB (+-10, 0.5 dB steps). */
#include "capstan-dsp-plugin.h"
#include "sony_eq.h"
#include <math.h>
#include <stdlib.h>

typedef struct { sony_eq eq; float scratch[CAPSTAN_DSP_MAX_FRAMES]; } handle;

static void *create(unsigned rate, const char *const *kv)
{
	const char *s = capstan_dsp_kv(kv, "eq_bands", "0,0,0,0,0,0,0,0,0,0");
	int h[SONY_EQ_BANDS];
	for (int i = 0; i < SONY_EQ_BANDS; i++) {
		char *end;
		double v = strtod(s, &end);
		if (end == s || v < -10.0 || v > 10.0)
			return NULL;
		h[i] = (int)lrint(v * 2.0);
		s = end;
		if (i < SONY_EQ_BANDS - 1 && *s++ != ',')
			return NULL;
	}
	if (*s)
		return NULL;
	handle *p = malloc(sizeof *p);
	if (!p || sony_eq_init(&p->eq, (int)rate, h)) {
		free(p);
		return NULL;
	}
	return p;
}

static void process(void *h, float *buf, unsigned frames)
{
	handle *p = h;
	sony_eq_process(&p->eq, buf, frames, p->scratch);
}
static void destroy(void *h) { free(h); }

static const char *const caps[] = {"eq.am2", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "eq-am2", "eq", caps, 20, create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
