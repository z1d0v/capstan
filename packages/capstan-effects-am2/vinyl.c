/* SPDX-License-Identifier: MIT
 * Vinyl colour stage (see vinyl.h). Double precision inside, float in and out. */
#include "vinyl.h"
#include "dsee/sha256.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ---- CSV ---- */
#define MAX_COLS 1200

typedef struct { const char *name[MAX_COLS]; int nname; char *hbuf; char *rbuf; const char *val[MAX_COLS]; int nval; } csvrow;

static int split(char *line, const char **out, int max)
{
	int n = 0;
	char *s = line;
	for (;;) {
		char *c = strchr(s, ',');
		if (c)
			*c = 0;
		if (n < max)
			out[n++] = s;
		if (!c)
			break;
		s = c + 1;
	}
	return n;
}

static char *dupline(const char *p, const char *end)
{
	const char *e = memchr(p, '\n', (size_t)(end - p));
	size_t n = e ? (size_t)(e - p) : (size_t)(end - p);
	char *s = malloc(n + 1);
	if (!s)
		return NULL;
	memcpy(s, p, n);
	s[n] = 0;
	if (n && s[n - 1] == '\r')
		s[n - 1] = 0;
	return s;
}

static const char *col(const csvrow *r, const char *name)
{
	for (int i = 0; i < r->nname && i < r->nval; i++)
		if (!strcmp(r->name[i], name))
			return r->val[i];
	return NULL;
}

static int missing;
static double num(const csvrow *r, const char *fmt, int a, int b)
{
	char key[96];
	snprintf(key, sizeof key, fmt, a, b);
	const char *v = col(r, key);
	if (!v) {
		missing++;
		return 0.0;
	}
	while (*v == ' ')
		v++;
	return *v ? strtod(v, NULL) : 0.0;
}

static void bank(const csvrow *r, const char *pfx, vinyl_sect_param *s, int n)
{
	for (int i = 0; i < n; i++)
		for (int ch = 0; ch < 2; ch++) {
			char f[96];
			snprintf(f, sizeof f, "%s_iir2_type[%%d][%%d]", pfx); if (ch == 0) s[i].type = (int)num(r, f, i, ch);
			snprintf(f, sizeof f, "%s_iir2_order[%%d][%%d]", pfx); if (ch == 0) s[i].order = (int)num(r, f, i, ch);
			snprintf(f, sizeof f, "%s_iir2_fc[%%d][%%d]", pfx); s[i].fc[ch] = (int)num(r, f, i, ch);
			snprintf(f, sizeof f, "f_%s_iir2_gain[%%d][%%d]", pfx); s[i].gain[ch] = num(r, f, i, ch);
			snprintf(f, sizeof f, "f_%s_iir2_qval[%%d][%%d]", pfx); s[i].q[ch] = num(r, f, i, ch);
			static const char *const rn[5] = {"a0", "a1", "a2", "b1", "b2"};
			for (int k = 0; k < 5; k++) {
				snprintf(f, sizeof f, "f_%s_iir2_%s[%%d][%%d]", pfx, rn[k]);
				s[i].raw[k][ch] = num(r, f, i, ch);
			}
		}
}

