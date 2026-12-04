/* SPDX-License-Identifier: MIT
 * capstan-dsp source plugin "dsee-am2": DSEE Ultimate, using the player's own DSEE library from the user's
 * firmware (see dsee/dsee.h; nothing of it is shipped). Capability "dsee", listed only when the three files in
 * /var/lib/capstan/vendor/dsee match the supported firmware's sha256.
 *
 * Settings (chain.conf):
 *   dsee      on | off (default off)
 *   dsee_out  4 | 2 | 1: output rate multiple (default 4, as on the player). Lossless tracks need 2 or 4.
 *
 * Which tracks are processed: dsee/dsee_gate.h. When a track is processed at 2x or 4x the output rate is that
 * multiple of the input and the library does the upsampling; every other track passes through untouched
 * (bit-perfect, no delay).
 *
 * Timing: the output is delayed by a constant L frames, the longest latency of the library at this rate, so
 * that changes of model between tracks (a different codec or bitrate) are seamless: the previous instance
 * keeps running until the new one has filled its latency, then a 20 ms equal-gain crossfade. On a seek
 * everything is reset. Turning DSEE on or off takes effect at the next track; at a 1x output, where the rate
 * does not change, turning it off (and back on) crossfades at once.
 */
#define _GNU_SOURCE
#include "capstan-dsp-plugin.h"
#include "dsee/dsee.h"
#include "dsee/dsee_gate.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define EXPORT __attribute__((visibility("default")))
#define QCAP 32768u        /* frames per channel in a path's output queue */
#define XFADE_MS 20u
#define TAIL_CAP 32768u

static dsee_lib *g_lib;
static int g_lib_failed;

static const char *vendor_dir(void)
{
	const char *d = getenv("CAPSTAN_DSEE_DIR");
	return d && *d ? d : DSEE_DEFAULT_DIR;
}

static dsee_lib *lib_get(void)
{
	char err[512];
	if (!g_lib && !g_lib_failed) {
		g_lib = dsee_lib_open(vendor_dir(), err, sizeof err);
		if (!g_lib) {
			g_lib_failed = 1;
			fprintf(stderr, "dsee-am2: %s\n", err);
		}
	}
	return g_lib;
}

/* One way of producing output: a DSEE instance (wet) or the input itself (dry), each with its own queue of
 * output frames, already delayed so that every path lines up at the plugin's constant latency. */
typedef struct {
	int used;
	dsee_inst *inst;      /* NULL: dry */
	dsee_params p;
	int produced;         /* the library has returned output since the start or the last reset */
	float *q[2];
	unsigned qr, qn;      /* read position, frames queued */
} path;

typedef struct {
	unsigned rate, ratio, out_rate, L;
	int enabled, want_enabled;
	unsigned mult, want_mult;
	int have_track, gate_ok, error;
	dsee_track_info info;
	char suffix[16];
	dsee_gate_result reason;
	path cur, old;
	unsigned hold, xlen;
	uint64_t xpos;
	float *fin[2];        /* pending input, fewer than DSEE_BLOCK frames between calls */
	unsigned fin_n;
	uint64_t in_total, out_total;  /* since the output rate last changed or the last reset */
	float *tail;          /* interleaved, owed at the previous output rate */
	unsigned tail_n, tail_r;
	float *wl, *wr, *zero;
	unsigned latency_cache[3][2];  /* [ratio index][44.1/48] */
} st;

static unsigned rate_index(unsigned rate) { return rate == 48000; }
static unsigned ratio_index(unsigned r) { return r == 4 ? 2 : r == 2 ? 1 : 0; }

static void path_free(path *p)
{
	dsee_inst_free(p->inst);
	free(p->q[0]);
	free(p->q[1]);
	memset(p, 0, sizeof *p);
}

static int path_push_zeros(path *p, unsigned n)
{
	if (p->qn + n > QCAP)
		return -1;
	for (unsigned i = 0; i < n; i++) {
		unsigned w = (p->qr + p->qn + i) % QCAP;
		p->q[0][w] = p->q[1][w] = 0.0f;
	}
	p->qn += n;
	return 0;
}

