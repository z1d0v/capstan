/* SPDX-License-Identifier: MIT
 * DSEE Ultimate through the vendor library's C interface (see dsee.h). */
#define _GNU_SOURCE
#include "dsee.h"
#include "sha256.h"
#include "vendorlib.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define STATE_BYTES 1299144u
#define SCRATCH_BYTES 196608u
#define DRX_STATE_BYTES 0x120000u
#define DRX_SCRATCH_BYTES 0x10000u
#define DRX_COEF_BYTES 0x68250u
#define DRX_PRM_BYTES (16u + DRX_COEF_BYTES)
#define MAX_FILE (16u << 20)

/* The library's I/O block: planar channel pointers and block metadata, both directions. */
typedef struct {
	uint64_t reserved0;
	float *in[24];
	float *out[24];
	int32_t in_channels;
	int32_t in_frames;
	int32_t reserved1[3];
	int32_t in_flags[2];
	int32_t in_rate;
	int32_t reserved2[24];
	int32_t out_channels;
	int32_t out_frames;
	int32_t reserved3[5];
	int32_t out_rate;
	uint8_t reserved4[216];
} dsee_io;
_Static_assert(sizeof(dsee_io) == 768, "dsee_io layout");

/* The parameter block: this header followed by the model file. */
typedef struct {
	int32_t version;
	int32_t channels;
	int32_t in_rate;
	int32_t out_rate;
	int32_t codec;
	int32_t codec_rate;
	int32_t vbr;
	int32_t bitrate_kbps;
	int32_t cfg0, cfg1, cfg2;
	int32_t reserved0;
	int32_t cfg3, cfg4;
	int32_t reserved1[4];
} dsee_param_header;
_Static_assert(sizeof(dsee_param_header) == 72, "dsee_param_header layout");

typedef int (*init_fn)(void *h, void *state, size_t state_bytes, void *scratch, size_t scratch_bytes);
typedef int (*setparam_fn)(void *h, const void *prm, size_t bytes, int apply);
typedef int (*execute_fn)(void *h, void *io);
typedef int (*delay_fn)(void *h);

struct dsee_lib {
	vendorlib *vl;
	init_fn init;
	setparam_fn setparam;
	execute_fn execute;
	delay_fn delay;
	/* Optional dynamic-range restoration stage (DPF DRX, ahead of DSX). */
	init_fn drx_init;
	setparam_fn drx_setparam;
	execute_fn drx_execute;
	delay_fn drx_delay;
	uint8_t *drx_coef;
	size_t drx_coef_len;
	uint8_t *model;
	size_t model_len;
	int32_t cfg[5];
	vendorlib_tls tls;
	int warmed_up;
};

struct dsee_inst {
	dsee_lib *lib;
	dsee_params p;
	void *handle[2];
	uint8_t *state, *scratch, *prm;
	size_t prm_len;
	int drx_active;
	void *drx_handle[2];
	uint8_t *drx_state, *drx_scratch, *drx_prm;
	float *drx_l, *drx_r;
	unsigned ratio, delay;
	dsee_io io;
};

static uint8_t *slurp(const char *dir, const char *name, size_t *len, char *err, size_t errlen)
{
	char path[1024];
	snprintf(path, sizeof path, "%s/%s", dir, name);
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	struct stat st;
	if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0 || (uint64_t)st.st_size > MAX_FILE) {
		snprintf(err, errlen, "%s: %s", path, fd < 0 ? strerror(errno) : "not a regular file of a sane size");
		if (fd >= 0)
			close(fd);
		return NULL;
	}
	uint8_t *b = malloc((size_t)st.st_size);
	size_t got = 0;
	while (b && got < (size_t)st.st_size) {
		ssize_t n = read(fd, b + got, (size_t)st.st_size - got);
		if (n <= 0)
			break;
		got += (size_t)n;
	}
	close(fd);
	if (!b || got != (size_t)st.st_size) {
		snprintf(err, errlen, "%s: read error", path);
		free(b);
		return NULL;
	}
	*len = got;
	return b;
}

static uint8_t *load_verified(const char *dir, const char *name, const char *sha, size_t *len, char *err, size_t errlen)
{
	uint8_t *b = slurp(dir, name, len, err, errlen);
	if (!b)
		return NULL;
	char hex[65];
	capstan_sha256_hex(b, *len, hex);
	if (strcmp(hex, sha)) {
		snprintf(err, errlen, "%s/%s: sha256 %s does not match the supported firmware's file", dir, name, hex);
		free(b);
		return NULL;
	}
	return b;
}