int vinyl_parse(const char *csv, size_t len, int type, vinyl_params *o, char *err, size_t errlen)
{
	if (type < 0 || type >= VINYL_TYPES) {
		snprintf(err, errlen, "vinyl type %d is not 0..%d", type, VINYL_TYPES - 1);
		return -1;
	}
	const char *end = csv + len, *p = csv;
	csvrow r;
	memset(&r, 0, sizeof r);
	r.hbuf = dupline(p, end);
	if (!r.hbuf) {
		snprintf(err, errlen, "out of memory");
		return -1;
	}
	r.nname = split(r.hbuf, r.name, MAX_COLS);
	if (r.nname < 100 || !col(&r, "vinyl_vib_is_enable")) {
		/* col() needs values too; check the header alone */
		int ok = 0;
		for (int i = 0; i < r.nname; i++)
			ok |= !strcmp(r.name[i], "vinyl_vib_is_enable");
		if (!ok) {
			free(r.hbuf);
			snprintf(err, errlen, "not a Vinyl Processor settings file (no vinyl_vib_is_enable column)");
			return -1;
		}
	}
	int found = 0;
	while ((p = memchr(p, '\n', (size_t)(end - p))) && ++p < end) {
		char *line = dupline(p, end);
		if (!line)
			break;
		const char *v[MAX_COLS];
		int n = split(line, v, MAX_COLS);
		char *e;
		long t = strtol(v[0], &e, 10);
		if (n > 1 && e != v[0] && *e == 0 && t == type) {
			r.rbuf = line;
			memcpy(r.val, v, sizeof(const char *) * (size_t)n);
			r.nval = n;
			found = 1;
			break;
		}
		free(line);
	}
	if (!found) {
		free(r.hbuf);
		snprintf(err, errlen, "vinyl type %d not in the file", type);
		return -1;
	}
	missing = 0;
	memset(o, 0, sizeof *o);
	o->vib_on = (int)num(&r, "vinyl_vib_is_enable", 0, 0) != 0;
	o->arm_on = (int)num(&r, "arm_resonance_is_enable", 0, 0) != 0;
	o->scratch_on = (int)num(&r, "stylus_scratch_is_enable", 0, 0) != 0;
	o->surface_on = (int)num(&r, "surface_noise_is_enable", 0, 0) != 0;
	o->cart_on = (int)num(&r, "cartridge_is_enable", 0, 0) != 0;
	o->vib_delay_us = (unsigned)num(&r, "uvinyl_vib_delay_time_usec", 0, 0);
	bank(&r, "vinyl_vib", o->vib, 10);
	bank(&r, "stylus_scratch", o->scratch, 10);
	bank(&r, "cartridge", o->cart, 10);
	{
		int m0 = missing;
		bank(&r, "surface_noise", o->surface, VINYL_MAX_SECT);
		o->n_surface = VINYL_MAX_SECT;
		(void)m0;
	}
	for (int ch = 0; ch < 2; ch++) {
		o->vib_gain[ch] = num(&r, "f_vinyl_vib_gain[%d]", ch, 0);
		o->scratch_gain[ch] = num(&r, "f_stylus_scratch_gain[%d]", ch, 0);
		o->mls_gain[ch] = num(&r, "f_surface_noise_mls_gain[%d]", ch, 0);
		o->surf_a_gain[ch] = num(&r, "f_surface_noise_a_gain[%d]", ch, 0);
		o->cart_pre[ch] = num(&r, "f_cartridge_pre_gain[%d]", ch, 0);
		o->cart_post[ch] = num(&r, "f_cartridge_post_gain[%d]", ch, 0);
		o->orig_gain[ch] = num(&r, "f_original_input_gain[%d]", ch, 0);
		o->final_gain[ch] = num(&r, "f_final_gain[%d]", ch, 0);
	}
	static const char *const an[3] = {"a", "b", "m"};
	for (int k = 0; k < 3; k++) {
		char f[64];
		snprintf(f, sizeof f, "f_arm_resonance_%s_freq", an[k]); o->arm_freq[k] = num(&r, f, 0, 0);
		snprintf(f, sizeof f, "f_arm_resonance_%s_gain", an[k]); o->arm_gain[k] = num(&r, f, 0, 0);
	}
	for (int i = 0; i < 10; i++) {
		o->sg_wave[i] = (int)num(&r, "stylus_scratch_sg_waveform[%d]", i, 0);
		o->sg_freq[i] = num(&r, "f_stylus_scratch_sg_freq[%d]", i, 0);
		o->sg_invert[i] = (int)num(&r, "stylus_scratch_sg_is_invert[%d]", i, 0);
		for (int ch = 0; ch < 2; ch++) {
			o->sg_gain[i][ch] = num(&r, "f_stylus_scratch_sg_gain[%d][%d]", i, ch);
			o->sg_phase[i][ch] = num(&r, "f_stylus_scratch_sg_phase[%d][%d]", i, ch);
		}
	}
	int miss = missing;
	free(r.hbuf);
	free(r.rbuf);
	if (miss) {
		snprintf(err, errlen, "vinyl settings file: %d expected columns missing", miss);
		return -1;
	}
	return 0;
}

