/* SPDX-License-Identifier: MIT
 * Vinyl: a turntable colour stage driven by the player's own Vinyl Processor settings file (vinylcoeff.csv,
 * read at run time from the user's firmware copy; it is never shipped). Capstan's own processing: the file's
 * filter banks are designed with the RBJ cookbook formulas (the player's filter-type codes), mixed as below.
 *
 *   out = cartridge( dry * original_input_gain
 *                    + vib:     delay(dry, vinyl_vib_delay) -> vib bank -> * vinyl_vib_gain
 *                    + arm:     dry -> band-pass resonators at the arm a/b/m frequencies -> * their gains
 *                    + scratch: a click train per active signal generator -> scratch bank -> * scratch gain
 *                    + surface: 31-bit LFSR noise * mls gain -> surface bank -> * surface a gain )
 *         * final_gain
 *
 * The mixing topology and the generator waveforms are Capstan's interpretation (the player's exact
 * generators are not reproduced); every level comes from the file. */
#ifndef CAPSTAN_VINYL_H
#define CAPSTAN_VINYL_H
#include <stddef.h>

#define VINYL_TYPES 20
#define VINYL_DEFAULT_FILE "/var/lib/capstan/vendor/vinyl/vinylcoeff.csv"
#define VINYL_SHA256 "3817b64c64c71c7e356b4fcdf9f988a1875ddcb898cd2f7e2704b3b10fe851c6"
#define VINYL_MAX_SECT 16

typedef struct { int type, order, fc[2]; double gain[2], q[2], raw[5][2]; } vinyl_sect_param;

typedef struct {
	int vib_on, arm_on, scratch_on, surface_on, cart_on;
	unsigned vib_delay_us;
	vinyl_sect_param vib[10], scratch[10], surface[VINYL_MAX_SECT], cart[10];
	int n_surface;
	double vib_gain[2];
	double arm_freq[3], arm_gain[3];
	int sg_wave[10], sg_invert[10];
	double sg_freq[10], sg_gain[10][2], sg_phase[10][2], scratch_gain[2];
	double mls_gain[2], surf_a_gain[2];
	double cart_pre[2], cart_post[2], orig_gain[2], final_gain[2];
} vinyl_params;

/* Parse one type (0..19) from the CSV text. Returns 0, or -1 with a message in err. */
int vinyl_parse(const char *csv, size_t len, int type, vinyl_params *out, char *err, size_t errlen);
/* Read path (NULL: CAPSTAN_VINYL_FILE or VINYL_DEFAULT_FILE), check its sha256 (skipped when
 * CAPSTAN_VINYL_ANY_FILE=1, for tests with synthetic files) and parse type. */
int vinyl_load(const char *path, int type, vinyl_params *out, char *err, size_t errlen);

typedef struct { double b0, b1, b2, a1, a2, z1[2], z2[2]; int on; } vinyl_bq;  /* y = b0x+b1x1+b2x2-a1y1-a2y2 */

typedef struct vinyl_state {
	vinyl_params p;
	unsigned rate;
	vinyl_bq vib[10][2], scratch[10][2], surface[VINYL_MAX_SECT][2], cart[10][2], arm[3];
	float *dline; unsigned dlen, dpos;   /* stereo interleaved delay line */
	unsigned lfsr[2];
	double sg_pos[10][2], sg_inc[10];
	unsigned click_len; double *click;
	double ga[2][8];                     /* linear gains */
} vinyl_state;

/* NULL on failure (bad rate). */
vinyl_state *vinyl_new(const vinyl_params *p, unsigned rate);
void vinyl_process(vinyl_state *s, float *interleaved, unsigned frames);
void vinyl_free(vinyl_state *s);
#endif
