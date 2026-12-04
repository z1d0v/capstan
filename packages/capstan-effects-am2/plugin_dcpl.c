/* SPDX-License-Identifier: MIT
 * capstan-dsp plugin "phase": the DC Phase Linearizer (src/dcpl.c), sample-exact with the player.
 * Settings: phase = a-low|a-normal|a-high|b-low|b-normal|b-high|c-low|c-normal|c-high,
 *           phase_mode = am2 (default, exact) | midside | independent. */
#include "capstan-dsp-plugin.h"
#include "dcpl.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void *create(unsigned rate, const char *const *kv)
{
	const char *p = capstan_dsp_kv(kv, "phase", "off"), *m = capstan_dsp_kv(kv, "phase_mode", "am2");
	char name[32];
	if (strlen(p) < 5 || strlen(p) > 10 || p[1] != '-')
		return NULL;
	snprintf(name, sizeof name, "type_%c_%s", p[0], p + 2);
	int type = dcpl_type_from_string(name);
	int mode = (!strcmp(m, "am2") || !strcmp(m, "sony")) ? DCPL_MODE_SONY
		 : !strcmp(m, "midside") ? DCPL_MODE_MIDSIDE
		 : !strcmp(m, "independent") ? DCPL_MODE_INDEPENDENT : -1;
	if (type <= 0 || mode < 0)
		return NULL;
	dcpl_t *st = malloc(sizeof *st);
	if (!st || dcpl_init(st, (int)rate, (dcpl_type)type, (dcpl_mode)mode)) {
		free(st);
		return NULL;
	}
	return st;
}

static void process(void *h, float *buf, unsigned frames) { dcpl_process_interleaved(h, buf, buf, frames); }
static void destroy(void *h) { free(h); }

static const char *const caps[] = {"phase", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "dcpl-am2", "phase", caps, 20, create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