int dsee_check_files(const char *dir, char *err, size_t errlen)
{
	static const char *const names[3] = {DSEE_LIB_FILE, DSEE_MODEL_FILE, DSEE_CONFIG_FILE};
	static const char *const sums[3] = {DSEE_LIB_SHA256, DSEE_MODEL_SHA256, DSEE_CONFIG_SHA256};
	for (int i = 0; i < 3; i++) {
		size_t n;
		uint8_t *b = load_verified(dir, names[i], sums[i], &n, err, errlen);
		if (!b)
			return -1;
		free(b);
	}
	return 0;
}

dsee_lib *dsee_lib_open(const char *dir, char *err, size_t errlen)
{
	size_t nlib = 0, ncfg = 0;
	dsee_lib *lib = calloc(1, sizeof *lib);
	uint8_t *so = NULL, *cfg = NULL;
	if (!lib) {
		snprintf(err, errlen, "out of memory");
		return NULL;
	}
	if (!(so = load_verified(dir, DSEE_LIB_FILE, DSEE_LIB_SHA256, &nlib, err, errlen))
	    || !(lib->model = load_verified(dir, DSEE_MODEL_FILE, DSEE_MODEL_SHA256, &lib->model_len, err, errlen))
	    || !(cfg = load_verified(dir, DSEE_CONFIG_FILE, DSEE_CONFIG_SHA256, &ncfg, err, errlen)))
		goto fail;
	if (ncfg != sizeof lib->cfg) {
		snprintf(err, errlen, "%s: unexpected size", DSEE_CONFIG_FILE);
		goto fail;
	}
	memcpy(lib->cfg, cfg, sizeof lib->cfg);
	if (!(lib->vl = vendorlib_open(so, nlib, err, errlen)))
		goto fail;
	lib->init = (init_fn)vendorlib_sym(lib->vl, "EffectInitDPFDSX");
	lib->setparam = (setparam_fn)vendorlib_sym(lib->vl, "EffectSetParamDPFDSX");
	lib->execute = (execute_fn)vendorlib_sym(lib->vl, "EffectExecuteDPFDSX");
	lib->delay = (delay_fn)vendorlib_sym(lib->vl, "EffectGetDelaySizeDPFDSX");
	if (!lib->init || !lib->setparam || !lib->execute || !lib->delay) {
		snprintf(err, errlen, "%s: entry points missing", DSEE_LIB_FILE);
		goto fail;
	}
	/* Optional DRX stage: only enabled when user-supplied Drangepara.bin (0x68250 B)
	 * sits next to the DSEE model and the vendor library exports the DRX entry points. */
	lib->drx_init = (init_fn)vendorlib_sym(lib->vl, "EffectInitDPFDRX");
	lib->drx_setparam = (setparam_fn)vendorlib_sym(lib->vl, "EffectSetParamDPFDRX");
	lib->drx_execute = (execute_fn)vendorlib_sym(lib->vl, "EffectExecuteDPFDRX");
	lib->drx_delay = (delay_fn)vendorlib_sym(lib->vl, "EffectGetDelaySizeDPFDRX");
	if (lib->drx_init && lib->drx_setparam && lib->drx_execute) {
		char drx_err[256];
		size_t drx_len = 0;
		uint8_t *drx = slurp(dir, DSEE_DRX_FILE, &drx_len, drx_err, sizeof drx_err);
		if (drx && drx_len == DRX_COEF_BYTES) {
			lib->drx_coef = drx;
			lib->drx_coef_len = drx_len;
		} else {
			free(drx);
		}
	}
	vendorlib_tls_init(&lib->tls);
	free(so);
	free(cfg);
	return lib;
fail:
	free(so);
	free(cfg);
	dsee_lib_close(lib);
	return NULL;
}

void dsee_lib_close(dsee_lib *lib)
{
	if (!lib)
		return;
	vendorlib_close(lib->vl);
	free(lib->drx_coef);
	free(lib->model);
	free(lib);
}

static int drx_codec_code(int dsx_codec)
{
	switch (dsx_codec) {
	case DSEE_CODEC_AAC:
		return 2;
	case DSEE_CODEC_MP3:
		return 3;
	default:
		return 0; /* lossless / default */
	}
}