static int path_push(path *p, const float *l, const float *r, unsigned n)
{
	if (p->qn + n > QCAP)
		return -1;
	for (unsigned i = 0; i < n; i++) {
		unsigned w = (p->qr + p->qn + i) % QCAP;
		p->q[0][w] = l[i];
		p->q[1][w] = r[i];
	}
	p->qn += n;
	return 0;
}

static void path_pop(path *p, unsigned i, float *l, float *r)
{
	unsigned k = (p->qr + i) % QCAP;
	*l = p->q[0][k];
	*r = p->q[1][k];
}

static void path_consume(path *p, unsigned n)
{
	p->qr = (p->qr + n) % QCAP;
	p->qn -= n;
}

/* The constant latency for this rate and multiple: the larger of the lossy and lossless latencies. */
static unsigned latency_for(st *s, unsigned ratio)
{
	unsigned *c = &s->latency_cache[ratio_index(ratio)][rate_index(s->rate)];
	if (*c)
		return *c;
	dsee_lib *lib = lib_get();
	unsigned L = 0;
	const int codecs[2] = {DSEE_CODEC_MP3, DSEE_CODEC_LOSSLESS};
	for (int i = 0; lib && i < 2; i++) {
		if (codecs[i] == DSEE_CODEC_LOSSLESS && ratio == 1)
			continue;
		dsee_params p = {(int)s->rate, (int)(s->rate * ratio), codecs[i], codecs[i] == DSEE_CODEC_LOSSLESS ? -1 : 128};
		dsee_inst *d = dsee_inst_new(lib, &p);
		if (d) {
			if (dsee_inst_delay(d) > L)
				L = dsee_inst_delay(d);
			dsee_inst_free(d);
		}
	}
	return *c = L;
}

static int path_init(st *s, path *p, const dsee_params *prm)
{
	memset(p, 0, sizeof *p);
	p->q[0] = malloc(QCAP * sizeof(float));
	p->q[1] = malloc(QCAP * sizeof(float));
	if (!p->q[0] || !p->q[1])
		goto fail;
	unsigned d = 0;
	if (prm) {
		dsee_lib *lib = lib_get();
		if (!lib || !(p->inst = dsee_inst_new(lib, prm)))
			goto fail;
		p->p = *prm;
		d = dsee_inst_delay(p->inst);
	}
	if (d > s->L || path_push_zeros(p, s->L - d))
		goto fail;
	p->used = 1;
	return 0;
fail:
	path_free(p);
	return -1;
}

static void path_restart(st *s, path *p)
{
	unsigned d = 0;
	p->qr = p->qn = 0;
	p->produced = 0;
	if (p->inst) {
		if (dsee_inst_reset(p->inst))
			s->error = 1;
		d = dsee_inst_delay(p->inst);
	}
	path_push_zeros(p, s->L > d ? s->L - d : 0);
}

/* Run n input frames (a multiple of DSEE_BLOCK, at most DSEE_MAX_CHUNK) through one path. */
static void path_run(st *s, path *p, const float *l, const float *r, unsigned n)
{
	if (!p->inst) {
		path_push(p, l, r, n);
		return;
	}
	int got = s->error ? -1 : dsee_inst_run(p->inst, l, r, n, s->wl, s->wr);
	if (got > 0) {
		p->produced = 1;
		path_push(p, s->wl, s->wr, (unsigned)got);
		return;
	}
	if (got < 0 && !s->error) {
		s->error = 1;
		fputs("dsee-am2: the library failed; output muted until the next track\n", stderr);
	}
	/* bypass (0) or error: hold each input sample for the whole output period */
	for (unsigned i = 0; i < n; i++)
		for (unsigned k = 0; k < s->ratio; k++) {
			float a = got == 0 ? l[i] : 0.0f, b = got == 0 ? r[i] : 0.0f;
			path_push(p, &a, &b, 1);
		}
}

