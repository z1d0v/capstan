/* SPDX-License-Identifier: MIT
 * DSEE profile helper (not run by the tests): where the time of one DSEE instance goes. It is dsee.c plus
 * vendorlib.c with a counting wrapper on every function the library imports from us, and a clock around each
 * library call. Uses the files from your own firmware, like the plugin.
 *
 *   sh dsee/build.sh out                       # on aarch64 (the player, or an aarch64 root under qemu)
 *   cc -std=c11 -O2 -D_DEFAULT_SOURCE -D_GNU_SOURCE -w -ffp-contract=off -Idsee -o dsee-prof tests/dsee-prof.c \
 *      $(ls out/obj/*.o | grep -v /vendorlib.o) -lm
 *   ./dsee-prof /var/lib/capstan/vendor/dsee IN_RATE RATIO CODEC KBPS SECONDS [CHUNK]
 *   e.g. 44100 4 16 -1 10 (lossless, 4x) or 44100 4 2 320 10 (MP3 320 kbps)
 *
 * Prints the library's time as a share of real time (one core), mean and worst time per call against the call's
 * real-time budget, and calls per second of audio of each imported math and memory function, with their price on
 * this machine. The input is synthetic (tones, a sweep and noise at about -12 dBFS). */
#define _GNU_SOURCE
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <math.h>
static unsigned long long c_powf, c_expf, c_exp2f, c_log10f, c_log10, c_cos, c_sin, c_sincos;
static unsigned long long c_memcpy, c_memmove, c_memset, b_memcpy, b_memmove, b_memset;
float prof_powf(float a, float b); float prof_expf(float a); float prof_exp2f(float a); float prof_log10f(float a);
double prof_log10(double a); double prof_cos(double a); double prof_sin(double a);
void prof_sincos(double a, double *s, double *c);
void *prof_memcpy(void *d, const void *s, size_t n); void *prof_memmove(void *d, const void *s, size_t n);
void *prof_memset(void *d, int c, size_t n);
#define bnc_powf prof_powf
#define bnc_expf prof_expf
#define bnc_exp2f prof_exp2f
#define bnc_log10f prof_log10f
#define bnc_log10 prof_log10
#define bnc_cos prof_cos
#define bnc_sin prof_sin
#define bnc_sincos prof_sincos
#define memcpy prof_memcpy
#define memmove prof_memmove
#define memset prof_memset
#include "vendorlib.c"
#undef bnc_powf
#undef bnc_expf
#undef bnc_exp2f
#undef bnc_log10f
#undef bnc_log10
#undef bnc_cos
#undef bnc_sin
#undef bnc_sincos
#undef memcpy
#undef memmove
#undef memset
float bnc_powf(float, float); float bnc_expf(float); float bnc_exp2f(float); float bnc_log10f(float);
double bnc_log10(double); double bnc_cos(double); double bnc_sin(double); void bnc_sincos(double, double *, double *);
float prof_powf(float a, float b) { c_powf++; return bnc_powf(a, b); }
float prof_expf(float a) { c_expf++; return bnc_expf(a); }
float prof_exp2f(float a) { c_exp2f++; return bnc_exp2f(a); }
float prof_log10f(float a) { c_log10f++; return bnc_log10f(a); }
double prof_log10(double a) { c_log10++; return bnc_log10(a); }
double prof_cos(double a) { c_cos++; return bnc_cos(a); }
double prof_sin(double a) { c_sin++; return bnc_sin(a); }
void prof_sincos(double a, double *s, double *c) { c_sincos++; bnc_sincos(a, s, c); }
void *prof_memcpy(void *d, const void *s, size_t n) { c_memcpy++; b_memcpy += n; return memcpy(d, s, n); }
void *prof_memmove(void *d, const void *s, size_t n) { c_memmove++; b_memmove += n; return memmove(d, s, n); }
void *prof_memset(void *d, int c, size_t n) { c_memset++; b_memset += n; return memset(d, c, n); }

#include "dsee.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

static void reset_counts(void)
{
	c_powf = c_expf = c_exp2f = c_log10f = c_log10 = c_cos = c_sin = c_sincos = 0;
	c_memcpy = c_memmove = c_memset = b_memcpy = b_memmove = b_memset = 0;
}