int vinyl_load(const char *path, int type, vinyl_params *out, char *err, size_t errlen)
{
	if (!path)
		path = getenv("CAPSTAN_VINYL_FILE");
	if (!path || !*path)
		path = VINYL_DEFAULT_FILE;
	FILE *f = fopen(path, "rb");
	if (!f) {
		snprintf(err, errlen, "%s: not found (copy it from your own firmware: capstan-firmware-extract)", path);
		return -1;
	}
	char *buf = malloc(1 << 20);
	size_t n = buf ? fread(buf, 1, (1 << 20) - 1, f) : 0;
	fclose(f);
	if (!buf || n == 0) {
		free(buf);
		snprintf(err, errlen, "%s: empty or unreadable", path);
		return -1;
	}
	buf[n] = 0;
	const char *any = getenv("CAPSTAN_VINYL_ANY_FILE");
	if (!(any && !strcmp(any, "1"))) {
		char hex[65];
		capstan_sha256_hex(buf, n, hex);
		if (strcmp(hex, VINYL_SHA256)) {
			free(buf);
			snprintf(err, errlen, "%s: sha256 %s does not match the supported firmware's file", path, hex);
			return -1;
		}
	}
	int rc = vinyl_parse(buf, n, type, out, err, errlen);
	free(buf);
	return rc;
}

/* ---- filters: RBJ cookbook, the player's filter-type codes (type % 1000) ---- */
static void bq_set(vinyl_bq *b, double b0, double b1, double b2, double a0, double a1, double a2)
{
	b->b0 = b0 / a0; b->b1 = b1 / a0; b->b2 = b2 / a0; b->a1 = a1 / a0; b->a2 = a2 / a0; b->on = 1;
}

/* 0 = bypass/unusable, 1 = designed */
static int design(vinyl_bq *b, const vinyl_sect_param *s, int ch, unsigned rate)
{
	memset(b, 0, sizeof *b);
	int t = s->type % 1000;
	double fs = rate, fc = s->fc[ch], g = s->gain[ch], q = s->q[ch] > 0 ? s->q[ch] : 0.7071;
	if (t == 0)
		return 0;
	if (t == 1) {  /* raw: y = a0x + a1x1 + a2x2 + b1y1 + b2y2 */
		bq_set(b, s->raw[0][ch], s->raw[1][ch], s->raw[2][ch], 1.0, -s->raw[3][ch], -s->raw[4][ch]);
		return 1;
	}
	if (fc <= 0 || fc >= 0.49 * fs)
		return 0;  /* above the stream's band: leave the signal alone */
	if (s->order == 0)
		return 0;
	double w = 2 * M_PI * fc / fs, cw = cos(w), sw = sin(w), al = sw / (2 * q), A = pow(10.0, g / 40.0);
	if (s->order == 1 && (t == 2 || t == 3)) {
		double k = tan(w / 2);
		if (t == 2)
			bq_set(b, k, k, 0, k + 1, k - 1, 0);
		else
			bq_set(b, 1, -1, 0, k + 1, k - 1, 0);
		return 1;
	}
	switch (t) {
	case 2: bq_set(b, (1 - cw) / 2, 1 - cw, (1 - cw) / 2, 1 + al, -2 * cw, 1 - al); return 1;
	case 3: bq_set(b, (1 + cw) / 2, -(1 + cw), (1 + cw) / 2, 1 + al, -2 * cw, 1 - al); return 1;
	case 4: bq_set(b, q * al, 0, -q * al, 1 + al, -2 * cw, 1 - al); return 1;
	case 5: bq_set(b, al, 0, -al, 1 + al, -2 * cw, 1 - al); return 1;
	case 6: bq_set(b, 1 - al, -2 * cw, 1 + al, 1 + al, -2 * cw, 1 - al); return 1;
	case 7: bq_set(b, 1 + al * A, -2 * cw, 1 - al * A, 1 + al / A, -2 * cw, 1 - al / A); return 1;
	case 8: bq_set(b, 1, -2 * cw, 1, 1 + al, -2 * cw, 1 - al); return 1;
	case 9: {
		double sa = 2 * sqrt(A) * al;
		bq_set(b, A * ((A + 1) - (A - 1) * cw + sa), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - sa),
		       (A + 1) + (A - 1) * cw + sa, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - sa);
		return 1;
	}
	case 10: {
		double sa = 2 * sqrt(A) * al;
		bq_set(b, A * ((A + 1) + (A - 1) * cw + sa), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - sa),
		       (A + 1) - (A - 1) * cw + sa, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - sa);
		return 1;
	}
	default: return 0;
	}
}

