/* SPDX-License-Identifier: MIT
 * DSEE Ultimate: drives the player's own DSEE library (supplied by the user from their own firmware, never
 * shipped) through vendorlib. One dsee_inst is one running effect for one stereo stream. */
#ifndef CAPSTAN_DSEE_H
#define CAPSTAN_DSEE_H
#include <stddef.h>
#include <stdint.h>

#define DSEE_DEFAULT_DIR "/var/lib/capstan/vendor/dsee"
#define DSEE_LIB_FILE "libIzmEffectProcessor.so"
#define DSEE_MODEL_FILE "DseeAi_ICX1293.bin"
#define DSEE_CONFIG_FILE "DseeAi_ICX1293.dcfg"
#define DSEE_DRX_FILE "Drangepara.bin"  /* optional dynamic-range stage (DPF DRX), user-supplied */
/* sha256 of the three files from firmware 1.09.00 (NW-WM1AM2 and NW-WM1ZM2); nothing else is ever loaded.
 * (The test suite builds a separate copy with its own stand-in library and hashes.) */
#ifndef DSEE_LIB_SHA256
#define DSEE_LIB_SHA256 "e3687b34eb7e5b7dcfe70387a8b02f0fdcb483b6d5cad71b6be6716c434b70f8"
#define DSEE_MODEL_SHA256 "dfc87d4b071c8b6a295690daefc2df889e827c393ae0411d54bcd14d5d3956f4"
#define DSEE_CONFIG_SHA256 "ab7841e844f83d9a7dc5dc63c757b8d3d4a43940a20bf061e39a4b3d73cce4f7"
#endif

#define DSEE_BLOCK 64u          /* the library takes input in multiples of this many frames */
#define DSEE_MAX_CHUNK 1024u    /* frames per call into the library (input side) */

/* Codec numbers the library expects */
enum {
	DSEE_CODEC_DEFAULT = -1,  /* unknown: the library treats it as MP3 at 192 kbps */
	DSEE_CODEC_ATRAC3 = 0,
	DSEE_CODEC_ATRAC_X = 1,
	DSEE_CODEC_MP3 = 2,
	DSEE_CODEC_AAC = 3,
	DSEE_CODEC_WMA = 4,
	DSEE_CODEC_VORBIS = 11,
	DSEE_CODEC_LOSSLESS = 16,
};

typedef struct {
	int in_rate, out_rate;  /* out_rate is 1, 2 or 4 times in_rate */
	int codec;              /* DSEE_CODEC_* */
	int bitrate_kbps;       /* -1: unknown (lossy) or lossless */
} dsee_params;

typedef struct dsee_lib dsee_lib;
typedef struct dsee_inst dsee_inst;

/* 0 if the three files in dir are present and match the hashes above, else -1 (message in err). */
int dsee_check_files(const char *dir, char *err, size_t errlen);
/* Load and verify the files (the bytes that are hashed are the bytes that are used). */
dsee_lib *dsee_lib_open(const char *dir, char *err, size_t errlen);
void dsee_lib_close(dsee_lib *lib);

/* NULL if the library refuses the parameters. */
dsee_inst *dsee_inst_new(dsee_lib *lib, const dsee_params *p);
/* Back to the state right after dsee_inst_new (e.g. after a seek). 0 on success. */
int dsee_inst_reset(dsee_inst *d);
/* Latency in output frames. */
unsigned dsee_inst_delay(const dsee_inst *d);
unsigned dsee_inst_ratio(const dsee_inst *d);
/* Non-zero if the optional dynamic-range stage (DPF DRX) is active on this instance. */
int dsee_inst_has_drx(const dsee_inst *d);
/* Planar float32 in (frames: a multiple of DSEE_BLOCK, at most DSEE_MAX_CHUNK) -> out (frames * ratio).
 * Returns the number of output frames: frames * ratio when processing, 0 when the library bypasses
 * (it then produces nothing and the caller passes the input through), -1 on error. */
int dsee_inst_run(dsee_inst *d, const float *in_l, const float *in_r, unsigned frames, float *out_l, float *out_r);
void dsee_inst_free(dsee_inst *d);

#endif
