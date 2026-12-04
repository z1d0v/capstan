/* SPDX-License-Identifier: MIT
 * Test stand-in for the vendor DSEE library, built as an ordinary aarch64 shared object, so the loader and the
 * plugin can be tested without the real files. Same C interface; it "processes" by holding each input sample
 * for the output period and scaling it by 0.5, after a latency of 32 * ratio frames (64 * ratio for lossy),
 * and bypasses (returns no output) for lossless at 1x, like the real one. */
#include <stdint.h>
#include <string.h>

typedef struct {
	uint64_t reserved0;
	float *in[24];
	float *out[24];
	int32_t in_channels, in_frames, reserved1[3], in_flags[2], in_rate, reserved2[24];
	int32_t out_channels, out_frames, reserved3[5], out_rate;
	uint8_t reserved4[216];
} io_t;

typedef struct {
	int32_t ratio, delay, bypass, out_rate, pos;
	float line[2][4096];
} state_t;

int EffectInitDPFDSX(void **h, void *mem, size_t memsz, void *aux, size_t auxsz)
{
	(void)aux;
	(void)auxsz;
	if (memsz < sizeof(state_t))
		return 1;
	memset(mem, 0, sizeof(state_t));
	h[0] = mem;
	return 0;
}

int EffectSetParamDPFDSX(void **h, const int32_t *p, size_t sz, int apply)
{
	state_t *s = h[0];
	if (sz < 72 || !apply || p[1] != 2 || p[2] <= 0 || p[3] % p[2])
		return 30;
	s->ratio = p[3] / p[2];
	s->out_rate = p[3];
	s->bypass = p[4] == 16 && s->ratio == 1;
	s->delay = s->bypass ? 0 : (p[4] == 16 ? 32 : 64) * s->ratio;
	memset(s->line, 0, sizeof s->line);
	s->pos = 0;
	return 0;
}

int EffectGetDelaySizeDPFDSX(void **h)
{
	return ((state_t *)h[0])->delay;
}

int EffectExecuteDPFDSX(void **h, io_t *io)
{
	state_t *s = h[0];
	if (io->in_channels != 2 || io->in_frames % 64)
		return 5;
	if (s->bypass) {
		io->out_frames = 0;
		return 0;
	}
	for (int c = 0; c < 2; c++) {
		int pos = s->pos;
		for (int i = 0; i < io->in_frames; i++)
			for (int k = 0; k < s->ratio; k++) {
				float y = s->line[c][pos];
				s->line[c][pos] = 0.5f * io->in[c][i];
				io->out[c][i * s->ratio + k] = y;
				pos = (pos + 1) % s->delay;
			}
		if (c == 1)
			s->pos = pos;
	}
	io->out_channels = 2;
	io->out_frames = io->in_frames * s->ratio;
	io->out_rate = s->out_rate;
	return 0;
}