static inline double bq_run(vinyl_bq *b, int ch, double x)
{
	if (!b->on)
		return x;
	/* transposed direct form II */
	double y = b->b0 * x + b->z1[ch];
	b->z1[ch] = b->b1 * x - b->a1 * y + b->z2[ch];
	b->z2[ch] = b->b2 * x - b->a2 * y;
	return y;
}

static double db(double v) { return v <= -109.5 ? 0.0 : pow(10.0, v / 20.0); }

enum { G_ORIG, G_VIB, G_SCR, G_MLS, G_SA, G_CPRE, G_CPOST, G_FINAL };

vinyl_state *vinyl_new(const vinyl_params *p, unsigned rate)
{
	if (rate < 8000 || rate > 768000)
		return NULL;
	vinyl_state *s = calloc(1, sizeof *s);
	if (!s)
		return NULL;
	s->p = *p;
	s->rate = rate;
	for (int ch = 0; ch < 2; ch++) {
		for (int i = 0; i < 10; i++) {
			vinyl_bq t;
			design(&t, &p->vib[i], ch, rate); s->vib[i][ch] = t;
			design(&t, &p->scratch[i], ch, rate); s->scratch[i][ch] = t;
			design(&t, &p->cart[i], ch, rate); s->cart[i][ch] = t;
		}
		for (int i = 0; i < p->n_surface; i++) {
			vinyl_bq t;
			design(&t, &p->surface[i], ch, rate);
			s->surface[i][ch] = t;
		}
		s->ga[ch][G_ORIG] = db(p->orig_gain[ch]);
		s->ga[ch][G_VIB] = db(p->vib_gain[ch]);
		s->ga[ch][G_SCR] = db(p->scratch_gain[ch]);
		s->ga[ch][G_MLS] = db(p->mls_gain[ch]);
		s->ga[ch][G_SA] = db(p->surf_a_gain[ch]);
		s->ga[ch][G_CPRE] = db(p->cart_pre[ch]);
		s->ga[ch][G_CPOST] = db(p->cart_post[ch]);
		s->ga[ch][G_FINAL] = db(p->final_gain[ch]);
	}
	for (int k = 0; k < 3; k++) {  /* arm resonances: constant-0-dB-peak band-pass, Q 4, scaled by the gain */
		vinyl_sect_param sp = {5, 2, {(int)lround(p->arm_freq[k]), (int)lround(p->arm_freq[k])}, {0, 0}, {4.0, 4.0}, {{0}}};
		if (p->arm_freq[k] > 0 && p->arm_freq[k] < 0.49 * rate && p->arm_gain[k] > -109.5) {
			/* design with the exact (fractional) frequency */
			double w = 2 * M_PI * p->arm_freq[k] / rate, al = sin(w) / 8.0, g = db(p->arm_gain[k]);
			bq_set(&s->arm[k], al * g, 0, -al * g, 1 + al, -2 * cos(w), 1 - al);
		}
		(void)sp;
	}
	s->dlen = (unsigned)((double)p->vib_delay_us * rate / 1e6 + 0.5);
	if (s->dlen) {
		s->dline = calloc((size_t)s->dlen * 2, sizeof(float));
		if (!s->dline) {
			free(s);
			return NULL;
		}
	}
	s->lfsr[0] = 0x2A5F1C3Du; s->lfsr[1] = 0x1B7E4A91u;
	s->click_len = rate / 2000 + 1;  /* 0.5 ms raised-cosine click */
	s->click = malloc(sizeof(double) * s->click_len);
	if (!s->click) {
		free(s->dline);
		free(s);
		return NULL;
	}
	for (unsigned i = 0; i < s->click_len; i++)
		s->click[i] = 0.5 - 0.5 * cos(2 * M_PI * (i + 0.5) / s->click_len);
	for (int i = 0; i < 10; i++) {
		s->sg_inc[i] = p->sg_freq[i] > 0 ? p->sg_freq[i] / rate : 0.0;
		for (int ch = 0; ch < 2; ch++) {
			double ph = p->sg_phase[i][ch];
			s->sg_pos[i][ch] = ph - floor(ph);
		}
	}
	return s;
}

