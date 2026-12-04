/* SPDX-License-Identifier: MIT
 * Test helper: run one capstan-dsp source plugin over raw interleaved stereo float32 (stdin -> stdout), the
 * way capstan-dsp does, with a script of events.
 *   source-run PLUGIN.so RATE BLOCK SCRIPT [key=value ...]
 * SCRIPT lines (sorted by frame; FRAME counts input frames):
 *   FRAME track new=0|1 sr=N bits=N ch=N dsd=0|1 suffix=S br=N
 *   FRAME reset
 *   FRAME settings key=value ...        (replaces the settings)
 * Rate changes are reported on stderr as "rate OUT_FRAME RATE" (OUT_FRAME counts output frames written).
 * Exit 3 if create() declines, 4 if the plugin is not available(). */
#include "capstan-dsp-plugin.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAXF CAPSTAN_DSP_MAX_FRAMES

static char kvbuf[4096];
static const char *kv[130];

static void parse_kv(char *const *a, int n)
{
	size_t off = 0;
	int k = 0;
	for (int i = 0; i < n && k < 128; i++) {
		char *eq = strchr(a[i], '=');
		if (!eq)
			continue;
		size_t ln = (size_t)(eq - a[i]), lv = strlen(eq + 1);
		if (off + ln + lv + 2 > sizeof kvbuf)
			break;
		memcpy(kvbuf + off, a[i], ln); kvbuf[off + ln] = 0; kv[k++] = kvbuf + off; off += ln + 1;
		memcpy(kvbuf + off, eq + 1, lv + 1); kv[k++] = kvbuf + off; off += lv + 1;
	}
	kv[k] = NULL;
}

static const capstan_dsp_source *P;
static void *H;
static unsigned out_rate;
static unsigned long long written;
static float obuf[2 * (MAXF + 64) * CAPSTAN_DSP_SOURCE_MAX_RATIO];

static void emit(const float *b, unsigned n)
{
	fwrite(b, 8, n, stdout);
	written += n;
}

static void settle(unsigned new_rate)
{
	unsigned n;
	while ((n = P->drain(H, obuf, MAXF)) > 0)
		emit(obuf, n);
	if (new_rate != out_rate) {
		fprintf(stderr, "rate %llu %u\n", written, new_rate);
		out_rate = new_rate;
	}
}

int main(int argc, char **argv)
{
	if (argc < 5)
		return 2;
	void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
	capstan_dsp_source_entry_fn fn = h ? (capstan_dsp_source_entry_fn)dlsym(h, CAPSTAN_DSP_SOURCE_ENTRY) : NULL;
	P = fn ? fn() : NULL;
	if (!P || P->abi != CAPSTAN_DSP_ABI_VERSION || P->size < sizeof(capstan_dsp_source)) {
		fprintf(stderr, "source-run: %s: no source plugin (%s)\n", argv[1], h ? "no entry" : dlerror());
		return 2;
	}
	if (!P->available())
		return 4;
	unsigned rate = (unsigned)atoi(argv[2]), block = (unsigned)atoi(argv[3]);
	if (!block || block > MAXF)
		return 2;
	parse_kv(argv + 5, argc - 5);
	H = P->create(rate, kv);
	if (!H)
		return 3;
	out_rate = rate;
	FILE *sc = fopen(argv[4], "r");
	if (!sc)
		return 2;
	char line[1024];
	long long next = -1;
	char ev[1024] = "";
	if (fgets(line, sizeof line, sc) && sscanf(line, "%lld %1023[^\n]", &next, ev) != 2)
		next = -1;
	float *in = malloc((size_t)block * 8);
	unsigned long long pos = 0;
	for (;;) {
		while (next >= 0 && (unsigned long long)next <= pos) {
			char *w[64];
			int nw = 0;
			for (char *t = strtok(ev, " "); t && nw < 64; t = strtok(NULL, " "))
				w[nw++] = t;
			if (nw && !strcmp(w[0], "track")) {
				capstan_dsp_track t = {sizeof t, 1, rate, 0, 0, 0, 0, "", 0};
				for (int i = 1; i < nw; i++) {
					char *v = strchr(w[i], '=');
					if (!v) continue;
					*v++ = 0;
					if (!strcmp(w[i], "new")) t.new_track = atoi(v);
					else if (!strcmp(w[i], "sr")) t.source_rate = (unsigned)atoi(v);
					else if (!strcmp(w[i], "bits")) t.source_bits = atoi(v);
					else if (!strcmp(w[i], "ch")) t.source_channels = (unsigned)atoi(v);
					else if (!strcmp(w[i], "dsd")) t.dsd = atoi(v);
					else if (!strcmp(w[i], "suffix")) t.suffix = v;
					else if (!strcmp(w[i], "br")) t.bitrate_kbps = atoi(v);
				}
				settle(P->track(H, &t));
			} else if (nw && !strcmp(w[0], "reset")) {
				P->reset(H);
			} else if (nw && !strcmp(w[0], "settings")) {
				parse_kv(w + 1, nw - 1);
				P->settings(H, kv);
				settle(out_rate);
			}
			next = -1;
			if (fgets(line, sizeof line, sc) && sscanf(line, "%lld %1023[^\n]", &next, ev) != 2)
				next = -1;
		}
		unsigned want = block;
		if (next >= 0 && (unsigned long long)next - pos < want)
			want = (unsigned)((unsigned long long)next - pos);
		size_t n = fread(in, 8, want, stdin);
		if (!n)
			break;
		if (P->busy(H))
			emit(obuf, P->process(H, in, (unsigned)n, obuf));
		else
			emit(in, (unsigned)n);
		pos += n;
	}
	char st[512];
	P->status(H, st, sizeof st);
	fprintf(stderr, "status %s\n", st);
	settle(P->track(H, NULL));
	P->destroy(H);
	return 0;
}
