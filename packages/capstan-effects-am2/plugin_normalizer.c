/* SPDX-License-Identifier: MIT
 * capstan-dsp plugin "normalizer": the player's Dynamic Normalizer (src/dynnorm.c).
 * Settings: normalizer = on (mode 0: -22/-23 dBFS, +12 dB) | gentle (mode 1: -25/-26 dBFS, +10 dB),
 *           normalizer_soft = 0 (default, like the player: hard saturation) | 1 (tanh soft knee above -3 dBFS). */
#include "capstan-dsp-plugin.h"
#include "dynnorm.h"
#include <stdlib.h>
#include <string.h>

static void *create(unsigned rate, const char *const *kv)
{
	const char *m = capstan_dsp_kv(kv, "normalizer", "off");
	int mode = !strcmp(m, "on") ? 0 : !strcmp(m, "gentle") ? 1 : -1;
	if (mode < 0)
		return NULL;
	dynnorm *d = malloc(sizeof *d);
	if (!d || dynnorm_init(d, rate, mode)) {
		free(d);
		return NULL;
	}
	d->soft_limit = !strcmp(capstan_dsp_kv(kv, "normalizer_soft", "0"), "1");
	return d;
}

static void process(void *h, float *buf, unsigned frames) { dynnorm_process_f32(h, buf, (int)frames); }
static void destroy(void *h) { free(h); }

static const char *const caps[] = {"normalizer", "normalizer.gentle", NULL};
static const capstan_dsp_plugin plugin = {
	CAPSTAN_DSP_ABI_VERSION, sizeof(capstan_dsp_plugin), "normalizer-am2", "normalizer", caps, 20,
	create, process, destroy,
};
const capstan_dsp_plugin *capstan_dsp_plugin_v1(void) { return &plugin; }
