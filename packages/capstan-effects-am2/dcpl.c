/* SPDX-License-Identifier: MIT */
/* dcpl.c - see dcpl.h. Build bit-exact with: -O2 -ffp-contract=off (no -ffast-math). */
#include "dcpl.h"
#include "dcpl_tables.h"
#include <math.h>
#include <string.h>

#if defined(__clang__)
#pragma clang fp contract(off)
#elif defined(__GNUC__)
#pragma GCC optimize("fp-contract=off")
#endif

/* The player's type map: {dccut row, shelf row, shelf row} */
static const unsigned char kMap[DCPL_TYPE_COUNT][3] = {
    {0,0,0}, {1,2,2},{2,2,2},{3,2,2}, {1,3,3},{2,3,3},{3,3,3}, {1,4,4},{2,4,4},{3,4,4}
};
static const char *const kNames[DCPL_TYPE_COUNT] = {
    "off","type_a_low","type_a_normal","type_a_high","type_b_low","type_b_normal","type_b_high",
    "type_c_low","type_c_normal","type_c_high"
};
/* Design frequencies of the table rows (Hz, at the table's own rate). */
#define DCCUT_HZ(row)  (0.99770 * (double)(1u << (row)))   /* 1,2,4,8,16 Hz (x0.9977)   */
#define SHELF_HZ(row)  ((row) ? 20.0 + 10.0 * (row) : 0.0)  /* zero at 30..100 Hz, 0=flat */
#define SHELF_DB 0.4

int dcpl_type_from_string(const char *s)
{
    if (!s) return -1;
    for (int i = 0; i < DCPL_TYPE_COUNT; i++) if (!strcmp(s, kNames[i])) return i;
    return -1;
}

static double bilin_pole(double f, double fs) { double K = tan(M_PI * f / fs); return (1 - K) / (1 + K); }

void dcpl_design(float c[9], double fs, double hpf_hz, double zero_hz, double db)
{
    double p = bilin_pole(hpf_hz, fs);
    c[0] = (float)-p; c[1] = (float)((1 + p) / 2); c[2] = (float)(-(1 + p) / 2);
    for (int k = 1; k <= 2; k++) {
        float *d = c + 3 * k;
        if (zero_hz <= 0) { d[0] = 0.f; d[1] = 1.f; d[2] = 0.f; continue; }
        double pz = bilin_pole(zero_hz * pow(10.0, -db / 20.0), fs);
        double qz = bilin_pole(zero_hz, fs);
        double g = (1 + pz) / (1 + qz);           /* unity gain at Nyquist */
        d[0] = (float)-pz; d[1] = (float)g; d[2] = (float)(-g * qz);
    }
}

int dcpl_init(dcpl_t *st, int rate, dcpl_type type, dcpl_mode mode)
{
    if (!st || rate < 8000 || (unsigned)type >= DCPL_TYPE_COUNT) return -1;
    memset(st, 0, sizeof *st);
    st->rate = rate; st->type = type; st->mode = mode; st->clamp = 1;
    const unsigned char *m = kMap[type];
    int ti = -1;
    for (int i = 0; i < 7; i++) if (dcpl_tab_rates[i] == rate) ti = i;
    if (mode == DCPL_MODE_SONY && ti >= 0) {
        memcpy(st->c + 0, dcpl_dccut[ti][m[0]], 3 * sizeof(float));
        memcpy(st->c + 3, dcpl_bcurve[ti][m[1]], 3 * sizeof(float));
        memcpy(st->c + 6, dcpl_bcurve[ti][m[2]], 3 * sizeof(float));
        st->exact = 1;
    } else if (mode == DCPL_MODE_SONY) {
        dcpl_design(st->c, rate, DCCUT_HZ(m[0]), SHELF_HZ(m[1]), SHELF_DB);
    } else {
        /* Sony's interleaved filter runs at an effective 2*fs, so every corner it applies
         * to a channel is twice the table's design value. Reproduce that per channel. */
        dcpl_design(st->c, rate, 2.0 * DCCUT_HZ(m[0]), 2.0 * SHELF_HZ(m[1]), SHELF_DB);
    }
    return 0;
}

void dcpl_reset(dcpl_t *st) { memset(st->s, 0, sizeof st->s); }

#define DCPL_HI 0x1.fffffcp-1f   /* the player's positive clip */

static inline float clip(float y, int clamp)
{
    return clamp ? ((y > DCPL_HI) ? DCPL_HI : fmaxf(y, -1.0f)) : y;
}

/* One sample through the 3-stage cascade. Operation order matches Sony's code exactly:
 * y = (b1*x[n-1] + b0*x[n]) - a1*y[n-1], every product rounded (no FMA). */
