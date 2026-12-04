/* SPDX-License-Identifier: MIT
 * capstan-remaster - 8fs polyphase halfband FIR upsampler for Sony NW-WM1AM2/ZM2 DSD Remastering.
 *
 * Upsamples stereo PCM to exact integer-multiple 8fs (352.8 kHz for the 44.1 kHz crystal family,
 * 384.0 kHz for the 48.0 kHz crystal family) using cascaded double-precision linear-phase Kaiser
 * halfband 2x FIR stages (-120 dB stopband, zero fractional resampling) and writes S32_LE stereo
 * to hw:imxaudiocxd3778,3 (walkman_remaster), where the LIF-MD6000 FPGA converts 8fs PCM into
 * real-time DSD256 (4.4 mm BTL balanced output only).
 *
 * Reads interleaved stereo S32_LE (or F32 / S16_LE) on stdin with the rate from CAPSTAN_PIPE_RATE
 * / CAPSTAN_PIPE_FORMAT (capstan-mpd's 0003 patch) or CLI flags, matching capstan-dsp's pipe ABI.
 *
 *   capstan-remaster [--rate N] [--format 32|f|16] [--device PCM] [--headroom-db DB] [--stdout]
 */
#define _GNU_SOURCE
#include <alsa/asoundlib.h>
#include <errno.h>
#include <locale.h>
#include <math.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define DEFAULT_DEVICE "hw:imxaudiocxd3778,3"
#define DEFAULT_HEADROOM_DB (-3.0)  /* SACD/DSD modulator headroom against intersample peaks */
#define MAX_STAGES 3
#define MAX_K 64                    /* max half-odd tap pairs per stage (2*MAX_K = 128 history) */
#define IN_BLOCK 256u               /* input frames per block (<= 2048 output frames at 8x) */

static volatile sig_atomic_t g_stop;
static void on_sig(int s) { (void)s; g_stop = 1; }

static void logmsg(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	fputs("capstan-remaster: ", stderr);
	vfprintf(stderr, fmt, ap);
	fputc('\n', stderr);
	va_end(ap);
}

/* Modified Bessel function I0(x) for Kaiser window design. */
static double bessel_i0(double x)
{
	double s = 1.0, t = 1.0, h = x * 0.5;
	for (int k = 1; k < 40; k++) {
		t *= (h / k) * (h / k);
		s += t;
		if (t < s * 1e-17)
			break;
	}
	return s;
}

typedef struct {
	int K;                        /* number of odd-tap pairs; group delay = K input / 2K output */
	double c[MAX_K];              /* 2 * h[2j+1], normalized so sum(c) == 0.5 (DC gain == 1.0) */
	double hist[2][2 * MAX_K];    /* stereo sliding input history, newest at 2*K - 1 */
	size_t drop;                  /* initial output samples to discard for exact alignment */
} up2_stage_t;

static void up2_init(up2_stage_t *st, double tw)
{
	const double A = 120.0;
	const double beta = 0.1102 * (A - 8.7);
	int n = (int)ceil((A - 7.95) / (14.36 * tw));
	int m = ((n + 1) / 2) | 1;    /* odd half-length */
	int K = (m + 1) / 2;
	if (K < 2)
		K = 2;
	if (K > MAX_K)
		K = MAX_K;
	m = 2 * K - 1;

	memset(st, 0, sizeof *st);
	st->K = K;
	st->drop = (size_t)(2 * K);

	double inv_i0 = 1.0 / bessel_i0(beta);
	double sum = 0.0;
	for (int j = 0; j < K; j++) {
		int k = 2 * j + 1;
		double r = (double)k / (double)m;
		double arg = 1.0 - r * r;
		double w = bessel_i0(beta * (arg > 0.0 ? sqrt(arg) : 0.0)) * inv_i0;
		double sign = (j & 1) ? -1.0 : 1.0;
		double h = sign / (M_PI * (double)k) * w;
		st->c[j] = 2.0 * h;
		sum += st->c[j];
	}
	/* Normalize so sum(c) == 0.5 -> DC gain of odd sample sum(c[j]*(1+1)) == 1.0 exactly. */
	double norm = 0.5 / sum;
	for (int j = 0; j < K; j++)
		st->c[j] *= norm;
}

