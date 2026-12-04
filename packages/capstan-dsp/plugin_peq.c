/* SPDX-License-Identifier: MIT
 * Capstan Parametric EQ (public, designed from scratch): up to 16 arbitrary RBJ-cookbook biquad filters
 * (PK peaking, LS low shelf, HS high shelf, LP low-pass, HP high-pass) run in series in double precision.
 * Compatible with AutoEQ / EqualizerAPO parametric profiles. Preamp is applied by the host via peq_preamp_db.
 *
 * Settings:
 *   peq_bands=TYPE:FC:GAIN_DB:Q;...   (semicolon-separated; empty = flat passthrough)
 *   Types: PK, LS, HS, LP, HP (case-insensitive)
 *   Ranges: FC 10..24000 Hz (bands >= 0.45*rate skipped), GAIN -24..+24 dB, Q 0.1..20.0 */
#include "capstan-dsp-plugin.h"
#include <ctype.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define MAX_PEQ_BANDS 16

enum { FT_PK = 1, FT_LS, FT_HS, FT_LP, FT_HP };

typedef struct {
	int type;
	double fc, gain, q;
} peq_spec;

typedef struct {
	double b0, b1, b2, a1, a2, z[2][2];
} biquad;

typedef struct {
	biquad bq[MAX_PEQ_BANDS];
	int n;
} peq;

static int parse_type(const char *s, size_t len)
{
	if (len != 2)
		return 0;
	char a = (char)toupper((unsigned char)s[0]);
	char b = (char)toupper((unsigned char)s[1]);
	if (a == 'P' && b == 'K') return FT_PK;
	if (a == 'L' && b == 'S') return FT_LS;
	if (a == 'H' && b == 'S') return FT_HS;
	if (a == 'L' && b == 'P') return FT_LP;
	if (a == 'H' && b == 'P') return FT_HP;
	return 0;
}

static int parse_peq(const char *s, peq_spec out[MAX_PEQ_BANDS])
{
	int n = 0;
	while (*s == ' ' || *s == '\t') s++;
	if (!*s)
		return 0;
	while (*s) {
		if (n >= MAX_PEQ_BANDS)
			return -1;
		const char *c1 = strchr(s, ':');
		if (!c1)
			return -1;
		int type = parse_type(s, (size_t)(c1 - s));
		if (!type)
			return -1;
		char *end = NULL;
		double fc = strtod(c1 + 1, &end);
		if (end == c1 + 1 || *end != ':' || !(fc >= 10.0 && fc <= 24000.0))
			return -1;
		const char *gstart = end + 1;
		double gain = strtod(gstart, &end);
		if (end == gstart || *end != ':' || !(gain >= -24.0 && gain <= 24.0))
			return -1;
		const char *qstart = end + 1;
		double q = strtod(qstart, &end);
		if (end == qstart || !(q >= 0.1 && q <= 20.0))
			return -1;
		out[n].type = type;
		out[n].fc = fc;
		out[n].gain = gain;
		out[n].q = q;
		n++;
		if (*end == ';') {
			s = end + 1;
			if (!*s)
				break;
		} else if (!*end) {
			break;
		} else {
			return -1;
		}
	}
	return n;
}

static void design_biquad(biquad *bq, const peq_spec *sp, unsigned rate)
{
	double w0 = 2.0 * M_PI * sp->fc / (double)rate;
	double cw = cos(w0), sw = sin(w0);
	double alpha = sw / (2.0 * sp->q);
	double A = pow(10.0, sp->gain / 40.0);
	double b0 = 1.0, b1 = 0.0, b2 = 0.0, a0 = 1.0, a1 = 0.0, a2 = 0.0;

	switch (sp->type) {
	case FT_PK:
		b0 = 1.0 + alpha * A;
		b1 = -2.0 * cw;
		b2 = 1.0 - alpha * A;
		a0 = 1.0 + alpha / A;
		a1 = -2.0 * cw;
		a2 = 1.0 - alpha / A;
		break;
	case FT_LS: {
		double tsa = 2.0 * sqrt(A) * alpha;
		b0 = A * ((A + 1.0) - (A - 1.0) * cw + tsa);
		b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cw);
		b2 = A * ((A + 1.0) - (A - 1.0) * cw - tsa);
		a0 = (A + 1.0) + (A - 1.0) * cw + tsa;
		a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cw);
		a2 = (A + 1.0) + (A - 1.0) * cw - tsa;
		break;
	}
	case FT_HS: {
		double tsa = 2.0 * sqrt(A) * alpha;
		b0 = A * ((A + 1.0) + (A - 1.0) * cw + tsa);
		b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cw);
		b2 = A * ((A + 1.0) + (A - 1.0) * cw - tsa);
		a0 = (A + 1.0) - (A - 1.0) * cw + tsa;
		a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cw);
		a2 = (A + 1.0) - (A - 1.0) * cw - tsa;
		break;
	}
	case FT_LP:
		b0 = (1.0 - cw) * 0.5;
		b1 = 1.0 - cw;
		b2 = (1.0 - cw) * 0.5;
		a0 = 1.0 + alpha;
		a1 = -2.0 * cw;
		a2 = 1.0 - alpha;
		break;
	case FT_HP:
		b0 = (1.0 + cw) * 0.5;
		b1 = -(1.0 + cw);
		b2 = (1.0 + cw) * 0.5;
		a0 = 1.0 + alpha;
		a1 = -2.0 * cw;
		a2 = 1.0 - alpha;
		break;
	}
	bq->b0 = b0 / a0;
	bq->b1 = b1 / a0;
	bq->b2 = b2 / a0;
	bq->a1 = a1 / a0;
	bq->a2 = a2 / a0;
}

static void *create(unsigned rate, const char *const *kv)
{
	peq_spec specs[MAX_PEQ_BANDS];
	int ns = parse_peq(capstan_dsp_kv(kv, "peq_bands", ""), specs);
	if (rate < 8000 || ns < 0)
		return NULL;
	peq *p = calloc(1, sizeof *p);
	if (!p)
		return NULL;
	for (int i = 0; i < ns; i++) {
		if (specs[i].fc >= 0.45 * (double)rate)
			continue;
		if ((specs[i].type == FT_PK || specs[i].type == FT_LS || specs[i].type == FT_HS)
		    && fabs(specs[i].gain) < 1e-6)
			continue;
		design_biquad(&p->bq[p->n++], &specs[i], rate);
	}
	return p;
}

static void process(void *h, float *buf, unsigned frames)
{
	peq *p = h;
	if (!p->n)
		return;
	for (unsigned i = 0; i < frames; i++)
		for (int ch = 0; ch < 2; ch++) {
			double x = buf[2 * i + ch];
			for (int b = 0; b < p->n; b++) {  /* transposed direct form II */
				biquad *q = &p->bq[b];
				double y = q->b0 * x + q->z[ch][0];
				q->z[ch][0] = q->b1 * x - q->a1 * y + q->z[ch][1];
				q->z[ch][1] = q->b2 * x - q->a2 * y;
				x = y;
			}
			buf[2 * i + ch] = (float)x;
		}
}

static void destroy(void *h) { free(h); }

static const char *const caps[] = {"peq", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "peq-rbj", "peq", caps, 10, create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