static inline float tick(const float *restrict c, float *restrict s, float x, int clamp)
{
    float y1 = (c[2] * s[0] + c[1] * x ) - c[0] * s[1];
    float y2 = (c[5] * s[1] + c[4] * y1) - c[3] * s[2];
    float y3 = (c[8] * s[2] + c[7] * y2) - c[6] * s[3];
    y3 = clip(y3, clamp);
    s[0] = x; s[1] = y1; s[2] = y2; s[3] = y3;
    return y3;
}

void dcpl_process_interleaved(dcpl_t *st, const float *in, float *out, size_t frames)
{
    float c[9]; memcpy(c, st->c, sizeof c);
    const int cl = st->clamp;
    if (st->mode == DCPL_MODE_SONY) {
        /* Sony: the interleaved stereo buffer IS the sequence its filter sees. */
        float s[4]; memcpy(s, st->s[0], sizeof s);
        for (size_t i = 0; i < 2 * frames; i++) out[i] = tick(c, s, in[i], cl);
        memcpy(st->s[0], s, sizeof s);
    } else if (st->mode == DCPL_MODE_MIDSIDE) {
        float s[4]; memcpy(s, st->s[0], sizeof s);
        for (size_t i = 0; i < frames; i++) {
            float l = in[2 * i], r = in[2 * i + 1];
            float m = tick(c, s, 0.5f * (l + r), 0), d = 0.5f * (l - r);
            out[2 * i] = clip(m + d, cl); out[2 * i + 1] = clip(m - d, cl);
        }
        memcpy(st->s[0], s, sizeof s);
    } else {
        float sl[4], sr[4]; memcpy(sl, st->s[0], sizeof sl); memcpy(sr, st->s[1], sizeof sr);
        for (size_t i = 0; i < frames; i++) {   /* two independent chains -> 2 lanes ILP / NEON */
            float l = in[2 * i], r = in[2 * i + 1];
            out[2 * i]     = tick(c, sl, l, cl);
            out[2 * i + 1] = tick(c, sr, r, cl);
        }
        memcpy(st->s[0], sl, sizeof sl); memcpy(st->s[1], sr, sizeof sr);
    }
}

void dcpl_process_planar(dcpl_t *st, const float *inL, const float *inR,
                         float *outL, float *outR, size_t frames)
{
    float c[9]; memcpy(c, st->c, sizeof c);
    const int cl = st->clamp;
    if (st->mode == DCPL_MODE_SONY) {
        float s[4]; memcpy(s, st->s[0], sizeof s);
        for (size_t i = 0; i < frames; i++) {
            float l = inL[i], r = inR[i];          /* read both first: allows in-place */
            outL[i] = tick(c, s, l, cl);
            outR[i] = tick(c, s, r, cl);
        }
        memcpy(st->s[0], s, sizeof s);
    } else if (st->mode == DCPL_MODE_MIDSIDE) {
        float s[4]; memcpy(s, st->s[0], sizeof s);
        for (size_t i = 0; i < frames; i++) {
            float l = inL[i], r = inR[i];
            float m = tick(c, s, 0.5f * (l + r), 0), d = 0.5f * (l - r);
            outL[i] = clip(m + d, cl); outR[i] = clip(m - d, cl);
        }
        memcpy(st->s[0], s, sizeof s);
    } else {
        float sl[4], sr[4]; memcpy(sl, st->s[0], sizeof sl); memcpy(sr, st->s[1], sizeof sr);
        for (size_t i = 0; i < frames; i++) {
            float l = inL[i], r = inR[i];
            outL[i] = tick(c, sl, l, cl);
            outR[i] = tick(c, sr, r, cl);
        }
        memcpy(st->s[0], sl, sizeof sl); memcpy(st->s[1], sr, sizeof sr);
    }
}

void dcpl_process_s32(dcpl_t *st, const int32_t *in, int32_t *out, size_t frames)
{
    enum { CH = 256 };
    float buf[2 * CH];
    while (frames) {
        size_t n = frames < CH ? frames : CH;
        for (size_t i = 0; i < 2 * n; i++) buf[i] = (float)in[i] * 0x1p-31f;
        dcpl_process_interleaved(st, buf, buf, n);
        for (size_t i = 0; i < 2 * n; i++) {
            float v = buf[i] * 0x1p31f;            /* clamp keeps v < 2^31 */
            out[i] = v >= 2147483520.0f ? INT32_MAX : (int32_t)lrintf(v);
        }
        in += 2 * n; out += 2 * n; frames -= n;
    }
}
