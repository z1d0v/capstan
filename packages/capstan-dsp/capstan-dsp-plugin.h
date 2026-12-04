/* SPDX-License-Identifier: MIT
 * capstan-dsp plugin ABI, version 1.
 *
 * A plugin is a shared object in /usr/lib/capstan-dsp/ that exports one symbol,
 * CAPSTAN_DSP_ENTRY ("capstan_dsp_plugin_v1"), a function returning a pointer to a static
 * capstan_dsp_plugin. The host fills each slot of its fixed chain
 *     headroom pre-gain (and trim_db) -> eq -> peq -> phase -> color -> normalizer -> crossfeed -> limiter
 * with the highest-priority plugin that provides the slot and accepts the rate.
 *
 * Audio is interleaved stereo float32, nominal full scale +-1.0, processed in place.
 * The host calls process() with at most CAPSTAN_DSP_MAX_FRAMES frames, in blocks that are a
 * multiple of 32 frames except for the last one of a stream.
 *
 * Settings come as a NULL-terminated array of key/value string pairs from the chain config
 * (/var/lib/capstan/dsp/chain.conf); a plugin reads the keys it knows and ignores the rest.
 * create() returns NULL when the plugin can't run at this rate or with these settings; the host
 * then tries the next plugin for the slot, or leaves the slot empty.
 */
#ifndef CAPSTAN_DSP_PLUGIN_H
#define CAPSTAN_DSP_PLUGIN_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#define CAPSTAN_DSP_ABI_VERSION 1u
#define CAPSTAN_DSP_ENTRY "capstan_dsp_plugin_v1"
#define CAPSTAN_DSP_MAX_FRAMES 4096u

typedef struct capstan_dsp_plugin {
	uint32_t abi;               /* CAPSTAN_DSP_ABI_VERSION */
	uint32_t size;              /* sizeof(capstan_dsp_plugin) */
	const char *name;           /* unique, e.g. "eq-rbj" */
	const char *slot;           /* "eq", "peq", "phase", "color", "normalizer", "crossfeed" or "limiter" */
	const char *const *caps;    /* NULL-terminated capability strings, e.g. {"eq", NULL} */
	int priority;               /* higher wins within a slot */
	void *(*create)(unsigned rate, const char *const *kv);
	void (*process)(void *handle, float *interleaved_stereo, unsigned frames);
	void (*destroy)(void *handle);
} capstan_dsp_plugin;

typedef const capstan_dsp_plugin *(*capstan_dsp_entry_fn)(void);

/* Helper for plugins: value for key in a NULL-terminated kv array, or def. */
static inline const char *capstan_dsp_kv(const char *const *kv, const char *key, const char *def)
{
	for (; kv && kv[0] && kv[1]; kv += 2) {
		const char *a = kv[0], *b = key;
		while (*a && *a == *b) { a++; b++; }
		if (!*a && !*b)
			return kv[1];
	}
	return def;
}

/* ---- Source stage ----
 *
 * A source plugin runs first, on the decoded PCM, before the headroom pre-gain and the slots above. Unlike a
 * slot plugin it may change the rate (the host then runs the slots and opens the device at the new rate),
 * it is told which track is playing, and it is told about seeks. It exports CAPSTAN_DSP_SOURCE_ENTRY
 * ("capstan_dsp_source_v1"), a function returning a pointer to a static capstan_dsp_source. The host uses
 * the highest-priority source that is available() and whose create() accepts the stream; one shared
 * object may export both entries.
 *
 * Calls, all from one thread:
 *   create(rate, kv)       once per stream (the host's lifetime), before any audio; NULL = not for this stream
 *   track(h, t)            a track starts (t->new_track = 1) or more is known about it (0); returns the output
 *                          rate from here on. track(h, NULL): the stream ends (then drain())
 *   settings(h, kv)        the chain config changed
 *   drain(h, out, max)     after every track() and settings(): call until it returns 0; the frames are still
 *                          at the output rate in effect before that call.
 *                          Only then may the host switch the device to the new rate.
 *   process(h, in, n, out) n <= CAPSTAN_DSP_MAX_FRAMES input frames; out has room for
 *                          (n + 64) * CAPSTAN_DSP_SOURCE_MAX_RATIO frames; returns the frames written
 *   busy(h)                0 while the plugin passes audio through untouched and without delay: the host
 *                          may then skip process() and keep the bit-perfect path
 *   reset(h)               a seek: drop everything buffered (the next frames are from elsewhere in the track)
 *   status(h, buf, len)    a JSON object describing the current state, for the host's status file
 */
#define CAPSTAN_DSP_SOURCE_ENTRY "capstan_dsp_source_v1"
#define CAPSTAN_DSP_SOURCE_MAX_RATIO 4u

typedef struct capstan_dsp_track {
	uint32_t size;              /* sizeof(capstan_dsp_track) */
	int new_track;              /* 1: a new track starts at this frame; 0: more information on the same one */
	unsigned rate;              /* the rate the host receives */
	unsigned source_rate;       /* the file's own format, as MPD reports it; 0 if unknown */
	int source_bits;            /* 0 = float or unknown */
	unsigned source_channels;   /* 0 = unknown */
	int dsd;                    /* the file is DSD */
	const char *suffix;         /* lower-case file extension without the dot, "" if unknown */
	int bitrate_kbps;           /* MPD's bitrate for the track (an average when it varies), 0 if unknown */
} capstan_dsp_track;

typedef struct capstan_dsp_source {
	uint32_t abi;               /* CAPSTAN_DSP_ABI_VERSION */
	uint32_t size;              /* sizeof(capstan_dsp_source) */
	const char *name;           /* unique, e.g. "dsee-am2" */
	const char *const *caps;    /* NULL-terminated; listed only while available() returns 1 */
	int priority;               /* higher wins */
	int (*available)(void);
	void *(*create)(unsigned rate, const char *const *kv);
	void (*settings)(void *handle, const char *const *kv);
	unsigned (*track)(void *handle, const capstan_dsp_track *t);
	unsigned (*drain)(void *handle, float *interleaved_stereo, unsigned max_frames);
	unsigned (*process)(void *handle, const float *in, unsigned frames, float *out);
	int (*busy)(void *handle);
	void (*reset)(void *handle);
	int (*status)(void *handle, char *json, unsigned len);
	void (*destroy)(void *handle);
} capstan_dsp_source;

typedef const capstan_dsp_source *(*capstan_dsp_source_entry_fn)(void);

#ifdef __cplusplus
}
#endif
#endif
