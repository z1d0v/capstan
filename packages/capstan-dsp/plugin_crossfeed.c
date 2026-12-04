/* SPDX-License-Identifier: MIT
 * Capstan Bauer/BS2B headphone crossfeed (public, designed from scratch).
 *
 * Complementary 1-pole low-pass crossfeed network:
 *   cross(x)  = g * LP_fc(x),    g = r / (1 + r),   r = 10^(-feed_db / 20)
 *   L_out     = L - cross(L) + cross(R)
 *   R_out     = R - cross(R) + cross(L)
 *
 * Properties:
 *   - Strictly unity (0 dB flat, zero coloration) on mono/center signals at every frequency.
 *   - Exact `feed_db` channel separation at DC (direct/cross = 1/r), rolling off to full
 *     stereo separation above `fc`.
 *   - Never boosts peak energy on uncorrelated stereo signals.
 *
 * Settings:
 *   crossfeed=default|cmoy|jmeier|subtle|<fc_hz>,<feed_db>
 *   Presets: default (700 Hz, 4.5 dB), cmoy (700 Hz, 6.0 dB), jmeier (650 Hz, 9.5 dB),
 *            subtle (700 Hz, 12.0 dB). Custom ranges: fc 300..2000 Hz, feed_db 1..15 dB. */
#include "capstan-dsp-plugin.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
	double a;       /* 1 - exp(-2*pi*fc/rate) */
	double g;       /* crossfeed DC gain: r / (1 + r) */
	double lp_l;
	double lp_r;
} crossfeed;

static int parse_crossfeed(const char *s, double *fc, double *feed_db)
{
	if (!s || !*s || !strcmp(s, "off"))
		return -1;
	if (!strcmp(s, "default") || !strcmp(s, "on")) {
		*fc = 700.0; *feed_db = 4.5; return 0;
	}
	if (!strcmp(s, "cmoy")) {
		*fc = 700.0; *feed_db = 6.0; return 0;
	}
	if (!strcmp(s, "jmeier")) {
		*fc = 650.0; *feed_db = 9.5; return 0;
	}
	if (!strcmp(s, "subtle")) {
		*fc = 700.0; *feed_db = 12.0; return 0;
	}
	char *end = NULL;
	double f = strtod(s, &end);
	if (end == s || *end != ',' || !(f >= 300.0 && f <= 2000.0))
		return -1;
	const char *dstart = end + 1;
	double d = strtod(dstart, &end);
	if (end == dstart || *end != '\0' || !(d >= 1.0 && d <= 15.0))
		return -1;
	*fc = f;
	*feed_db = d;
	return 0;
}

static void *create(unsigned rate, const char *const *kv)
{
	double fc = 0.0, feed_db = 0.0;
	if (rate < 8000 || parse_crossfeed(capstan_dsp_kv(kv, "crossfeed", "off"), &fc, &feed_db))
		return NULL;
	crossfeed *c = calloc(1, sizeof *c);
	if (!c)
		return NULL;
	double r = pow(10.0, -feed_db / 20.0);
	c->a = 1.0 - exp(-2.0 * M_PI * fc / (double)rate);
	c->g = r / (1.0 + r);
	return c;
}

static void process(void *h, float *buf, unsigned frames)
{
	crossfeed *c = h;
	double a = c->a, g = c->g, lp_l = c->lp_l, lp_r = c->lp_r;
	for (unsigned i = 0; i < frames; i++) {
		double l = buf[2 * i];
		double r = buf[2 * i + 1];
		lp_l += a * (l - lp_l);
		lp_r += a * (r - lp_r);
		double cl = g * lp_l;
		double cr = g * lp_r;
		buf[2 * i] = (float)(l - cl + cr);
		buf[2 * i + 1] = (float)(r - cr + cl);
	}
	c->lp_l = lp_l;
	c->lp_r = lp_r;
}

static void destroy(void *h) { free(h); }

static const char *const caps[] = {"crossfeed", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "crossfeed-bs2b", "crossfeed", caps, 10,
	create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
