/* SPDX-License-Identifier: MIT
 * capstan-rg-measure - ITU-R BS.1770-4 / EBU R128 loudness & peak meter for Capstan.
 *
 * Reads a WAV stream (8/16/24/32-bit PCM or 32-bit IEEE float, mono or stereo) or raw interleaved
 * PCM (--rate R --channels C --format s16|s24|s32|f32) from stdin or a file, applies exact
 * sample-rate-adapted BS.1770-4 K-weighting (high-shelf pre-filter + RLB high-pass), computes
 * 400 ms / 100 ms overlapping block energies, applies -70 LUFS / -10 LU double gating, and prints
 * JSON: {"lufs", "gain_db", "peak", "rate", "channels", "frames", "duration_s", ...}.
 *
 * Pass --blocks to include the array of 400 ms block mean-square energies (for exact BS.1770-4
 * album-level gating across multiple tracks).
 */
#define _GNU_SOURCE
#include <errno.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define RG2_REF_LUFS (-18.0)
#define ABS_GATE_LUFS (-70.0)
#define REL_GATE_OFFSET (-10.0)
#define MAX_CH 2

typedef enum {
	FMT_AUTO = 0,
	FMT_U8,
	FMT_S16,
	FMT_S24,
	FMT_S32,
	FMT_F32,
} pcm_fmt_t;

typedef struct {
	double b0, b1, b2;
	double a1, a2;
	double z1[MAX_CH];
	double z2[MAX_CH];
} biquad_t;

static void biquad_init_shelf(biquad_t *q, double fs)
{
	/* ITU-R BS.1770-4 Stage 1 high-shelf pre-filter (exact bilinear transform for any fs). */
	const double f0 = 1681.974450955533;
	const double G = 3.999843853973347;
	const double Q = 0.7071752369554196;
	const double K = tan(M_PI * f0 / fs);
	const double Vh = pow(10.0, G / 20.0);
	const double Vb = pow(Vh, 0.4996667741545416);
	const double a0 = 1.0 + K / Q + K * K;

	memset(q, 0, sizeof *q);
	q->b0 = (Vh + Vb * K / Q + K * K) / a0;
	q->b1 = 2.0 * (K * K - Vh) / a0;
	q->b2 = (Vh - Vb * K / Q + K * K) / a0;
	q->a1 = 2.0 * (K * K - 1.0) / a0;
	q->a2 = (1.0 - K / Q + K * K) / a0;
}

static void biquad_init_rlb(biquad_t *q, double fs)
{
	/* ITU-R BS.1770-4 Stage 2 RLB high-pass filter (exact bilinear transform for any fs). */
	const double f0 = 38.13547087602444;
	const double Q = 0.5003270373238773;
	const double K = tan(M_PI * f0 / fs);
	const double a0 = 1.0 + K / Q + K * K;

	memset(q, 0, sizeof *q);
	q->b0 = 1.0 / a0;
	q->b1 = -2.0 / a0;
	q->b2 = 1.0 / a0;
	q->a1 = 2.0 * (K * K - 1.0) / a0;
	q->a2 = (1.0 - K / Q + K * K) / a0;
}

static inline double biquad_step(biquad_t *q, int ch, double x)
{
	/* Transposed Direct Form II */
	double y = q->b0 * x + q->z1[ch];
	q->z1[ch] = q->b1 * x - q->a1 * y + q->z2[ch];
	q->z2[ch] = q->b2 * x - q->a2 * y;
	return y;
}