/* Mix m output frames from the queues into out (interleaved). */
static void mix(st *s, float *out, unsigned m)
{
	for (unsigned i = 0; i < m; i++) {
		float l, r;
		path_pop(&s->cur, i, &l, &r);
		if (s->old.used) {
			uint64_t t = s->xpos + i;
			float ol, or_;
			path_pop(&s->old, i, &ol, &or_);
			if (t < s->hold) {
				l = ol;
				r = or_;
			} else if (t < (uint64_t)s->hold + s->xlen) {
				double g = 0.5 - 0.5 * cos(M_PI * ((double)(t - s->hold) + 0.5) / s->xlen);
				l = (float)(ol * (1.0 - g) + l * g);
				r = (float)(or_ * (1.0 - g) + r * g);
			}
		}
		out[2 * i] = l;
		out[2 * i + 1] = r;
	}
	path_consume(&s->cur, m);
	if (s->old.used) {
		path_consume(&s->old, m);
		s->xpos += m;
		if (s->xpos >= (uint64_t)s->hold + s->xlen)
			path_free(&s->old);
	}
}

/* Run the pending input in blocks; returns output frames written to out. With flush, pads with silence. */
static unsigned run_pending(st *s, float *out, int flush)
{
	unsigned done = 0, o = 0;
	while (s->fin_n - done >= DSEE_BLOCK || (flush && s->fin_n > done)) {
		unsigned n = (s->fin_n - done) / DSEE_BLOCK * DSEE_BLOCK;
		if (n > DSEE_MAX_CHUNK)
			n = DSEE_MAX_CHUNK;
		if (!n) {  /* flush: pad the last partial block */
			n = DSEE_BLOCK;
			for (unsigned i = s->fin_n; i < done + n; i++)
				s->fin[0][i] = s->fin[1][i] = 0.0f;
			s->fin_n = done + n;
		}
		path_run(s, &s->cur, s->fin[0] + done, s->fin[1] + done, n);
		if (s->old.used)
			path_run(s, &s->old, s->fin[0] + done, s->fin[1] + done, n);
		mix(s, out + 2 * o, n * s->ratio);
		o += n * s->ratio;
		done += n;
	}
	memmove(s->fin[0], s->fin[0] + done, (s->fin_n - done) * sizeof(float));
	memmove(s->fin[1], s->fin[1] + done, (s->fin_n - done) * sizeof(float));
	s->fin_n -= done;
	return o;
}

/* Everything still owed at the current output rate goes to the tail buffer (the latency the path added at its
 * start is played out, so nothing is lost), then the paths are dropped. */
static void flush_to_tail(st *s)
{
	if (!s->cur.used)
		return;
	uint64_t owe = s->in_total * s->ratio + s->L - s->out_total;
	float buf[2 * DSEE_BLOCK * CAPSTAN_DSP_SOURCE_MAX_RATIO];
	s->tail_n = s->tail_r = 0;
	while (s->tail_n < owe && s->tail_n < TAIL_CAP) {
		if (!s->fin_n) {
			memset(s->fin[0], 0, DSEE_BLOCK * sizeof(float));
			memset(s->fin[1], 0, DSEE_BLOCK * sizeof(float));
			s->fin_n = DSEE_BLOCK;
		}
		unsigned m = run_pending(s, buf, 1);
		if (m > owe - s->tail_n)
			m = (unsigned)(owe - s->tail_n);
		if (m > TAIL_CAP - s->tail_n)
			m = TAIL_CAP - s->tail_n;
		memcpy(s->tail + 2 * s->tail_n, buf, 2 * m * sizeof(float));
		s->tail_n += m;
	}
	s->fin_n = 0;
	path_free(&s->cur);
	path_free(&s->old);
	s->in_total = s->out_total = 0;
}

static void xfade_to(st *s, path *next, unsigned hold)
{
	if (s->old.used)
		path_free(&s->old);
	s->old = s->cur;
	s->cur = *next;
	s->hold = hold;
	s->xpos = 0;
}