/* Process `nin` interleaved stereo frames -> up to `2 * nin` output frames (dropping initial delay). */
static size_t up2_process(up2_stage_t *st, const double *in, size_t nin, double *out)
{
	const int K = st->K;
	const int H = 2 * K;
	size_t nout = 0;

	for (size_t i = 0; i < nin; i++) {
		double ev[2], od[2];
		for (int ch = 0; ch < 2; ch++) {
			double *h = st->hist[ch];
			memmove(h, h + 1, (size_t)(H - 1) * sizeof(double));
			h[H - 1] = in[i * 2 + (size_t)ch];
			ev[ch] = h[K - 1];
			double acc = 0.0;
			for (int j = 0; j < K; j++)
				acc += st->c[j] * (h[K - 1 - j] + h[K + j]);
			od[ch] = acc;
		}
		if (st->drop > 0) {
			st->drop--;
		} else {
			out[nout * 2]     = ev[0];
			out[nout * 2 + 1] = ev[1];
			nout++;
		}
		if (st->drop > 0) {
			st->drop--;
		} else {
			out[nout * 2]     = od[0];
			out[nout * 2 + 1] = od[1];
			nout++;
		}
	}
	return nout;
}

/* Map input rate -> (target 8fs rate, number of 2x stages). Returns 0 on success, -1 if unsupported. */
static int remaster_plan(unsigned in_rate, unsigned *out_rate, int *nstages)
{
	switch (in_rate) {
	case 44100:  *out_rate = 352800; *nstages = 3; return 0;
	case 88200:  *out_rate = 352800; *nstages = 2; return 0;
	case 176400: *out_rate = 352800; *nstages = 1; return 0;
	case 352800: *out_rate = 352800; *nstages = 0; return 0;
	case 48000:  *out_rate = 384000; *nstages = 3; return 0;
	case 96000:  *out_rate = 384000; *nstages = 2; return 0;
	case 192000: *out_rate = 384000; *nstages = 1; return 0;
	case 384000: *out_rate = 384000; *nstages = 0; return 0;
	default:     return -1;
	}
}

/* Transition widths for each stage, in cycles per OUTPUT sample of that stage (the Kaiser length formula and the
 * halfband centre at 0.25 are both in the stage's output rate; stage 0 = steepest, later stages have wide guard bands). */
static double stage_tw(int stage_idx, int total_stages)
{
	/* Relative position from the 1fs input: 0 = 1fs->2fs, 1 = 2fs->4fs, 2 = 4fs->8fs */
	int from_top = total_stages - 1 - stage_idx;
	/* 1fs -> 2fs: flat to 0.454 fs (~20 kHz at 44.1k), images from 0.546 fs: 0.046 cycles/output sample. (0.092 was
	 * the width in input-fs units: it made the stage flat only to 0.408 fs, -0.3 dB and a -30 dBc image at 20 kHz.) */
	if (from_top == 2) return 0.046;
	if (from_top == 1) return 0.250;  /* 2fs -> 4fs */
	return 0.360;                     /* 4fs -> 8fs */
}

static snd_pcm_t *open_alsa(const char *dev, unsigned rate)
{
	snd_pcm_t *pcm = NULL;
	int err = snd_pcm_open(&pcm, dev, SND_PCM_STREAM_PLAYBACK, 0);
	if (err < 0) {
		logmsg("open %s: %s", dev, snd_strerror(err));
		return NULL;
	}
	snd_pcm_hw_params_t *hw;
	snd_pcm_hw_params_alloca(&hw);
	unsigned actual = rate;
	snd_pcm_uframes_t period = 4096, buf = 16384;
	if ((err = snd_pcm_hw_params_any(pcm, hw)) < 0 ||
	    (err = snd_pcm_hw_params_set_access(pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED)) < 0 ||
	    (err = snd_pcm_hw_params_set_format(pcm, hw, SND_PCM_FORMAT_S32_LE)) < 0 ||
	    (err = snd_pcm_hw_params_set_channels(pcm, hw, 2)) < 0 ||
	    (err = snd_pcm_hw_params_set_rate_near(pcm, hw, &actual, 0)) < 0 ||
	    (err = snd_pcm_hw_params_set_period_size_near(pcm, hw, &period, 0)) < 0 ||
	    (err = snd_pcm_hw_params_set_buffer_size_near(pcm, hw, &buf)) < 0 ||
	    (err = snd_pcm_hw_params(pcm, hw)) < 0) {
		logmsg("hw_params %s (%u Hz): %s", dev, rate, snd_strerror(err));
		snd_pcm_close(pcm);
		return NULL;
	}
	if (actual != rate) {
		logmsg("%s: requested %u Hz, got %u Hz", dev, rate, actual);
		snd_pcm_close(pcm);
		return NULL;
	}
	return pcm;
}

