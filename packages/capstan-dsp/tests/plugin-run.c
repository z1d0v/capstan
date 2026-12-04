/* SPDX-License-Identifier: MIT
 * Test helper: run one capstan-dsp plugin over raw interleaved stereo float32 (stdin -> stdout).
 *   plugin-run PLUGIN.so RATE BLOCK [key=value ...]
 * Exit 3 if the plugin declines the rate/settings. */
#include "capstan-dsp-plugin.h"
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
	if (argc < 4) {
		fputs("usage: plugin-run PLUGIN.so RATE BLOCK [key=value ...]\n", stderr);
		return 2;
	}
	void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
	capstan_dsp_entry_fn fn = h ? (capstan_dsp_entry_fn)dlsym(h, CAPSTAN_DSP_ENTRY) : NULL;
	const capstan_dsp_plugin *p = fn ? fn() : NULL;
	if (!p || p->abi != CAPSTAN_DSP_ABI_VERSION) {
		fprintf(stderr, "plugin-run: %s: not an ABI %u plugin (%s)\n", argv[1], CAPSTAN_DSP_ABI_VERSION,
			h ? "no entry" : dlerror());
		return 2;
	}
	unsigned rate = (unsigned)atoi(argv[2]), block = (unsigned)atoi(argv[3]);
	if (!block || block > CAPSTAN_DSP_MAX_FRAMES)
		return 2;
	const char *kv[130];
	int k = 0;
	for (int i = 4; i < argc && k < 128; i++) {
		char *eq = strchr(argv[i], '=');
		if (!eq)
			return 2;
		*eq = 0;
		kv[k++] = argv[i];
		kv[k++] = eq + 1;
	}
	kv[k] = NULL;
	void *st = p->create(rate, kv);
	if (!st)
		return 3;
	float *buf = malloc((size_t)block * 8);
	size_t n;
	while ((n = fread(buf, 8, block, stdin)) > 0) {
		p->process(st, buf, (unsigned)n);
		fwrite(buf, 8, n, stdout);
	}
	p->destroy(st);
	free(buf);
	return 0;
}
