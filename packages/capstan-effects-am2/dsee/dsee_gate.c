/* SPDX-License-Identifier: MIT
 * DSEE Ultimate track rules (see dsee_gate.h). */
#include "dsee_gate.h"
#include <string.h>
#include <strings.h>

static int one_of(const char *s, const char *const *list)
{
	for (; *list; list++)
		if (!strcasecmp(s, *list))
			return 1;
	return 0;
}

int dsee_codec_for(const char *suffix, int source_bits)
{
	static const char *const lossless[] = {"flac", "wav", "wave", "w64", "rf64", "aif", "aiff", "aifc", "caf", "au",
					       "snd", "ape", "wv", "tta", "alac", "dsf", "dff", NULL};
	static const char *const mp3[] = {"mp3", NULL};
	static const char *const aac[] = {"aac", "m4a", "m4b", "mp4", "3gp", NULL};
	static const char *const wma[] = {"wma", "asf", NULL};
	static const char *const atrac3[] = {"at3", NULL};
	static const char *const atracx[] = {"oma", "omg", "aa3", NULL};
	const char *s = suffix ? suffix : "";
	if (one_of(s, lossless))
		return DSEE_CODEC_LOSSLESS;
	if (one_of(s, mp3))
		return DSEE_CODEC_MP3;
	if (one_of(s, aac))
		return DSEE_CODEC_AAC;
	if (one_of(s, wma))
		return DSEE_CODEC_WMA;
	if (one_of(s, atrac3))
		return DSEE_CODEC_ATRAC3;
	if (one_of(s, atracx))
		return DSEE_CODEC_ATRAC_X;
	if (!strcasecmp(s, "ogg") || !strcasecmp(s, "oga"))
		/* Ogg carries Vorbis (decoded to float) or FLAC (decoded to integer samples) */
		return source_bits > 0 ? DSEE_CODEC_LOSSLESS : DSEE_CODEC_VORBIS;
	return DSEE_CODEC_DEFAULT;
}

dsee_gate_result dsee_gate(const dsee_track_info *t, unsigned out_mult, dsee_params *p)
{
	if (t && t->dsd)
		return DSEE_SKIP_DSD;
	if (!t || !t->source_rate || !t->rate)
		return DSEE_SKIP_NO_INFO;
	if (t->source_rate != 44100 && t->source_rate != 48000)
		return DSEE_SKIP_RATE;
	if (t->rate != t->source_rate)
		return DSEE_SKIP_RESAMPLED;
	if (t->source_channels != 2)
		return DSEE_SKIP_CHANNELS;
	if (out_mult != 1 && out_mult != 2 && out_mult != 4)
		out_mult = 4;
	int codec = dsee_codec_for(t->suffix, t->source_bits);
	if (codec == DSEE_CODEC_LOSSLESS && out_mult == 1)
		return DSEE_SKIP_LOSSLESS_1X;
	int br = -1;
	if (codec != DSEE_CODEC_LOSSLESS && codec != DSEE_CODEC_DEFAULT && t->bitrate_kbps > 0 && t->bitrate_kbps <= 1020)
		br = t->bitrate_kbps;
	if (p) {
		p->in_rate = (int)t->rate;
		p->out_rate = (int)(t->rate * out_mult);
		p->codec = codec;
		p->bitrate_kbps = br;
	}
	return DSEE_OK;
}

const char *dsee_gate_reason(dsee_gate_result r)
{
	switch (r) {
	case DSEE_OK: return "ok";
	case DSEE_SKIP_NO_INFO: return "no-track-info";
	case DSEE_SKIP_DSD: return "dsd";
	case DSEE_SKIP_RATE: return "rate";
	case DSEE_SKIP_RESAMPLED: return "resampled";
	case DSEE_SKIP_CHANNELS: return "channels";
	case DSEE_SKIP_LOSSLESS_1X: return "lossless-1x";
	}
	return "?";
}
