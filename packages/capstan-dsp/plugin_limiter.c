/* SPDX-License-Identifier: MIT
 * Capstan final limiter: look-ahead peak limiter with a hard ceiling (default -1 dBFS), no soft clip.
 * 1 ms look-ahead (the gain is down before a peak arrives), 100 ms release, then a hard clamp at the
 * ceiling so nothing above it ever leaves the chain. Settings: limiter_ceiling_db (default -1). */
#include "capstan-dsp-plugin.h"
#include <math.h>
#include <stdlib.h>

typedef struct {
	unsigned la, pos;          /* look-ahead frames, ring position */
	float *delay;              /* la+1 stereo frames */
	/* Minimum of the gain needed over the last la+1 frames, kept as a monotonic queue (ascending values, oldest
	 * first): O(1) per frame instead of a scan of the window, which at 176.4/192 kHz meant ~180 compares per
	 * frame. Same minimum, so the output is bit-identical to the scan (tests/limiter-reference.c). */
	float *qv;                 /* queue values */
	unsigned long long *qt;    /* their frame numbers */
	unsigned qh, qn;           /* head index, length (ring of la+1) */
	unsigned long long t;      /* frames seen */
	double ceil, g, rel, att;
} limiter;

static void *create(unsigned rate, const char *const *kv)
{
	double db = atof(capstan_dsp_kv(kv, "limiter_ceiling_db", "-1"));
	if (rate < 8000 || db > 0.0 || db < -20.0)
		return NULL;
	limiter *l = calloc(1, sizeof *l);
	if (!l)
		return NULL;
	l->la = rate / 1000 ? rate / 1000 : 1;
	l->delay = calloc(2 * (l->la + 1), sizeof(float));
	l->qv = malloc((l->la + 1) * sizeof(float));
	l->qt = malloc((l->la + 1) * sizeof(unsigned long long));
	if (!l->delay || !l->qv || !l->qt) {
		free(l->delay); free(l->qv); free(l->qt); free(l);
		return NULL;
	}
	l->ceil = pow(10.0, db / 20.0);
	l->g = 1.0;
	l->rel = 1.0 - exp(-1.0 / (0.100 * rate));
	l->att = 1.0 - exp(-4.0 / l->la);  /* reaches the target well within the look-ahead */
	return l;
}

static void process(void *h, float *buf, unsigned frames)
{
	limiter *l = h;
	const unsigned n = l->la + 1;
	for (unsigned i = 0; i < frames; i++) {
		float in_l = buf[2 * i], in_r = buf[2 * i + 1];
		double pk = fmax(fabs(in_l), fabs(in_r));
		float need = pk > l->ceil ? (float)(l->ceil / pk) : 1.0f;
		/* the frame that leaves the window goes first, then the queued values that can no longer be the minimum */
		if (l->qn && l->qt[l->qh] + n <= l->t) {
			l->qh = l->qh + 1 == n ? 0 : l->qh + 1;
			l->qn--;
		}
		while (l->qn) {
			unsigned b = l->qh + l->qn - 1;
			if (l->qv[b >= n ? b - n : b] < need)
				break;
			l->qn--;
		}
		unsigned tail = l->qh + l->qn;
		if (tail >= n)
			tail -= n;
		l->qv[tail] = need;
		l->qt[tail] = l->t++;
		l->qn++;
		double target = l->qv[l->qh];  /* never above 1: every value is <= 1, as the window's start-up 1.0s were */
		l->g += (target - l->g) * (target < l->g ? l->att : l->rel);
		if (l->g < target - 1.0) l->g = target;
		unsigned out = (l->pos + 1) % n;  /* oldest frame leaves the delay line */
		double ol = l->delay[2 * out] * l->g, orr = l->delay[2 * out + 1] * l->g;
		l->delay[2 * l->pos] = in_l;
		l->delay[2 * l->pos + 1] = in_r;
		l->pos = out;
		buf[2 * i] = (float)fmax(-l->ceil, fmin(l->ceil, ol));
		buf[2 * i + 1] = (float)fmax(-l->ceil, fmin(l->ceil, orr));
	}
}

static void destroy(void *h)
{
	limiter *l = h;
	free(l->delay);
	free(l->qv);
	free(l->qt);
	free(l);
}

static const char *const caps[] = {"limiter", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "limiter", "limiter", caps, 10, create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