int main(int argc, char **argv)
{
	if (argc < 7) { fputs("usage: dsee-prof DIR IN_RATE RATIO CODEC KBPS SECONDS [CHUNK]\n", stderr); return 2; }
	char err[512];
	double t0 = now();
	dsee_lib *lib = dsee_lib_open(argv[1], err, sizeof err);
	if (!lib) { fprintf(stderr, "%s\n", err); return 1; }
	int rate = atoi(argv[2]), ratio = atoi(argv[3]);
	dsee_params p = {rate, rate * ratio, atoi(argv[4]), atoi(argv[5])};
	double secs = atof(argv[6]);
	unsigned chunk = argc > 7 ? (unsigned)atoi(argv[7]) : 1024;
	double t1 = now();
	dsee_inst *d = dsee_inst_new(lib, &p);
	if (!d) { fputs("refused\n", stderr); return 3; }
	double t2 = now();
	size_t frames = (size_t)(secs * rate) / chunk * chunk;
	float *l = malloc(4 * frames), *r = malloc(4 * frames);
	unsigned s = 12345;
	for (size_t i = 0; i < frames; i++) {   /* music-like: two tones, a sweep and noise, ~-12 dBFS */
		s = s * 1103515245u + 12345u;
		float n = ((s >> 9) / 8388608.0f - 1.0f) * 0.05f;
		double t = (double)i / rate;
		l[i] = 0.2f * sinf(2 * M_PI * 220 * t) + 0.1f * sinf(2 * M_PI * (500 + 4000 * fmod(t, 2.0)) * t) + n;
		r[i] = 0.2f * sinf(2 * M_PI * 330 * t) + 0.08f * sinf(2 * M_PI * 3000 * t) + n;
	}
	float *ol = malloc(4 * chunk * ratio), *or_ = malloc(4 * chunk * ratio);
	reset_counts();
	double worst = 0, sum = 0;
	size_t calls = 0, produced = 0;
	for (size_t i = 0; i + chunk <= frames; i += chunk) {
		double a = now();
		int n = dsee_inst_run(d, l + i, r + i, chunk, ol, or_);
		double b = now() - a;
		if (n < 0) { fputs("execute failed\n", stderr); return 1; }
		produced += (size_t)n;
		sum += b; calls++;
		if (b > worst) worst = b;
	}
	double audio = (double)frames / rate;
	printf("rate %d x%d codec %d kbps %d chunk %u: %.1f s audio, open %.3f s, new+init %.3f s, delay %u\n",
	       rate, ratio, p.codec, p.bitrate_kbps, chunk, audio, t1 - t0, t2 - t1, dsee_inst_delay(d));
	printf("execute: %.3f s total = %.1f%% of one core (realtime load), mean %.3f ms/call, worst %.3f ms "
	       "(budget per call %.3f ms), output frames %zu\n",
	       sum, 100 * sum / audio, 1e3 * sum / calls, 1e3 * worst, 1e3 * chunk / rate, produced);
	printf("calls per second of audio: powf %.0f expf %.0f exp2f %.0f log10f %.0f log10 %.0f cos %.0f sin %.0f "
	       "sincos %.0f | memcpy %.0f (%.0f kB) memmove %.0f (%.0f kB) memset %.0f (%.0f kB)\n",
	       c_powf / audio, c_expf / audio, c_exp2f / audio, c_log10f / audio, c_log10 / audio, c_cos / audio,
	       c_sin / audio, c_sincos / audio, c_memcpy / audio, b_memcpy / audio / 1e3, c_memmove / audio,
	       b_memmove / audio / 1e3, c_memset / audio, b_memset / audio / 1e3);
	/* the same math calls alone, to price them on this machine */
	volatile float acc = 0; volatile double accd = 0;
	size_t N = 2000000;
	double a = now();
	for (size_t i = 0; i < N; i++) acc += bnc_powf(1.0001f + i * 1e-7f, 0.3f);
	double tp = (now() - a) / N;
	a = now(); for (size_t i = 0; i < N; i++) acc += bnc_expf(-1.0f + i * 1e-7f); double te = (now() - a) / N;
	a = now(); for (size_t i = 0; i < N; i++) acc += bnc_log10f(1.0f + i * 1e-6f); double tl = (now() - a) / N;
	a = now(); for (size_t i = 0; i < N; i++) accd += bnc_cos(i * 1e-6); double tc = (now() - a) / N;
	double est = (c_powf * tp + (c_expf + c_exp2f) * te + (c_log10f + c_log10) * tl
		      + (c_cos + c_sin + 2 * c_sincos) * tc) / audio;
	printf("math price here: powf %.0f ns, expf %.0f ns, log10f %.0f ns, cos %.0f ns -> math ~%.1f%% of execute\n",
	       tp * 1e9, te * 1e9, tl * 1e9, tc * 1e9, 100 * est / (sum / audio));
	return 0;
}
