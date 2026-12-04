/* SPDX-License-Identifier: MIT
 * dcpl.h - DC Phase Linearizer, matching the NW-WM1AM2's own effect sample for sample.
 * dcpl_tables.h holds the player's own coefficients (see NOTICE).
 *
 * Signal flow (per stream sample): 1st-order DC-cut high-pass -> 1st-order low shelf -> same shelf -> clamp.
 * See README.md. */
#ifndef DCPL_H
#define DCPL_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    DCPL_TYPE_OFF = 0,          /* Sony map entry "off": 1 Hz DC cut + flat shelves */
    DCPL_TYPE_A_LOW, DCPL_TYPE_A_NORMAL, DCPL_TYPE_A_HIGH,
    DCPL_TYPE_B_LOW, DCPL_TYPE_B_NORMAL, DCPL_TYPE_B_HIGH,
    DCPL_TYPE_C_LOW, DCPL_TYPE_C_NORMAL, DCPL_TYPE_C_HIGH,
    DCPL_TYPE_COUNT
} dcpl_type;

typedef enum {
    /* Bit-exact with Sony: L0,R0,L1,R1,... run through ONE cascade with shared state
     * (exactly what the player does). Effective corners = 2x table values,
     * effect lands on the Mid (L+R) signal, tiny L<->R leakage. Default. */
    DCPL_MODE_SONY = 0,
    /* Independent per-channel filters, coefficients designed so the L/R (and Mid) response
     * matches what Sony's interleaved filter does to Mid. No crosstalk, Side treated like Mid. */
    DCPL_MODE_INDEPENDENT = 1,
    /* LTI equivalent of what Sony's interleaved filter actually does to the sound:
     * Mid=(L+R)/2 gets the cascade (2x corners), Side=(L-R)/2 passes untouched. */
    DCPL_MODE_MIDSIDE = 2
} dcpl_mode;

typedef struct {
    float c[9];        /* {a1,b0,b1} x 3 stages, Sony order */
    float s[2][4];     /* per lane: x[n-1], y1[n-1], y2[n-1], y3[n-1]; SONY/MIDSIDE use lane 0 only */
    int   mode;
    int   clamp;       /* 1 = clamp output to [-1, 0x1.fffffcp-1] like Sony (default 1) */
    int   rate;
    int   type;
    int   exact;       /* 1 = coefficients came from Sony's table (bit-exact path) */
} dcpl_t;

/* Returns 0 on success, -1 bad args. Any rate is accepted: the 7 Sony rates
 * (32k,44.1k,48k,88.2k,96k,176.4k,192k) use Sony's tables; others use the analytic design. */
int  dcpl_init(dcpl_t *st, int rate, dcpl_type type, dcpl_mode mode);
void dcpl_reset(dcpl_t *st);
/* "off", "type_a_low" ... "type_c_high"; -1 if unknown */
int  dcpl_type_from_string(const char *s);
/* Analytic coefficient design (bilinear), matches Sony tables to <=2.3e-7 per coefficient.
 * hpf_hz: DC-cut corner; shelf_zero_hz: shelf zero (pole = zero * 10^(-shelf_db/20)), 0 = flat. */
void dcpl_design(float c[9], double fs, double hpf_hz, double shelf_zero_hz, double shelf_db);

/* In-place or out-of-place, stereo, float in [-1,1). */
void dcpl_process_interleaved(dcpl_t *st, const float *in, float *out, size_t frames);
void dcpl_process_planar(dcpl_t *st, const float *inL, const float *inR,
                         float *outL, float *outR, size_t frames);
/* Convenience for ALSA S32_LE / S24_LE-in-32 interleaved stereo (full-scale = 2^31). */
void dcpl_process_s32(dcpl_t *st, const int32_t *in, int32_t *out, size_t frames);

#ifdef __cplusplus
}
#endif
#endif