static int same_params(const dsee_params *a, const dsee_params *b)
{
	return a->in_rate == b->in_rate && a->out_rate == b->out_rate && a->codec == b->codec
	       && a->bitrate_kbps == b->bitrate_kbps;
}

static void apply_settings(st *s, const char *const *kv)
{
	const char *m = capstan_dsp_kv(kv, "dsee_out", "4");
	s->want_mult = !strcmp(m, "1") ? 1 : !strcmp(m, "2") ? 2 : 4;
	s->want_enabled = !strcmp(capstan_dsp_kv(kv, "dsee", "off"), "on");
}

static void *create(unsigned rate, const char *const *kv)
{
	st *s = calloc(1, sizeof *s);
	if (!s)
		return NULL;
	s->rate = s->out_rate = rate;
	s->ratio = 1;
	s->fin[0] = malloc(DSEE_MAX_CHUNK * 8 * sizeof(float));
	s->fin[1] = malloc(DSEE_MAX_CHUNK * 8 * sizeof(float));
	s->tail = malloc(2 * TAIL_CAP * sizeof(float));
	s->wl = malloc(DSEE_MAX_CHUNK * CAPSTAN_DSP_SOURCE_MAX_RATIO * sizeof(float));
	s->wr = malloc(DSEE_MAX_CHUNK * CAPSTAN_DSP_SOURCE_MAX_RATIO * sizeof(float));
	if (!s->fin[0] || !s->fin[1] || !s->tail || !s->wl || !s->wr) {
		free(s->fin[0]); free(s->fin[1]); free(s->tail); free(s->wl); free(s->wr); free(s);
		return NULL;
	}
	s->xlen = (rate * XFADE_MS) / 1000u;
	apply_settings(s, kv);
	s->enabled = s->want_enabled;
	s->mult = s->want_mult;
	return s;
}

static void destroy(void *h)
{
	st *s = h;
	path_free(&s->cur);
	path_free(&s->old);
	free(s->fin[0]); free(s->fin[1]); free(s->tail); free(s->wl); free(s->wr);
	free(s);
}

/* Decide for the current track and switch paths; returns the output rate. */
static unsigned decide(st *s, int boundary)
{
	if (boundary) {
		s->enabled = s->want_enabled;
		s->mult = s->want_mult;
		s->error = 0;
	}
	dsee_params p;
	s->reason = s->have_track ? dsee_gate(&s->info, s->mult, &p) : DSEE_SKIP_NO_INFO;
	s->gate_ok = s->reason == DSEE_OK;
	int want_wet = s->enabled && s->gate_ok && lib_get();
	unsigned ratio = want_wet ? s->mult : 1;
	if (!want_wet && s->enabled && s->gate_ok)
		s->reason = DSEE_SKIP_NO_INFO;
	if (!s->cur.used && !want_wet)
		return s->out_rate;  /* idle, stays idle */
	if (s->cur.used && ratio == s->ratio) {
		if (!want_wet) {
			if (s->cur.inst && boundary) {
				flush_to_tail(s);  /* back to idle, no delay, at a track boundary */
			} else if (s->cur.inst) {
				path dry;
				if (!path_init(s, &dry, NULL))
					xfade_to(s, &dry, s->L);
			} else if (boundary) {
				flush_to_tail(s);
			}
			return s->out_rate;
		}
		if (s->cur.inst && same_params(&s->cur.p, &p))
			return s->out_rate;
		path next;
		if (path_init(s, &next, &p))
			return s->out_rate;
		xfade_to(s, &next, s->L);
		return s->out_rate;
	}
	/* the output rate changes (or idle -> on at 1x): settle what is owed at the old rate first */
	flush_to_tail(s);
	s->ratio = ratio;
	s->out_rate = s->rate * ratio;
	s->xlen = (s->out_rate * XFADE_MS) / 1000u;
	if (want_wet) {
		s->L = latency_for(s, ratio);
		if (path_init(s, &s->cur, &p)) {
			s->ratio = 1;
			s->out_rate = s->rate;
		}
	}
	return s->out_rate;
}