static int write_out(snd_pcm_t *pcm, bool to_stdout, const int32_t *s32, size_t nframes)
{
	if (nframes == 0)
		return 0;
	if (to_stdout) {
		const uint8_t *p = (const uint8_t *)s32;
		size_t left = nframes * 2 * sizeof(int32_t);
		while (left > 0) {
			ssize_t w = write(STDOUT_FILENO, p, left);
			if (w < 0 && errno == EINTR)
				continue;
			if (w <= 0)
				return -1;
			p += (size_t)w;
			left -= (size_t)w;
		}
		return 0;
	}
	size_t done = 0;
	while (done < nframes && !g_stop) {
		snd_pcm_sframes_t w = snd_pcm_writei(pcm, s32 + done * 2, nframes - done);
		if (w == -EPIPE) {
			if (snd_pcm_prepare(pcm) < 0)
				return -1;
			continue;
		}
		if (w == -ESTRPIPE) {
			while ((w = snd_pcm_resume(pcm)) == -EAGAIN && !g_stop)
				usleep(10000);
			if (w < 0 && snd_pcm_prepare(pcm) < 0)
				return -1;
			continue;
		}
		if (w < 0)
			return -1;
		done += (size_t)w;
	}
	return 0;
}

static int32_t dbl_to_s32(double v)
{
	if (v >= 1.0)
		return INT32_MAX;
	if (v <= -1.0)
		return INT32_MIN;
	double scaled = v * 2147483648.0;
	if (scaled >= 2147483647.0)
		return INT32_MAX;
	if (scaled <= -2147483648.0)
		return INT32_MIN;
	return (int32_t)llround(scaled);
}

static void usage(FILE *f)
{
	fprintf(f,
		"usage: capstan-remaster [OPTIONS]\n"
		"  --rate HZ            input sample rate (default: $CAPSTAN_PIPE_RATE)\n"
		"  --format 32|f|16     input sample format (default: $CAPSTAN_PIPE_FORMAT or 32)\n"
		"  --device PCM         ALSA playback PCM (default: %s)\n"
		"  --headroom-db DB     DSD modulator headroom in dB, <= 0 (default: %.1f)\n"
		"  --stdout             write S32_LE stereo 8fs PCM to stdout (host tests)\n"
		"  --plan               print target 8fs rate and stage count for --rate and exit\n"
		"  --help               show this help\n",
		DEFAULT_DEVICE, DEFAULT_HEADROOM_DB);
}

