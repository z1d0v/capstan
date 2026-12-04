/* SPDX-License-Identifier: MIT
 * Test helper: run one DSEE instance (dsee.c) over planar float32 (all left samples, then all right).
 *   dsee-run DIR IN_RATE OUT_RATE CODEC BITRATE IN.f32 OUT.f32 [CHUNK] [RESET_AT]
 * CHUNK: input frames per call (a multiple of 64, default 1024). RESET_AT: reset the instance before the
 * block that starts at this input frame (a multiple of CHUNK). Prints "delay=N ratio=N out_frames=N". */
#include "dsee.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
	if (argc < 8) {
		fputs("usage: dsee-run DIR IN_RATE OUT_RATE CODEC BITRATE IN.f32 OUT.f32 [CHUNK] [RESET_AT]\n", stderr);
		return 2;
	}
	char err[512];
	dsee_lib *lib = dsee_lib_open(argv[1], err, sizeof err);
	if (!lib) {
		fprintf(stderr, "dsee-run: %s\n", err);
		return 1;
	}
	dsee_params p = {atoi(argv[2]), atoi(argv[3]), atoi(argv[4]), atoi(argv[5])};
	unsigned chunk = argc > 8 ? (unsigned)atoi(argv[8]) : 1024;
	long reset_at = argc > 9 ? atol(argv[9]) : -1;
	dsee_inst *d = dsee_inst_new(lib, &p);
	if (!d) {
		fputs("dsee-run: the library refused the parameters\n", stderr);
		return 3;
	}
	FILE *f = fopen(argv[6], "rb");
	if (!f)
		return 1;
	fseek(f, 0, SEEK_END);
	long bytes = ftell(f);
	rewind(f);
	size_t frames = (size_t)bytes / 8;
	float *in = malloc((size_t)bytes);
	if (fread(in, 1, (size_t)bytes, f) != (size_t)bytes)
		return 1;
	fclose(f);
	unsigned N = dsee_inst_ratio(d);
	size_t nblk = frames / chunk, on = 0;
	float *out = calloc(2 * nblk * chunk * N, sizeof(float));
	float *ol = malloc(4 * chunk * N), *or_ = malloc(4 * chunk * N);
	for (size_t b = 0; b < nblk; b++) {
		if (reset_at >= 0 && (long)(b * chunk) == reset_at && dsee_inst_reset(d))
			return 1;
		int n = dsee_inst_run(d, in + b * chunk, in + frames + b * chunk, chunk, ol, or_);
		if (n < 0) {
			fprintf(stderr, "dsee-run: execute failed at block %zu\n", b);
			return 1;
		}
		if (n == 0) {  /* bypass: the input passes through */
			memcpy(ol, in + b * chunk, 4 * chunk);
			memcpy(or_, in + frames + b * chunk, 4 * chunk);
			n = (int)chunk;
		}
		memcpy(out + on, ol, 4 * (size_t)n);
		memcpy(out + nblk * chunk * N + on, or_, 4 * (size_t)n);
		on += (size_t)n;
	}
	f = fopen(argv[7], "wb");
	fwrite(out, 4, on, f);
	fwrite(out + nblk * chunk * N, 4, on, f);
	fclose(f);
	printf("delay=%u ratio=%u out_frames=%zu\n", dsee_inst_delay(d), N, on);
	dsee_inst_free(d);
	dsee_lib_close(lib);
	return 0;
}
