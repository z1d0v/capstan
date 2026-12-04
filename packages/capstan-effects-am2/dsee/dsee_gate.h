/* SPDX-License-Identifier: MIT
 * Which tracks DSEE Ultimate processes, and how: the same rules as the player's own firmware.
 *
 *  - only 44.1 kHz and 48 kHz stereo PCM, at any bit depth (24-bit included), and only when MPD hands the
 *    track over at its own rate;
 *  - hi-res PCM (88.2 kHz and up), anything at 32 kHz or below, mono or multichannel, and DSD: never touched;
 *  - lossy tracks are processed at the output multiple chosen (1x, 2x or 4x; 4x is the default, as on the
 *    player); lossless tracks only when upsampling (2x or 4x), as there is nothing to restore at 1x;
 *  - the codec decides the model: MP3, AAC, WMA, Vorbis, ATRAC; any other lossy codec is treated as MP3 at
 *    192 kbps, like the player does; lossless always passes bitrate -1.
 */
#ifndef CAPSTAN_DSEE_GATE_H
#define CAPSTAN_DSEE_GATE_H
#include "dsee.h"

typedef struct {
	unsigned rate;            /* rate of the PCM the DSP host receives */
	unsigned source_rate;     /* the file's own rate (0 if unknown) */
	int source_bits;          /* the file's own sample format: bits, 0 = float or unknown */
	unsigned source_channels; /* 0 if unknown */
	int dsd;                  /* the source is DSD */
	const char *suffix;       /* file extension, any case, without the dot ("" if unknown) */
	int bitrate_kbps;         /* MPD's bitrate for the track, 0 if unknown */
} dsee_track_info;

typedef enum {
	DSEE_OK = 0,
	DSEE_SKIP_NO_INFO,     /* nothing known about the track */
	DSEE_SKIP_DSD,
	DSEE_SKIP_RATE,        /* not 44.1/48 kHz (hi-res, or 32 kHz and below) */
	DSEE_SKIP_RESAMPLED,   /* MPD changed the rate on the way */
	DSEE_SKIP_CHANNELS,    /* not stereo */
	DSEE_SKIP_LOSSLESS_1X, /* lossless at a 1x output: nothing to do */
} dsee_gate_result;

/* Codec class from the file extension and the decoded sample format. */
int dsee_codec_for(const char *suffix, int source_bits);
/* Decide for one track. out_mult: 1, 2 or 4. On DSEE_OK, *p holds the parameters for dsee_inst_new. */
dsee_gate_result dsee_gate(const dsee_track_info *t, unsigned out_mult, dsee_params *p);
const char *dsee_gate_reason(dsee_gate_result r);

#endif