static int start(dsee_inst *d)
{
	dsee_lib *L = d->lib;
	memset(d->handle, 0, sizeof d->handle);
	memset(d->state, 0, STATE_BYTES);
	memset(d->scratch, 0, SCRATCH_BYTES);
	if (VENDORLIB_CALL(&L->tls, L->init(d->handle, d->state, STATE_BYTES, d->scratch, SCRATCH_BYTES)))
		return -1;
	if (VENDORLIB_CALL(&L->tls, L->setparam(d->handle, d->prm, d->prm_len, 1)))
		return -1;
	int dl = VENDORLIB_CALL(&L->tls, L->delay(d->handle));
	d->delay = dl > 0 ? (unsigned)dl : 0;

	d->drx_active = 0;
	if (L->drx_coef && d->drx_state && d->drx_scratch && d->drx_prm) {
		memset(d->drx_handle, 0, sizeof d->drx_handle);
		memset(d->drx_state, 0, DRX_STATE_BYTES);
		memset(d->drx_scratch, 0, DRX_SCRATCH_BYTES);
		if (!VENDORLIB_CALL(&L->tls, L->drx_init(d->drx_handle, d->drx_state, DRX_STATE_BYTES,
							 d->drx_scratch, DRX_SCRATCH_BYTES))
		    && !VENDORLIB_CALL(&L->tls, L->drx_setparam(d->drx_handle, d->drx_prm, DRX_PRM_BYTES, 1))) {
			d->drx_active = 1;
			if (L->drx_delay) {
				int ddl = VENDORLIB_CALL(&L->tls, L->drx_delay(d->drx_handle));
				if (ddl > 0)
					d->delay += (unsigned)ddl * d->ratio;
			}
		}
	}
	return 0;
}

/* Best-effort page lock and first-touch warmup so libIzmEffectProcessor's code
 * and weight pages are resident before live audio arrives (prevents ~300 ms
 * first-block page-fault dropouts). Always resets state via start(d) afterwards
 * so real playback starts bit-exact clean. */
static void warmup_once(dsee_inst *d)
{
	if (d->lib->warmed_up)
		return;
	d->lib->warmed_up = 1;
	(void)mlock(d->state, STATE_BYTES);
	(void)mlock(d->scratch, SCRATCH_BYTES);
	(void)mlock(d->prm, d->prm_len);
	if (d->drx_active) {
		(void)mlock(d->drx_state, DRX_STATE_BYTES);
		(void)mlock(d->drx_scratch, DRX_SCRATCH_BYTES);
		(void)mlock(d->drx_prm, DRX_PRM_BYTES);
	}
	float *in_l = calloc(DSEE_MAX_CHUNK, sizeof(float));
	float *in_r = calloc(DSEE_MAX_CHUNK, sizeof(float));
	float *out_l = calloc(DSEE_MAX_CHUNK * d->ratio, sizeof(float));
	float *out_r = calloc(DSEE_MAX_CHUNK * d->ratio, sizeof(float));
	if (in_l && in_r && out_l && out_r) {
		uint32_t seed = 12345u;
		for (int pass = 0; pass < 6; pass++) {
			float amp = pass < 4 ? (1.0f / 40000.0f) : 0.0f;
			for (unsigned i = 0; i < DSEE_MAX_CHUNK; i++) {
				seed = seed * 1664525u + 1013904223u;
				float s = ((int32_t)((seed >> 8) % 20000u) - 10000) * amp;
				in_l[i] = in_r[i] = s;
			}
			(void)dsee_inst_run(d, in_l, in_r, DSEE_MAX_CHUNK, out_l, out_r);
		}
		(void)start(d);
	}
	free(in_l);
	free(in_r);
	free(out_l);
	free(out_r);
}