static uint16_t rd_u16le(const uint8_t *p)
{
	return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t rd_u32le(const uint8_t *p)
{
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int read_exact(FILE *f, void *buf, size_t n)
{
	return fread(buf, 1, n, f) == n ? 0 : -1;
}

static int skip_bytes(FILE *f, uint64_t n)
{
	uint8_t tmp[4096];
	while (n > 0) {
		size_t chunk = n > sizeof tmp ? sizeof tmp : (size_t)n;
		if (fread(tmp, 1, chunk, f) != chunk)
			return -1;
		n -= chunk;
	}
	return 0;
}

static int parse_wav_header(FILE *f, unsigned *rate, unsigned *channels, pcm_fmt_t *fmt, uint64_t *data_bytes)
{
	uint8_t hdr[12];
	if (read_exact(f, hdr, sizeof hdr) < 0)
		return -1;
	if (memcmp(hdr, "RIFF", 4) != 0 || memcmp(hdr + 8, "WAVE", 4) != 0)
		return -1;

	bool have_fmt = false;
	uint16_t audio_fmt = 0, ch = 0, bits = 0;
	uint32_t sr = 0;

	for (;;) {
		uint8_t chdr[8];
		if (read_exact(f, chdr, sizeof chdr) < 0)
			return -1;
		uint32_t csize = rd_u32le(chdr + 4);
		if (memcmp(chdr, "fmt ", 4) == 0) {
			if (csize < 16 || csize > 4096)
				return -1;
			uint8_t fbuf[64];
			size_t rd = csize < sizeof fbuf ? csize : sizeof fbuf;
			if (read_exact(f, fbuf, rd) < 0)
				return -1;
			if (csize > rd && skip_bytes(f, csize - rd) < 0)
				return -1;
			audio_fmt = rd_u16le(fbuf + 0);
			ch = rd_u16le(fbuf + 2);
			sr = rd_u32le(fbuf + 4);
			bits = rd_u16le(fbuf + 14);
			if (audio_fmt == 0xFFFE && rd >= 40) {
				/* WAVE_FORMAT_EXTENSIBLE: SubFormat GUID first 2 bytes */
				audio_fmt = rd_u16le(fbuf + 24);
			}
			have_fmt = true;
		} else if (memcmp(chdr, "data", 4) == 0) {
			if (!have_fmt)
				return -1;
			*rate = sr;
			*channels = ch;
			/* Streaming WAV from flac/oggdec may set data chunk size to 0 or 0xFFFFFFFF (unknown). */
			*data_bytes = (csize == 0 || csize == 0xFFFFFFFFu) ? UINT64_MAX : (uint64_t)csize;
			if (audio_fmt == 1) {
				if (bits == 8) *fmt = FMT_U8;
				else if (bits == 16) *fmt = FMT_S16;
				else if (bits == 24) *fmt = FMT_S24;
				else if (bits == 32) *fmt = FMT_S32;
				else return -1;
			} else if (audio_fmt == 3 && bits == 32) {
				*fmt = FMT_F32;
			} else {
				return -1;
			}
			return 0;
		} else {
			if (skip_bytes(f, csize) < 0)
				return -1;
		}
		if (csize & 1) {
			if (skip_bytes(f, 1) < 0)
				return -1;
		}
	}
}

static size_t fmt_sample_bytes(pcm_fmt_t fmt)
{
	switch (fmt) {
	case FMT_U8:  return 1;
	case FMT_S16: return 2;
	case FMT_S24: return 3;
	case FMT_S32: return 4;
	case FMT_F32: return 4;
	default:      return 0;
	}
}

static inline double decode_sample(const uint8_t *p, pcm_fmt_t fmt)
{
	switch (fmt) {
	case FMT_U8:
		return ((double)p[0] - 128.0) / 128.0;
	case FMT_S16: {
		int16_t v = (int16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
		return (double)v / 32768.0;
	}
	case FMT_S24: {
		int32_t v = (int32_t)((uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16));
		if (v & 0x800000)
			v |= ~0xFFFFFF;
		return (double)v / 8388608.0;
	}
	case FMT_S32: {
		int32_t v = (int32_t)rd_u32le(p);
		return (double)v / 2147483648.0;
	}
	case FMT_F32: {
		float f;
		uint32_t u = rd_u32le(p);
		memcpy(&f, &u, sizeof f);
		return isfinite(f) ? (double)f : 0.0;
	}
	default:
		return 0.0;
	}
}

static bool compute_gated_lufs(const double *blocks, size_t nblocks, double *lufs_out)
{
	/* Step 1: Absolute gate > -70.0 LUFS */
	double sum_abs = 0.0;
	size_t cnt_abs = 0;
	for (size_t i = 0; i < nblocks; i++) {
		double z = blocks[i];
		if (z <= 0.0)
			continue;
		double lk = -0.691 + 10.0 * log10(z);
		if (lk > ABS_GATE_LUFS) {
			sum_abs += z;
			cnt_abs++;
		}
	}
	if (cnt_abs == 0 || sum_abs <= 0.0)
		return false;

	double rel_thresh = -0.691 + 10.0 * log10(sum_abs / (double)cnt_abs) + REL_GATE_OFFSET;

	/* Step 2: Relative gate > rel_thresh */
	double sum_rel = 0.0;
	size_t cnt_rel = 0;
	for (size_t i = 0; i < nblocks; i++) {
		double z = blocks[i];
		if (z <= 0.0)
			continue;
		double lk = -0.691 + 10.0 * log10(z);
		if (lk > rel_thresh) {
			sum_rel += z;
			cnt_rel++;
		}
	}
	if (cnt_rel == 0 || sum_rel <= 0.0)
		return false;

	*lufs_out = -0.691 + 10.0 * log10(sum_rel / (double)cnt_rel);
	return true;
}

static void usage(FILE *f)
{
	fprintf(f,
		"usage: capstan-rg-measure [OPTIONS] [FILE]\n"
		"  --rate HZ          raw PCM sample rate (omit to auto-read WAV header)\n"
		"  --channels 1|2     raw PCM channel count (default: 2)\n"
		"  --format FMT       raw PCM format: u8|s16|s24|s32|f32\n"
		"  --blocks           include 400 ms block mean-square energies in JSON output\n"
		"  --help             show this help\n");
}

int main(int argc, char **argv)
{
	unsigned rate = 0, channels = 2;
	pcm_fmt_t fmt = FMT_AUTO;
	bool emit_blocks = false;
	const char *path = NULL;

	for (int i = 1; i < argc; i++) {
		const char *a = argv[i];
		if (!strcmp(a, "--help") || !strcmp(a, "-h")) {
			usage(stdout);
			return 0;
		} else if (!strcmp(a, "--rate") && i + 1 < argc) {
			rate = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--channels") && i + 1 < argc) {
			channels = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--format") && i + 1 < argc) {
			const char *v = argv[++i];
			if (!strcmp(v, "u8")) fmt = FMT_U8;
			else if (!strcmp(v, "s16")) fmt = FMT_S16;
			else if (!strcmp(v, "s24")) fmt = FMT_S24;
			else if (!strcmp(v, "s32")) fmt = FMT_S32;
			else if (!strcmp(v, "f32")) fmt = FMT_F32;
			else {
				fprintf(stderr, "capstan-rg-measure: unknown format '%s'\n", v);
				return 2;
			}
		} else if (!strcmp(a, "--blocks")) {
			emit_blocks = true;
		} else if (a[0] != '-' && !path) {
			path = a;
		} else {
			fprintf(stderr, "capstan-rg-measure: unknown option '%s'\n", a);
			usage(stderr);
			return 2;
		}
	}

	FILE *in = stdin;
	if (path && strcmp(path, "-") != 0) {
		in = fopen(path, "rb");
		if (!in) {
			fprintf(stderr, "capstan-rg-measure: %s: %s\n", path, strerror(errno));
			return 1;
		}
	}

	uint64_t data_bytes = UINT64_MAX;
	if (rate == 0 || fmt == FMT_AUTO) {
		if (parse_wav_header(in, &rate, &channels, &fmt, &data_bytes) < 0) {
			fprintf(stderr, "capstan-rg-measure: invalid or unsupported WAV header\n");
			if (in != stdin)
				fclose(in);
			return 1;
		}
	}

	if (rate < 8000 || rate > 768000 || channels < 1 || channels > MAX_CH) {
		fprintf(stderr, "capstan-rg-measure: unsupported stream %u Hz %u ch\n", rate, channels);
		if (in != stdin)
			fclose(in);
		return 1;
	}

	size_t sb = fmt_sample_bytes(fmt);
	size_t fb = sb * channels;
	size_t hop = (size_t)((rate + 5u) / 10u);  /* 100 ms sub-block */
	if (hop == 0)
		hop = 1;

	biquad_t shelf, rlb;
	biquad_init_shelf(&shelf, (double)rate);
	biquad_init_rlb(&rlb, (double)rate);

	size_t bcap = 4096, nblocks = 0;
	double *blocks = malloc(bcap * sizeof(double));
	if (!blocks) {
		if (in != stdin)
			fclose(in);
		return 1;
	}

	double sub_ring[4] = {0.0, 0.0, 0.0, 0.0};
	size_t sub_count = 0;
	double sub_acc = 0.0;
	size_t sub_frames = 0;
	double peak = 0.0;
	uint64_t total_frames = 0;

	uint8_t raw[4096 * MAX_CH * 4];
	size_t chunk_frames = sizeof raw / fb;
	uint64_t remaining = data_bytes;

	while (remaining >= fb) {
		size_t want_frames = chunk_frames;
		if (remaining != UINT64_MAX && (uint64_t)want_frames * fb > remaining)
			want_frames = (size_t)(remaining / fb);
		if (want_frames == 0)
			break;
		size_t got = fread(raw, fb, want_frames, in);
		if (got == 0)
			break;
		if (remaining != UINT64_MAX)
			remaining -= (uint64_t)got * fb;

		for (size_t i = 0; i < got; i++) {
			const uint8_t *fp = raw + i * fb;
			double f_sq = 0.0;
			for (unsigned c = 0; c < channels; c++) {
				double x = decode_sample(fp + c * sb, fmt);
				double ax = fabs(x);
				if (ax > peak)
					peak = ax;
				double y = biquad_step(&rlb, (int)c, biquad_step(&shelf, (int)c, x));
				f_sq += y * y;
			}
			sub_acc += f_sq;
			sub_frames++;
			total_frames++;

			if (sub_frames == hop) {
				sub_ring[sub_count & 3u] = sub_acc;
				sub_count++;
				sub_acc = 0.0;
				sub_frames = 0;
				if (sub_count >= 4) {
					double z = (sub_ring[0] + sub_ring[1] + sub_ring[2] + sub_ring[3]) / (4.0 * (double)hop);
					if (nblocks == bcap) {
						size_t nc = bcap * 2;
						double *nb = realloc(blocks, nc * sizeof(double));
						if (!nb) {
							free(blocks);
							if (in != stdin)
								fclose(in);
							return 1;
						}
						blocks = nb;
						bcap = nc;
					}
					blocks[nblocks++] = z;
				}
			}
		}
	}

	if (in != stdin)
		fclose(in);

	/* Short track fallback (< 400 ms): use whatever energy was accumulated. */
	if (nblocks == 0 && total_frames > 0) {
		double tot = sub_acc;
		for (size_t i = 0; i < sub_count && i < 4; i++)
			tot += sub_ring[i];
		blocks[nblocks++] = tot / (double)total_frames;
	}

	double lufs = 0.0;
	bool defined = compute_gated_lufs(blocks, nblocks, &lufs);
	double duration_s = (double)total_frames / (double)rate;

	printf("{\"ok\":true,\"rate\":%u,\"channels\":%u,\"frames\":%llu,\"duration_s\":%.3f,\"peak\":%.6f",
	       rate, channels, (unsigned long long)total_frames, duration_s, peak);
	if (defined) {
		double gain_db = RG2_REF_LUFS - lufs;
		printf(",\"lufs\":%.3f,\"gain_db\":%.2f", lufs, gain_db);
	} else {
		printf(",\"lufs\":null,\"gain_db\":null");
	}
	if (emit_blocks) {
		printf(",\"blocks\":[");
		for (size_t i = 0; i < nblocks; i++) {
			if (i)
				putchar(',');
			printf("%.8g", blocks[i]);
		}
		putchar(']');
	}
	puts("}");

	free(blocks);
	return 0;
}
