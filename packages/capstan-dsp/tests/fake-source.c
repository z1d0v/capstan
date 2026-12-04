/* SPDX-License-Identifier: MIT
 * A stand-in source-stage plugin for the host tests. On tracks whose suffix is "mp3" it outputs every input
 * frame RATIO times at half level (RATIO from the setting fake_ratio, default 2; the level from
 * $FAKE_SOURCE_GAIN, default 0.5); on anything else it is not
 * busy. It logs every call to $FAKE_SOURCE_LOG, and the host's status file on the first process() after a
 * track() call. FAKE_SOURCE_AVAILABLE=0 makes it unavailable.
 */
#define _GNU_SOURCE
#include "capstan-dsp-plugin.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { unsigned rate, ratio, want_ratio; int active; unsigned long long in; int dump; float gain; } fake;

static void logf_(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void logf_(const char *fmt, ...)
{
	const char *p = getenv("FAKE_SOURCE_LOG");
	FILE *f = p ? fopen(p, "a") : NULL;
	if (!f) return;
	va_list ap;
	va_start(ap, fmt);
	vfprintf(f, fmt, ap);
	va_end(ap);
	fputc('\n', f);
	fclose(f);
}

static int available(void)
{
	const char *a = getenv("FAKE_SOURCE_AVAILABLE");
	return !a || strcmp(a, "0");
}

static void settings(void *h, const char *const *kv)
{
	fake *f = h;
	f->want_ratio = (unsigned)atoi(capstan_dsp_kv(kv, "fake_ratio", "2"));
	if (f->want_ratio < 1 || f->want_ratio > CAPSTAN_DSP_SOURCE_MAX_RATIO) f->want_ratio = 2;
	logf_("settings in=%llu ratio=%u", f->in, f->want_ratio);
}

static void *create(unsigned rate, const char *const *kv)
{
	fake *f = calloc(1, sizeof *f);
	f->rate = rate;
	f->ratio = 1;
	const char *g = getenv("FAKE_SOURCE_GAIN");
	f->gain = g ? (float)atof(g) : 0.5f;
	settings(f, kv);
	logf_("create %u", rate);
	return f;
}

static unsigned track(void *h, const capstan_dsp_track *t)
{
	fake *f = h;
	if (!t) {
		logf_("end in=%llu", f->in);
		return f->rate * f->ratio;
	}
	if (t->new_track) {
		f->active = !strcmp(t->suffix, "mp3");
		f->ratio = f->active ? f->want_ratio : 1;
	}
	logf_("track in=%llu new=%d rate=%u src=%u bits=%d ch=%u dsd=%d suffix=%s br=%d", f->in, t->new_track, t->rate,
	      t->source_rate, t->source_bits, t->source_channels, t->dsd, t->suffix, t->bitrate_kbps);
	f->dump = 1;
	return f->rate * f->ratio;
}

static unsigned drain(void *h, float *out, unsigned max) { (void)h; (void)out; (void)max; return 0; }

static unsigned process(void *h, const float *in, unsigned n, float *out)
{
	fake *f = h;
	if (f->dump) {
		f->dump = 0;
		const char *p = getenv("CAPSTAN_DSP_STATUS");
		char buf[2048] = "";
		FILE *s = p ? fopen(p, "r") : NULL;
		if (s) {
			size_t k = fread(buf, 1, sizeof buf - 1, s);
			buf[k] = 0;
			buf[strcspn(buf, "\n")] = 0;
			fclose(s);
		}
		logf_("status %s", buf);
	}
	f->in += n;
	for (unsigned i = 0; i < n; i++)
		for (unsigned r = 0; r < f->ratio; r++) {
			out[2 * (i * f->ratio + r)] = in[2 * i] * f->gain;
			out[2 * (i * f->ratio + r) + 1] = in[2 * i + 1] * f->gain;
		}
	return n * f->ratio;
}

static int busy(void *h) { return ((fake *)h)->active; }
static void reset(void *h) { logf_("reset in=%llu", ((fake *)h)->in); }
static int status(void *h, char *j, unsigned len) { return snprintf(j, len, "{\"active\": %s}", ((fake *)h)->active ? "true" : "false"); }
static void destroy(void *h) { logf_("destroy"); free(h); }

static const char *const caps[] = {"fake", NULL};
static const capstan_dsp_source P = {
	.abi = CAPSTAN_DSP_ABI_VERSION, .size = sizeof(capstan_dsp_source), .name = "fake-source", .caps = caps,
	.priority = 1, .available = available, .create = create, .settings = settings, .track = track, .drain = drain,
	.process = process, .busy = busy, .reset = reset, .status = status, .destroy = destroy,
};

__attribute__((visibility("default"))) const capstan_dsp_source *capstan_dsp_source_v1(void) { return &P; }