static unsigned track(void *h, const capstan_dsp_track *t)
{
	st *s = h;
	if (!t) {  /* the stream ends: everything owed goes to drain() */
		flush_to_tail(s);
		s->ratio = 1;
		return s->out_rate;
	}
	if (t->size < sizeof(capstan_dsp_track))
		return s->out_rate;
	snprintf(s->suffix, sizeof s->suffix, "%s", t->suffix ? t->suffix : "");
	s->info = (dsee_track_info){t->rate, t->source_rate, t->source_bits, t->source_channels, t->dsd, s->suffix,
				    t->bitrate_kbps};
	s->have_track = 1;
	return decide(s, t->new_track);
}

static void settings(void *h, const char *const *kv)
{
	st *s = h;
	apply_settings(s, kv);
	/* at a 1x output the rate does not change: off (and on again, from the dry path) crossfade at once */
	if (s->mult == 1 && s->want_mult == 1 && s->cur.used && s->want_enabled != s->enabled) {
		s->enabled = s->want_enabled;
		decide(s, 0);
	}
}

static unsigned drain(void *h, float *out, unsigned max)
{
	st *s = h;
	if (!s->tail_n)
		return 0;
	unsigned n = s->tail_n - s->tail_r;
	if (n > max)
		n = max;
	memcpy(out, s->tail + 2 * s->tail_r, 2 * n * sizeof(float));
	s->tail_r += n;
	if (s->tail_r >= s->tail_n)
		s->tail_n = s->tail_r = 0;
	return n;
}

static unsigned process(void *h, const float *in, unsigned frames, float *out)
{
	st *s = h;
	if (!s->cur.used) {
		memcpy(out, in, (size_t)frames * 8);
		return frames;
	}
	unsigned o = 0;
	while (frames) {
		unsigned n = frames;
		if (n > DSEE_MAX_CHUNK * 4 - s->fin_n)
			n = DSEE_MAX_CHUNK * 4 - s->fin_n;
		for (unsigned i = 0; i < n; i++) {
			s->fin[0][s->fin_n + i] = in[2 * i];
			s->fin[1][s->fin_n + i] = in[2 * i + 1];
		}
		s->fin_n += n;
		s->in_total += n;
		in += 2 * n;
		frames -= n;
		o += run_pending(s, out + 2 * o, 0);
	}
	s->out_total += o;
	return o;
}

static int busy(void *h)
{
	return ((st *)h)->cur.used;
}

static void reset(void *h)
{
	st *s = h;
	if (!s->cur.used)
		return;
	path_free(&s->old);
	s->fin_n = 0;
	s->in_total = s->out_total = 0;
	path_restart(s, &s->cur);
}

static int status(void *h, char *json, unsigned len)
{
	st *s = h;
	int active = s->cur.used && s->cur.inst && s->cur.produced && !s->error;
	return snprintf(json, len,
			"{\"enabled\": %s, \"active\": %s, \"pending\": %s, \"reason\": \"%s\", \"out_rate\": %u, "
			"\"latency_frames\": %u}",
			s->enabled ? "true" : "false", active ? "true" : "false",
			(s->want_enabled != s->enabled || s->want_mult != s->mult) ? "true" : "false",
			s->error ? "error" : dsee_gate_reason(s->reason), s->out_rate, s->cur.used ? s->L : 0);
}

static int available(void)
{
#if defined(__aarch64__)
	char err[512];
	return dsee_check_files(vendor_dir(), err, sizeof err) == 0;
#else
	return 0;
#endif
}

static const char *const caps[] = {"dsee", NULL};
static const capstan_dsp_source source = {
	.abi = CAPSTAN_DSP_ABI_VERSION,
	.size = sizeof(capstan_dsp_source),
	.name = "dsee-am2",
	.caps = caps,
	.priority = 0,
	.available = available,
	.create = create,
	.settings = settings,
	.track = track,
	.drain = drain,
	.process = process,
	.busy = busy,
	.reset = reset,
	.status = status,
	.destroy = destroy,
};

EXPORT const capstan_dsp_source *capstan_dsp_source_v1(void)
{
	return &source;
}