dsee_inst *dsee_inst_new(dsee_lib *lib, const dsee_params *p)
{
	if (!lib || !p || p->in_rate <= 0 || p->out_rate % p->in_rate)
		return NULL;
	int ratio = p->out_rate / p->in_rate;
	if (ratio != 1 && ratio != 2 && ratio != 4)
		return NULL;
	dsee_inst *d = calloc(1, sizeof *d);
	if (!d)
		return NULL;
	d->lib = lib;
	d->p = *p;
	d->ratio = (unsigned)ratio;
	d->state = aligned_alloc(64, STATE_BYTES);
	d->scratch = aligned_alloc(64, SCRATCH_BYTES);
	d->prm_len = sizeof(dsee_param_header) + lib->model_len;
	d->prm = malloc(d->prm_len);
	if (!d->state || !d->scratch || !d->prm) {
		dsee_inst_free(d);
		return NULL;
	}
	if (lib->drx_coef) {
		d->drx_state = aligned_alloc(64, DRX_STATE_BYTES);
		d->drx_scratch = aligned_alloc(64, DRX_SCRATCH_BYTES);
		d->drx_prm = calloc(1, DRX_PRM_BYTES);
		d->drx_l = calloc(DSEE_MAX_CHUNK, sizeof(float));
		d->drx_r = calloc(DSEE_MAX_CHUNK, sizeof(float));
		if (d->drx_state && d->drx_scratch && d->drx_prm && d->drx_l && d->drx_r) {
			int32_t hdr[4] = {
				p->in_rate,
				drx_codec_code(p->codec),
				p->bitrate_kbps > 0 ? p->bitrate_kbps * 1000 : 256000,
				16,
			};
			memcpy(d->drx_prm, hdr, sizeof hdr);
			memcpy(d->drx_prm + sizeof hdr, lib->drx_coef, DRX_COEF_BYTES);
		}
	}
	dsee_param_header h = {
		.version = 3, .channels = 2, .in_rate = p->in_rate, .out_rate = p->out_rate,
		.codec = p->codec, .codec_rate = p->codec < 0 ? -1 : p->in_rate, .vbr = 0,
		.bitrate_kbps = p->bitrate_kbps,
		.cfg0 = lib->cfg[0], .cfg1 = lib->cfg[1], .cfg2 = lib->cfg[2], .cfg3 = lib->cfg[3], .cfg4 = lib->cfg[4],
	};
	memcpy(d->prm, &h, sizeof h);
	memcpy(d->prm + sizeof h, lib->model, lib->model_len);
	if (start(d)) {
		dsee_inst_free(d);
		return NULL;
	}
	warmup_once(d);
	return d;
}

int dsee_inst_reset(dsee_inst *d)
{
	return start(d);
}

unsigned dsee_inst_delay(const dsee_inst *d) { return d->delay; }
unsigned dsee_inst_ratio(const dsee_inst *d) { return d->ratio; }
int dsee_inst_has_drx(const dsee_inst *d) { return d ? d->drx_active : 0; }

int dsee_inst_run(dsee_inst *d, const float *in_l, const float *in_r, unsigned frames, float *out_l, float *out_r)
{
	if (!frames || frames % DSEE_BLOCK || frames > DSEE_MAX_CHUNK)
		return -1;
	const float *dsx_l = in_l, *dsx_r = in_r;
	if (d->drx_active && frames == DSEE_MAX_CHUNK && d->drx_l && d->drx_r) {
		dsee_io *dio = &d->io;
		memset(dio, 0, sizeof *dio);
		dio->in[0] = (float *)in_l;
		dio->in[1] = (float *)in_r;
		dio->out[0] = d->drx_l;
		dio->out[1] = d->drx_r;
		dio->in_channels = 2;
		dio->in_frames = (int32_t)frames;
		dio->in_flags[0] = dio->in_flags[1] = 1;
		dio->in_rate = d->p.in_rate;
		if (!VENDORLIB_CALL(&d->lib->tls, d->lib->drx_execute(d->drx_handle, dio))) {
			dsx_l = d->drx_l;
			dsx_r = d->drx_r;
		} else {
			d->drx_active = 0;
		}
	}
	dsee_io *io = &d->io;
	memset(io, 0, sizeof *io);
	io->in[0] = (float *)dsx_l;
	io->in[1] = (float *)dsx_r;
	io->out[0] = out_l;
	io->out[1] = out_r;
	io->in_channels = 2;
	io->in_frames = (int32_t)frames;
	io->in_flags[0] = io->in_flags[1] = 1;
	io->in_rate = d->p.in_rate;
	if (VENDORLIB_CALL(&d->lib->tls, d->lib->execute(d->handle, io)))
		return -1;
	if (io->out_frames == 0)
		return 0;
	if ((unsigned)io->out_frames != frames * d->ratio)
		return -1;
	return io->out_frames;
}

void dsee_inst_free(dsee_inst *d)
{
	if (!d)
		return;
	free(d->drx_l);
	free(d->drx_r);
	free(d->drx_prm);
	free(d->drx_scratch);
	free(d->drx_state);
	free(d->state);
	free(d->scratch);
	free(d->prm);
	free(d);
}