int main(int argc, char **argv)
{
	setlocale(LC_ALL, "C");
	const char *env_rate = getenv("CAPSTAN_PIPE_RATE");
	const char *env_fmt = getenv("CAPSTAN_PIPE_FORMAT");
	unsigned in_rate = env_rate ? (unsigned)strtoul(env_rate, NULL, 10) : 0u;
	const char *fmt = (env_fmt && env_fmt[0]) ? env_fmt : "32";
	const char *device = DEFAULT_DEVICE;
	double headroom_db = DEFAULT_HEADROOM_DB;
	bool to_stdout = false;
	bool plan_only = false;

	for (int i = 1; i < argc; i++) {
		const char *a = argv[i];
		if (!strcmp(a, "--help") || !strcmp(a, "-h")) {
			usage(stdout);
			return 0;
		} else if (!strcmp(a, "--rate") && i + 1 < argc) {
			in_rate = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--format") && i + 1 < argc) {
			fmt = argv[++i];
		} else if (!strcmp(a, "--device") && i + 1 < argc) {
			device = argv[++i];
		} else if (!strcmp(a, "--headroom-db") && i + 1 < argc) {
			headroom_db = strtod(argv[++i], NULL);
			if (headroom_db > 0.0)
				headroom_db = 0.0;
			if (headroom_db < -24.0)
				headroom_db = -24.0;
		} else if (!strcmp(a, "--stdout")) {
			to_stdout = true;
		} else if (!strcmp(a, "--plan")) {
			plan_only = true;
		} else {
			fprintf(stderr, "capstan-remaster: unknown option '%s'\n", a);
			usage(stderr);
			return 2;
		}
	}

	unsigned out_rate = 0;
	int nstages = 0;
	if (remaster_plan(in_rate, &out_rate, &nstages) < 0) {
		logmsg("unsupported input rate %u Hz (expected 44.1..384 kHz)", in_rate);
		return 1;
	}

	if (plan_only) {
		printf("{\"in_rate\":%u,\"out_rate\":%u,\"stages\":%d,\"factor\":%u,\"headroom_db\":%.2f}\n",
		       in_rate, out_rate, nstages, 1u << nstages, headroom_db);
		return 0;
	}

	int in_mode = 0; /* 0 = s32, 1 = f32, 2 = s16 */
	size_t in_frame_bytes = 8;
	if (!strcmp(fmt, "32") || !strcmp(fmt, "s32")) {
		in_mode = 0;
		in_frame_bytes = 8;
	} else if (!strcmp(fmt, "f") || !strcmp(fmt, "f32")) {
		in_mode = 1;
		in_frame_bytes = 8;
	} else if (!strcmp(fmt, "16") || !strcmp(fmt, "s16")) {
		in_mode = 2;
		in_frame_bytes = 4;
	} else {
		logmsg("unsupported format '%s' (expected 32|f|16)", fmt);
		return 2;
	}

	signal(SIGTERM, on_sig);
	signal(SIGINT, on_sig);
	signal(SIGPIPE, SIG_IGN);

	up2_stage_t stages[MAX_STAGES];
	for (int s = 0; s < nstages; s++)
		up2_init(&stages[s], stage_tw(s, nstages));

	snd_pcm_t *pcm = NULL;
	if (!to_stdout) {
		pcm = open_alsa(device, out_rate);
		if (!pcm)
			return 1;
	}

	const double gain = (headroom_db == 0.0) ? 1.0 : pow(10.0, headroom_db / 20.0);
	const bool bit_exact_pass = (nstages == 0 && in_mode == 0 && headroom_db == 0.0);

	uint8_t raw[IN_BLOCK * 8];
	double buf_a[IN_BLOCK * 8 * 2];
	double buf_b[IN_BLOCK * 8 * 2];
	int32_t out_s32[IN_BLOCK * 8 * 2];

	int rc = 0;
	uint64_t total_in = 0, total_out = 0;

	while (!g_stop) {
		size_t want = IN_BLOCK * in_frame_bytes;
		if (want > sizeof(raw))
			want = sizeof(raw);
		size_t got = 0;
		while (got < want) {
			ssize_t r = read(STDIN_FILENO, raw + got, want - got);
			if (r < 0 && errno == EINTR)
				continue;
			if (r <= 0)
				break;
			got += (size_t)r;
		}
		size_t nin = got / in_frame_bytes;
		if (nin == 0)
			break;
		total_in += nin;

		if (bit_exact_pass) {
			memcpy(out_s32, raw, nin * 8);
			if (write_out(pcm, to_stdout, out_s32, nin) < 0) {
				rc = 1;
				break;
			}
			total_out += nin;
			continue;
		}

		for (size_t i = 0; i < nin; i++) {
			double l = 0.0, r = 0.0;
			if (in_mode == 0) {
				int32_t il, ir;
				memcpy(&il, raw + i * 8, 4);
				memcpy(&ir, raw + i * 8 + 4, 4);
				l = (double)il / 2147483648.0;
				r = (double)ir / 2147483648.0;
			} else if (in_mode == 1) {
				float fl, fr;
				memcpy(&fl, raw + i * 8, 4);
				memcpy(&fr, raw + i * 8 + 4, 4);
				l = isfinite(fl) ? (double)fl : 0.0;
				r = isfinite(fr) ? (double)fr : 0.0;
			} else {
				int16_t il, ir;
				memcpy(&il, raw + i * 4, 2);
				memcpy(&ir, raw + i * 4 + 2, 2);
				l = (double)il / 32768.0;
				r = (double)ir / 32768.0;
			}
			buf_a[i * 2]     = l * gain;
			buf_a[i * 2 + 1] = r * gain;
		}

		double *src = buf_a, *dst = buf_b;
		size_t n = nin;
		for (int s = 0; s < nstages; s++) {
			n = up2_process(&stages[s], src, n, dst);
			double *tmp = src;
			src = dst;
			dst = tmp;
		}

		for (size_t i = 0; i < n * 2; i++)
			out_s32[i] = dbl_to_s32(src[i]);

		if (write_out(pcm, to_stdout, out_s32, n) < 0) {
			rc = 1;
			break;
		}
		total_out += n;
	}

	/* Flush each stage's group delay with zeros so total_out == total_in * (1 << nstages). */
	if (rc == 0 && !g_stop && nstages > 0 && total_in > 0) {
		uint64_t expected_out = total_in << nstages;
		memset(buf_a, 0, sizeof buf_a);
		while (total_out < expected_out && !g_stop) {
			size_t n = IN_BLOCK;
			memset(buf_a, 0, n * 2 * sizeof(double));
			double *src = buf_a, *dst = buf_b;
			for (int s = 0; s < nstages; s++) {
				n = up2_process(&stages[s], src, n, dst);
				double *tmp = src;
				src = dst;
				dst = tmp;
			}
			if (total_out + n > expected_out)
				n = (size_t)(expected_out - total_out);
			for (size_t i = 0; i < n * 2; i++)
				out_s32[i] = dbl_to_s32(src[i]);
			if (write_out(pcm, to_stdout, out_s32, n) < 0) {
				rc = 1;
				break;
			}
			total_out += n;
		}
	}

	if (pcm) {
		if (rc == 0 && !g_stop)
			snd_pcm_drain(pcm);
		else
			snd_pcm_drop(pcm);
		snd_pcm_close(pcm);
	}
	return rc;
}
