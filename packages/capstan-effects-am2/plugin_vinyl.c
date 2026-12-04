/* SPDX-License-Identifier: MIT
 * capstan-dsp plugin "color": the Vinyl colour stage (vinyl.c), driven by the player's own Vinyl Processor
 * settings file from the user's firmware (/var/lib/capstan/vendor/vinyl/vinylcoeff.csv, sha256-checked).
 * Settings: vinyl = off | 1..19 (the file's type number). */
#include "capstan-dsp-plugin.h"
#include "vinyl.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void *create(unsigned rate, const char *const *kv)
{
	const char *v = capstan_dsp_kv(kv, "vinyl", "off");
	char *end;
	long t = strtol(v, &end, 10);
	if (end == v || *end || t < 1 || t >= VINYL_TYPES)
		return NULL;
	vinyl_params p;
	char err[256];
	if (vinyl_load(NULL, (int)t, &p, err, sizeof err)) {
		fprintf(stderr, "vinyl-am2: %s\n", err);
		return NULL;
	}
	return vinyl_new(&p, rate);
}

static void process(void *h, float *buf, unsigned frames) { vinyl_process(h, buf, frames); }
static void destroy(void *h) { vinyl_free(h); }

static const char *const caps[] = {"vinyl", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "vinyl-am2", "color", caps, 20, create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