static inline double mls(unsigned *r)
{
	/* 31-bit maximal-length LFSR (taps 31, 28) */
	unsigned bit = ((*r >> 30) ^ (*r >> 27)) & 1u;
	*r = ((*r << 1) | bit) & 0x7FFFFFFFu;
	return bit ? 1.0 : -1.0;
}

void vinyl_process(vinyl_state *s, float *buf, unsigned frames)
{
	const vinyl_params *p = &s->p;
	for (unsigned n = 0; n < frames; n++) {
		for (int ch = 0; ch < 2; ch++) {
			double x = buf[2 * n + ch], y = x * s->ga[ch][G_ORIG];
			if (p->vib_on && s->dlen) {
				double d = s->dline[2 * s->dpos + ch];
				s->dline[2 * s->dpos + ch] = (float)x;
				for (int i = 0; i < 10; i++)
					d = bq_run(&s->vib[i][ch], ch, d);
				y += d * s->ga[ch][G_VIB];
			}
			if (p->arm_on)
				for (int k = 0; k < 3; k++)
					if (s->arm[k].on)
						y += bq_run(&s->arm[k], ch, x);
			if (p->scratch_on) {
				double c = 0.0;
				for (int i = 0; i < 10; i++) {
					if (!p->sg_wave[i] || s->sg_inc[i] <= 0.0)
						continue;
					double pos = s->sg_pos[i][ch];
					unsigned k = (unsigned)(pos / s->sg_inc[i]);  /* samples since the period started */
					if (k < s->click_len) {
						double v = s->click[k] * db(p->sg_gain[i][ch]);
						c += (p->sg_invert[i] && ch == 1) ? -v : v;
					}
					pos += s->sg_inc[i];
					s->sg_pos[i][ch] = pos >= 1.0 ? pos - 1.0 : pos;
				}
				for (int i = 0; i < 10; i++)
					c = bq_run(&s->scratch[i][ch], ch, c);
				y += c * s->ga[ch][G_SCR];
			}
			if (p->surface_on) {
				double z = mls(&s->lfsr[ch]) * s->ga[ch][G_MLS];
				for (int i = 0; i < p->n_surface; i++)
					z = bq_run(&s->surface[i][ch], ch, z);
				y += z * s->ga[ch][G_SA];
			}
			if (p->cart_on) {
				y *= s->ga[ch][G_CPRE];
				for (int i = 0; i < 10; i++)
					y = bq_run(&s->cart[i][ch], ch, y);
				y *= s->ga[ch][G_CPOST];
			}
			buf[2 * n + ch] = (float)(y * s->ga[ch][G_FINAL]);
		}
		if (s->dlen && ++s->dpos == s->dlen)
			s->dpos = 0;
	}
}

void vinyl_free(vinyl_state *s)
{
	if (!s)
		return;
	free(s->dline);
	free(s->click);
	free(s);
}
