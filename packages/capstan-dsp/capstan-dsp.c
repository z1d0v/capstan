/* SPDX-License-Identifier: MIT
 * capstan-dsp - the DSP host behind MPD's "dsp" output.
 *
 * MPD's pipe output starts it with interleaved stereo S32 (or F32) on stdin and the stream's rate in
 * CAPSTAN_PIPE_RATE / CAPSTAN_PIPE_FORMAT (capstan-mpd's 0003 patch). MPD restarts the command whenever
 * the audio format changes, so every rate change reopens the ALSA device at the new rate.
 *
 * Chain, in this order: source stage (optional, may change the rate) -> headroom pre-gain (minus the
 * largest EQ boost, plus the sound signature's fixed trim_db) -> eq -> phase -> color -> normalizer -> limiter (-1 dBFS). Each effect slot is filled by the highest-priority plugin in the plugin directory
 * that accepts the rate (see capstan-dsp-plugin.h). With no effect enabled nothing is touched: S32 input
 * goes to the device bit for bit. SIGHUP re-reads the chain config between blocks.
 * The final limiter runs whenever any effect is on, the source stage included: while the source stage is
 * busy and no slot is on, its output still goes through the limiter alone (and the limiter's look-ahead
 * tail is handed out when that stops). Tracks the source stage leaves alone stay bit-perfect.
 * dsd_gain_db (0..6, 0 = off) is a linear gain applied only while the current track is DSD (MPD Format or
 * a .dsf/.dff/.dsdiff path), even after the bitperfect output has converted it to PCM. The limiter runs
 * with it. PCM is not touched. CAPSTAN_DSP_DSD=1 forces the gain on (tests).
 *
 * Source stage: the plugin is told which track is playing. With capstan-mpd's 0004 patch MPD passes a
 * control pipe (CAPSTAN_PIPE_CTL_FD) carrying "tag <byte offset>" where a song's first chunk starts and
 * "cancel <byte offset>" on a seek; at a tag the host asks MPD (status + currentsong) for the song's format,
 * bitrate and file name. Without the control pipe it polls MPD about once a second instead. When the
 * source stage changes the output rate the host drains it and reopens the device at the new rate.
 * The current state goes to $XDG_RUNTIME_DIR/capstan-dsp/status.json (or CAPSTAN_DSP_STATUS).
 *
 * A caller other than MPD (capstan-stream) describes its one track itself: CAPSTAN_DSP_TRACK in MPD's
 * "audio" form ("44100:16:2", "48000:f:2"), CAPSTAN_DSP_TRACK_SUFFIX ("flac", "m4a", ...) and
 * CAPSTAN_DSP_TRACK_KBPS. MPD is then never asked, so MPD's own (paused) song can't decide anything.
 * CAPSTAN_DSP_SET ("key=value;key=value") sets chain keys over the chain config, e.g. "dsee=on".
 *
 * A pipe rate above the DAC's maximum (DSD128/256 converted by MPD's dsd2pcm: 705.6/1411.2 kHz; the
 * CXD3778GF stops at 384 kHz) is halved by halfband FIR stages first, so DSD reaches the chain and the
 * device at 352.8 kHz. CAPSTAN_DSP_MAX_RATE overrides the device's maximum (tests, --stdout).
 *
 *   capstan-dsp [--rate N] [--format 32|f] [--device PCM] [--config FILE] [--plugin-dir DIR] [--stdout]
 *   capstan-dsp --list-plugins [--plugin-dir DIR]     JSON: plugins and capability strings
 */
#define _GNU_SOURCE
#include "capstan-dsp-plugin.h"
#include <alsa/asoundlib.h>
#include <arpa/inet.h>
#include <ctype.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <sched.h>
#include <sys/mman.h>
#include <fcntl.h>
#include <locale.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

#define DEFAULT_DEVICE "hw:imxaudiocxd3778,0"
#define DEFAULT_CONFIG "/var/lib/capstan/dsp/chain.conf"
#define DEFAULT_PLUGIN_DIR "/usr/lib/capstan-dsp"
#define BLOCK 1024u            /* frames; a multiple of 32, as the plugin ABI promises */
#define MAX_PLUGINS 32
#define MAX_KV 64
#define LIMITER_FALLBACK 0.8912509381337456  /* -1 dBFS, if the limiter plugin is missing */

static const char *const SLOTS[] = {"eq", "peq", "phase", "color", "normalizer", "crossfeed", "limiter"};
#define NSLOTS 7
#define SLOT_PEQ 1
#define SLOT_LIMITER 6  /* the last slot; the others are effects */

typedef struct { const capstan_dsp_plugin *p; char file[256]; } loaded;
static loaded plugins[MAX_PLUGINS];
static int nplugins;

#define MAX_SOURCES 8
typedef struct { const capstan_dsp_source *p; char file[256]; } loaded_source;
static loaded_source sources[MAX_SOURCES];
static int nsources;

static volatile sig_atomic_t reload, stop;
static void on_hup(int s) { (void)s; reload = 1; }
static void on_term(int s) { (void)s; stop = 1; }

static void logmsg(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	fputs("capstan-dsp: ", stderr);
	vfprintf(stderr, fmt, ap);
	fputc('\n', stderr);
	va_end(ap);
}

static void load_plugins(const char *dir)
{
	DIR *d = opendir(dir);
	struct dirent *e;
	if (!d)
		return;
	while ((e = readdir(d)) && nplugins < MAX_PLUGINS) {
		size_t n = strlen(e->d_name);
		if (n < 4 || strcmp(e->d_name + n - 3, ".so"))
			continue;
		char path[512];
		snprintf(path, sizeof path, "%s/%s", dir, e->d_name);
		void *h = dlopen(path, RTLD_NOW | RTLD_LOCAL);
		if (!h) {
			logmsg("skip %s: %s", path, dlerror());
			continue;
		}
		capstan_dsp_source_entry_fn sfn = (capstan_dsp_source_entry_fn)dlsym(h, CAPSTAN_DSP_SOURCE_ENTRY);
		const capstan_dsp_source *sp = sfn ? sfn() : NULL;
		int src_ok = sp && sp->abi == CAPSTAN_DSP_ABI_VERSION && sp->size >= sizeof(capstan_dsp_source) && sp->name
			     && sp->available && sp->create && sp->settings && sp->track && sp->drain && sp->process
			     && sp->busy && sp->reset && sp->status && sp->destroy;
		if (src_ok && nsources < MAX_SOURCES) {
			sources[nsources].p = sp;
			snprintf(sources[nsources].file, sizeof sources[nsources].file, "%s", e->d_name);
			nsources++;
		}
		capstan_dsp_entry_fn fn = (capstan_dsp_entry_fn)dlsym(h, CAPSTAN_DSP_ENTRY);
		const capstan_dsp_plugin *p = fn ? fn() : NULL;
		int ok = p && p->abi == CAPSTAN_DSP_ABI_VERSION && p->size >= sizeof(capstan_dsp_plugin) && p->name && p->slot
			 && p->create && p->process && p->destroy;
		int slot_ok = 0;
		for (int s = 0; ok && s < NSLOTS; s++)
			slot_ok |= !strcmp(p->slot, SLOTS[s]);
		if (!ok || !slot_ok) {
			if (!src_ok) {
				logmsg("skip %s: not a capstan-dsp ABI %u plugin", path, CAPSTAN_DSP_ABI_VERSION);
				dlclose(h);
			}
			continue;
		}
		plugins[nplugins].p = p;
		snprintf(plugins[nplugins].file, sizeof plugins[nplugins].file, "%s", e->d_name);
		nplugins++;
	}
	closedir(d);
	/* highest priority first, then by name, so the choice doesn't depend on readdir order */
	for (int i = 1; i < nplugins; i++)
		for (int j = i; j > 0; j--) {
			const capstan_dsp_plugin *a = plugins[j - 1].p, *b = plugins[j].p;
			if (a->priority > b->priority || (a->priority == b->priority && strcmp(a->name, b->name) <= 0))
				break;
			loaded t = plugins[j]; plugins[j] = plugins[j - 1]; plugins[j - 1] = t;
		}
	for (int i = 1; i < nsources; i++)
		for (int j = i; j > 0; j--) {
			const capstan_dsp_source *a = sources[j - 1].p, *b = sources[j].p;
			if (a->priority > b->priority || (a->priority == b->priority && strcmp(a->name, b->name) <= 0))
				break;
			loaded_source t = sources[j]; sources[j] = sources[j - 1]; sources[j - 1] = t;
		}
}

static void json_str(const char *s)
{
	putchar('"');
	for (; *s; s++)
		if (*s == '"' || *s == '\\') printf("\\%c", *s);
		else if ((unsigned char)*s >= 0x20) putchar(*s);
	putchar('"');
}

static void list_caps(const char *const *pc, const char **caps, int *ncaps, int max)
{
	printf(", \"caps\": [");
	for (int k = 0; pc && pc[k]; k++) {
		printf("%s", k ? ", " : "");
		json_str(pc[k]);
		int seen = 0;
		for (int c = 0; c < *ncaps; c++)
			seen |= !strcmp(caps[c], pc[k]);
		if (!seen && *ncaps < max)
			caps[(*ncaps)++] = pc[k];
	}
	printf("]}");
}

static int list_plugins(void)
{
	const char *caps[(MAX_PLUGINS + MAX_SOURCES) * 8];
	int ncaps = 0, max = (int)(sizeof caps / sizeof *caps);
	printf("{\"abi\": %u, \"plugins\": [", CAPSTAN_DSP_ABI_VERSION);
	for (int i = 0; i < nplugins; i++) {
		const capstan_dsp_plugin *p = plugins[i].p;
		printf("%s{\"name\": ", i ? ", " : "");
		json_str(p->name);
		printf(", \"slot\": ");
		json_str(p->slot);
		printf(", \"priority\": %d, \"file\": ", p->priority);
		json_str(plugins[i].file);
		list_caps(p->caps, caps, &ncaps, max);
	}
	for (int i = 0; i < nsources; i++) {  /* a source's caps count only while its files are in place */
		const capstan_dsp_source *p = sources[i].p;
		int avail = p->available() == 1;
		printf("%s{\"name\": ", i || nplugins ? ", " : "");
		json_str(p->name);
		printf(", \"slot\": \"source\", \"priority\": %d, \"available\": %s, \"file\": ", p->priority,
		       avail ? "true" : "false");
		json_str(sources[i].file);
		static const char *const none[] = {NULL};
		list_caps(avail ? p->caps : none, caps, &ncaps, max);
	}
	for (int i = 1; i < ncaps; i++)
		for (int j = i; j > 0 && strcmp(caps[j - 1], caps[j]) > 0; j--) {
			const char *t = caps[j]; caps[j] = caps[j - 1]; caps[j - 1] = t;
		}
	printf("], \"capabilities\": [");
	for (int c = 0; c < ncaps; c++) {
		printf("%s", c ? ", " : "");
		json_str(caps[c]);
	}
	printf("]}\n");
	return 0;
}

/* ---- chain config: key=value lines ---- */
static char kvbuf[8192];
static const char *kv[2 * MAX_KV + 1];

/* one "key=value" into kv; 0 = no room */
static int kv_add(const char *s, size_t ls, const char *v, size_t lv, size_t *n, int *k)
{
	if (*k >= 2 * MAX_KV || *n + ls + lv + 2 > sizeof kvbuf)
		return 0;
	char *a = kvbuf + *n;
	memcpy(a, s, ls); a[ls] = 0; *n += ls + 1;
	char *b = kvbuf + *n;
	memcpy(b, v, lv); b[lv] = 0; *n += lv + 1;
	kv[(*k)++] = a;
	kv[(*k)++] = b;
	return 1;
}

/* CAPSTAN_DSP_SET: "key=value" pairs split by ';' or newlines, from a caller that is not MPD (capstan-stream's
 * own settings). They go first, so they win over the same keys in the file. Re-read with the file on SIGHUP. */
static void kv_add_set(size_t *n, int *k)
{
	const char *e = getenv("CAPSTAN_DSP_SET");
	while (e && *e) {
		size_t len = strcspn(e, ";\n");
		const char *eq = memchr(e, '=', len);
		const char *s = e;
		while (s < e + len && (*s == ' ' || *s == '\t')) s++;
		if (eq && eq > s && !kv_add(s, (size_t)(eq - s), eq + 1, len - (size_t)(eq + 1 - e), n, k))
			break;
		e += len;
		if (*e) e++;
	}
	kv[*k] = NULL;
}

static void read_config(const char *path)
{
	size_t n = 0;
	int k = 0;
	kv[0] = NULL;
	kv_add_set(&n, &k);
	FILE *f = fopen(path, "r");
	if (!f)
		return;
	char line[1024];
	while (fgets(line, sizeof line, f) && k < 2 * MAX_KV) {
		char *s = line, *eq;
		while (*s == ' ' || *s == '\t') s++;
		if (*s == '#' || !(eq = strchr(s, '=')))
			continue;
		*eq = 0;
		char *v = eq + 1;
		v[strcspn(v, "\r\n")] = 0;
		size_t ls = strlen(s) + 1, lv = strlen(v) + 1;
		if (n + ls + lv > sizeof kvbuf)
			break;
		kv[k++] = memcpy(kvbuf + n, s, ls); n += ls;
		kv[k++] = memcpy(kvbuf + n, v, lv); n += lv;
	}
	kv[k] = NULL;
	fclose(f);
}

static int slot_wanted(int s)
{
	const char *v;
	switch (s) {
	case 0: v = capstan_dsp_kv(kv, "eq", "off"); return !strcmp(v, "on");
	case 1: v = capstan_dsp_kv(kv, "peq", "off"); return !strcmp(v, "on");
	case 2: v = capstan_dsp_kv(kv, "phase", "off"); return strcmp(v, "off") != 0;
	case 3: v = capstan_dsp_kv(kv, "vinyl", "off"); return strcmp(v, "off") != 0 && strcmp(v, "0") != 0;
	case 4: v = capstan_dsp_kv(kv, "normalizer", "off"); return strcmp(v, "off") != 0;
	case 5: v = capstan_dsp_kv(kv, "crossfeed", "off"); return strcmp(v, "off") != 0;
	default: return 0;
	}
}

/* active: an effect slot is on (the whole chain runs). Without one, the limiter alone runs while the source
 * stage is busy (limit_only); lim_tried: the limiter slot was looked for already. */
typedef struct {
	const capstan_dsp_plugin *p[NSLOTS]; void *h[NSLOTS]; int active, limit_only, lim_tried; float pregain, dsd_gain;
} chain;

static void chain_free(chain *c)
{
	for (int s = 0; s < NSLOTS; s++)
		if (c->h[s])
			c->p[s]->destroy(c->h[s]);
	memset(c, 0, sizeof *c);
}

static int fill_slot(chain *c, int s, unsigned rate)
{
	for (int i = 0; i < nplugins; i++) {
		if (strcmp(plugins[i].p->slot, SLOTS[s]))
			continue;
		void *h = plugins[i].p->create(rate, kv);
		if (h) {
			c->p[s] = plugins[i].p;
			c->h[s] = h;
			logmsg("%s: %s", SLOTS[s], plugins[i].p->name);
			return 1;
		}
	}
	return 0;
}

static void chain_build(chain *c, unsigned rate)
{
	memset(c, 0, sizeof *c);
	c->pregain = 1.0f;
	c->dsd_gain = 1.0f;
	{
		const char *gs = capstan_dsp_kv(kv, "dsd_gain_db", "0");
		char *end = NULL;
		double db = strtod(gs, &end);
		if (end != gs && db > 0.0 && db <= 6.0000001)
			c->dsd_gain = (float)pow(10.0, db / 20.0);
	}
	for (int s = 0; s < SLOT_LIMITER; s++)
		if (slot_wanted(s)) {
			if (fill_slot(c, s, rate))
				c->active = 1;
			else
				logmsg("%s: no plugin for %u Hz, slot left empty", SLOTS[s], rate);
		}
	{  /* trim_db: the sound signature's fixed level trim (-12..+6 dB; 0 = none). A non-zero trim runs the chain
	    * (and the limiter) even with no effect slot on, e.g. under DSEE alone. */
		const char *ts = capstan_dsp_kv(kv, "trim_db", "0");
		char *end = NULL;
		double db = strtod(ts, &end);
		if (end != ts && db == db && db >= -12.0 && db <= 6.0 && fabs(db) >= 0.005) {
			c->pregain = (float)pow(10.0, db / 20.0);
			c->active = 1;
		}
	}
	if (!c->active)
		return;
	if (c->h[0]) {  /* headroom: minus the largest EQ boost */
		const char *b = capstan_dsp_kv(kv, "eq_bands", "");
		double mx = 0.0;
		while (*b) {
			char *end;
			double v = strtod(b, &end);
			if (end == b) break;
			if (v > mx) mx = v;
			b = *end == ',' ? end + 1 : end;
		}
		c->pregain *= (float)pow(10.0, -fmin(mx, 10.0) / 20.0);
	}
	if (c->h[SLOT_PEQ]) {  /* PEQ headroom preamp (attenuation only, -24..0 dB) */
		const char *ps = capstan_dsp_kv(kv, "peq_preamp_db", "0");
		char *end = NULL;
		double db = strtod(ps, &end);
		if (end != ps && db == db && db < 0.0 && db >= -24.0)
			c->pregain *= (float)pow(10.0, db / 20.0);
	}
	c->lim_tried = 1;
	if (!fill_slot(c, SLOT_LIMITER, rate))
		logmsg("limiter: plugin missing, hard clip at -1 dBFS instead");
}

/* the limiter on its own, for a busy source stage with no effect slot on (looked up once per chain) */
static void chain_want_limiter(chain *c, unsigned rate)
{
	if (c->lim_tried)
		return;
	c->lim_tried = 1;
	if (!fill_slot(c, SLOT_LIMITER, rate))
		logmsg("limiter: plugin missing, hard clip at -1 dBFS instead");
}

static int dsd_gain_apply;  /* set by the stream loop: this block is a DSD track (or forced) */

static void chain_run(chain *c, float *b, unsigned frames)
{
	float g = c->pregain;
	if (dsd_gain_apply && c->dsd_gain != 1.0f)
		g *= c->dsd_gain;
	if (g != 1.0f)
		for (unsigned i = 0; i < 2 * frames; i++)
			b[i] *= g;
	for (int s = 0; s < NSLOTS; s++)
		if (c->h[s])
			c->p[s]->process(c->h[s], b, frames);
	if (!c->h[SLOT_LIMITER])
		for (unsigned i = 0; i < 2 * frames; i++)
			b[i] = (float)fmax(-LIMITER_FALLBACK, fmin(LIMITER_FALLBACK, b[i]));
}

/* "352800,384000": is rate in the comma-separated list (NULL or empty = no) */
static int rate_listed(const char *list, unsigned rate)
{
	while (list && *list) {
		char *end;
		unsigned long v = strtoul(list, &end, 10);
		if (end == list) break;
		if (v == rate) return 1;
		list = *end == ',' ? end + 1 : end;
	}
	return 0;
}

/* ---- output ---- */
typedef struct { snd_pcm_t *pcm; FILE *raw; } sink;
static unsigned in_rate_g;

static int sink_open(sink *o, const char *device, unsigned rate, int to_stdout)
{
	memset(o, 0, sizeof *o);
	if (to_stdout) {
		if (rate_listed(getenv("CAPSTAN_DSP_STDOUT_REFUSE"), rate)) {  /* tests: a device whose hw_params says no */
			logmsg("stdout at %u Hz S32_LE stereo: %s", rate, snd_strerror(-EINVAL));
			return -EINVAL;
		}
		o->raw = stdout;
		logmsg("stdout at %u Hz", rate);
		return 0;
	}
	int err;
	snd_pcm_hw_params_t *hw;
	if ((err = snd_pcm_open(&o->pcm, device, SND_PCM_STREAM_PLAYBACK, 0)) < 0) {
		logmsg("open %s: %s", device, snd_strerror(err));
		return err;
	}
	snd_pcm_hw_params_alloca(&hw);
	/* the same time per period whatever the source stage's ratio */
	snd_pcm_uframes_t ratio = in_rate_g && rate > in_rate_g ? rate / in_rate_g : 1;
	snd_pcm_uframes_t period = BLOCK * ratio, buffer = 4 * BLOCK * ratio;
	unsigned r = rate;
	if ((err = snd_pcm_hw_params_any(o->pcm, hw)) < 0
	    || (err = snd_pcm_hw_params_set_rate_resample(o->pcm, hw, 0)) < 0
	    || (err = snd_pcm_hw_params_set_access(o->pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED)) < 0
	    || (err = snd_pcm_hw_params_set_format(o->pcm, hw, SND_PCM_FORMAT_S32_LE)) < 0
	    || (err = snd_pcm_hw_params_set_channels(o->pcm, hw, 2)) < 0
	    || (err = snd_pcm_hw_params_set_rate(o->pcm, hw, r, 0)) < 0
	    || (err = snd_pcm_hw_params_set_period_size_near(o->pcm, hw, &period, NULL)) < 0
	    || (err = snd_pcm_hw_params_set_buffer_size_near(o->pcm, hw, &buffer)) < 0
	    || (err = snd_pcm_hw_params(o->pcm, hw)) < 0) {
		logmsg("%s at %u Hz S32_LE stereo: %s", device, rate, snd_strerror(err));
		snd_pcm_close(o->pcm);
		o->pcm = NULL;
		return err;
	}
	logmsg("%s open at %u Hz", device, rate);
	return 0;
}

static int sink_write(sink *o, const int32_t *b, unsigned frames)
{
	if (o->raw)
		return fwrite(b, 8, frames, o->raw) == frames ? 0 : -1;
	while (frames) {
		snd_pcm_sframes_t n = snd_pcm_writei(o->pcm, b, frames);
		if (n < 0) {
			if (snd_pcm_recover(o->pcm, (int)n, 1) < 0) {
				logmsg("write: %s", snd_strerror((int)n));
				return -1;
			}
			continue;
		}
		b += 2 * n;
		frames -= (unsigned)n;
	}
	return 0;
}

static void sink_close(sink *o)
{
	if (o->raw)
		fflush(o->raw);
	if (o->pcm) {
		snd_pcm_drain(o->pcm);
		snd_pcm_close(o->pcm);
	}
}

static size_t read_full(void *buf, size_t bytes)
{
	size_t got = 0;
	while (got < bytes && !stop) {
		ssize_t n = read(0, (char *)buf + got, bytes - got);
		if (n > 0) got += (size_t)n;
		else if (n == 0) break;
		else if (errno != EINTR) break;
	}
	return got;
}

/* ---- decimation: DSD-derived PCM above the DAC's top rate ----
 * MPD's dsd2pcm hands the dsp pipe DSD as PCM at DSD rate / 8 (705.6 kHz for DSD128, 1411.2 kHz for DSD256).
 * The CXD3778GF tops out at 384 kHz, so the bitperfect output resamples DSD to 352.8 kHz through
 * allowed_formats; MPD's pipe output has no such option, so here the host halves the rate (once per
 * stage) until it fits, before anything else runs: the source stage, EQ coefficients, DSD gain and limiter
 * all see the reduced rate. Each stage is a linear-phase halfband FIR (Kaiser window, -120 dB stop band),
 * double precision. The last stage keeps 0..0.22 fs_in (0..155 kHz at 705.6 kHz in) flat and stops from
 * 0.28 fs_in; earlier stages of a cascade only have to protect that band, so they are much shorter. The
 * filter delay is dropped at the start and flushed with silence at the end, so the output is the input's
 * length / 2^stages, time-aligned. Rates the DAC takes never get here: PCM bit-perfect is unchanged. */
#define DEC_MAX_STAGES 3
#define DEC_MAX_HALF 160         /* taps per side, ample for 120 dB at 0.06 fs transition */
typedef struct {
	int half;                    /* M: odd; the filter is 2M+1 taps, nonzero at 0 and odd offsets */
	double c[DEC_MAX_HALF / 2 + 1];  /* c[k] = h[2k+1], k = 0..(M-1)/2 */
	double x[2][4 * DEC_MAX_HALF + 4];  /* per channel history, doubled for a linear window */
	int len, pos, phase;
} dec_stage;
static dec_stage dec[DEC_MAX_STAGES];
static int ndec;
static unsigned long long dec_skip, dec_delay;  /* output frames still to drop; the filters' combined delay */

static double bessel_i0(double x)
{
	double s = 1.0, t = 1.0;
	for (int k = 1; k < 60; k++) {
		t *= (x / (2.0 * k)) * (x / (2.0 * k));
		s += t;
		if (t < s * 1e-17) break;
	}
	return s;
}

/* taps per side (odd) for a 120 dB halfband with transition [0.25 - tw/2, 0.25 + tw/2] fs_in (Kaiser) */
static int dec_half(double tw)
{
	int n = (int)ceil((120.0 - 7.95) / (14.36 * tw));   /* taps - 1 */
	int m = (n + 1) / 2;
	return m | 1;
}

/* halfband lowpass, cutoff fs/4, 2m+1 taps, Kaiser beta for 120 dB */
static void dec_design(dec_stage *d, int m)
{
	const double A = 120.0, beta = 0.1102 * (A - 8.7);
	if (m > DEC_MAX_HALF - 1) m = (DEC_MAX_HALF - 1) | 1;
	memset(d, 0, sizeof *d);
	d->half = m;
	d->len = 2 * m + 1;
	double sum = 0.5, i0b = bessel_i0(beta);
	for (int k = 0; 2 * k + 1 <= m; k++) {
		int j = 2 * k + 1;
		double r = (double)j / (m + 1);
		double w = bessel_i0(beta * sqrt(fmax(0.0, 1.0 - r * r))) / i0b;
		double hv = sin(M_PI * j / 2.0) / (M_PI * j) * w;  /* 0.5 sinc(j/2) */
		d->c[k] = hv;
		sum += 2.0 * hv;
	}
	for (int k = 0; 2 * k + 1 <= m; k++)  /* unity gain at DC */
		d->c[k] /= sum;
	d->c[DEC_MAX_HALF / 2] = 0.5 / sum;  /* centre tap */
}

/* interleaved stereo float in place: n frames in, returns frames out (out index <= in index / 2) */
static unsigned dec_run_stage(dec_stage *d, float *b, unsigned n)
{
	unsigned o = 0;
	const int L = d->len, M = d->half;
	const double c0 = d->c[DEC_MAX_HALF / 2];
	for (unsigned i = 0; i < n; i++) {
		for (int ch = 0; ch < 2; ch++) {
			d->x[ch][d->pos] = d->x[ch][d->pos + L] = b[2 * i + ch];
		}
		d->pos = d->pos + 1 == L ? 0 : d->pos + 1;
		if ((d->phase ^= 1))
			continue;
		for (int ch = 0; ch < 2; ch++) {
			const double *w = d->x[ch] + d->pos;  /* oldest .. newest = w[0] .. w[L-1], centre w[M] */
			double acc = c0 * w[M];
			for (int k = 0, j = 1; j <= M; k++, j += 2)
				acc += d->c[k] * (w[M - j] + w[M + j]);
			b[2 * o + ch] = (float)acc;
		}
		o++;
	}
	return o;
}

static unsigned dec_run(float *b, unsigned n)
{
	for (int s = 0; s < ndec && n; s++)
		n = dec_run_stage(&dec[s], b, n);
	if (dec_skip && n) {
		unsigned k = dec_skip < n ? (unsigned)dec_skip : n;
		memmove(b, b + 2 * k, (size_t)(n - k) * 8);
		n -= k;
		dec_skip -= k;
	}
	return n;
}

/* set up k halving stages for rate (0 = none); -1 if rate doesn't halve that often */
static int dec_init(unsigned rate, int k)
{
	if (k < 0 || k > DEC_MAX_STAGES || rate % (1u << k))
		return -1;
	ndec = k;
	/* the last stage: 0.22..0.28 fs_in; before it each stage need only keep its output's passband */
	int m[DEC_MAX_STAGES];
	for (int s = 0; s < k; s++) {
		double fp = 0.22 / (double)(1u << (k - 1 - s)), tw = 0.5 - 2.0 * fp;
		m[s] = dec_half(tw > 0.06 ? tw : 0.06);
	}
	/* stage s emits after every second input, centred (m - 1) inputs back, so output o of the cascade sits at
	 * input 2^k o - D with D = sum 2^s (m_s - 1). Make D a whole number of output frames (lengthen stage 0,
	 * the cheapest) and drop that many: the output is then exactly on the input's time grid. */
	long D;
	for (;;) {
		D = 0;
		for (int s = 0; s < k; s++)
			D += (long)(m[s] - 1) << s;
		if (!k || D % (1l << k) == 0)
			break;
		m[0] += 2;
	}
	for (int s = 0; s < k; s++)
		dec_design(&dec[s], m[s]);
	dec_skip = dec_delay = k ? (unsigned long long)(D >> k) : 0;
	return 0;
}

#define DAC_PCM_MAX 384000u  /* the CXD3778GF's top PCM rate (imx-cxd3778gf / cxd3778gf rate lists) */

/* How many halvings the pipe rate needs: the fewest that land at or below the cap on a rate the device takes.
 * The cap is min(device rate_max, 384 kHz). The machine driver's rate list also carries 2822400 (and the codec's
 * 1411200) for DSD formats, and a list constraint doesn't depend on the format, so for S32_LE rate_max says
 * 2822400 while 705600 is refused: rate_max alone is not enough, hence the cap and test_rate on each candidate.
 * The probe opens the device non-blocking; busy or missing, the cap alone decides. CAPSTAN_DSP_MAX_RATE sets the
 * cap (no device test); with --stdout, CAPSTAN_DSP_STDOUT_RATES stands in for the device's rate list (tests). */
static int dac_pick_stages(unsigned rate, const char *device, int to_stdout, unsigned *cap_out, unsigned *max_out)
{
	const char *e = getenv("CAPSTAN_DSP_MAX_RATE"), *sim = to_stdout ? getenv("CAPSTAN_DSP_STDOUT_RATES") : NULL;
	unsigned cap = DAC_PCM_MAX, rmax = 0;
	snd_pcm_t *pcm = NULL;
	snd_pcm_hw_params_t *hw;
	snd_pcm_hw_params_alloca(&hw);
	if (sim && *sim) {
		for (const char *l = sim; *l;) {
			char *end;
			unsigned long v = strtoul(l, &end, 10);
			if (end == l) break;
			if (v > rmax) rmax = (unsigned)v;
			l = *end == ',' ? end + 1 : end;
		}
	} else if (!to_stdout && !(e && *e)
		   && snd_pcm_open(&pcm, device, SND_PCM_STREAM_PLAYBACK, SND_PCM_NONBLOCK) == 0) {
		unsigned r = 0;
		int dir = 0;
		if (snd_pcm_hw_params_any(pcm, hw) >= 0 && snd_pcm_hw_params_set_rate_resample(pcm, hw, 0) >= 0
		    && snd_pcm_hw_params_set_access(pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED) >= 0
		    && snd_pcm_hw_params_set_format(pcm, hw, SND_PCM_FORMAT_S32_LE) >= 0
		    && snd_pcm_hw_params_set_channels(pcm, hw, 2) >= 0
		    && snd_pcm_hw_params_get_rate_max(hw, &r, &dir) >= 0)
			rmax = dir < 0 ? r - 1 : r;
		else {
			snd_pcm_close(pcm);
			pcm = NULL;
		}
	}
	if (e && *e && strtoul(e, NULL, 10) >= 8000)
		cap = (unsigned)strtoul(e, NULL, 10);
	else if (rmax >= 8000 && rmax < cap)
		cap = rmax;
	*max_out = rmax;
	*cap_out = cap;
	int k = -1;
	for (int i = 0; i <= DEC_MAX_STAGES && !(rate % (1u << i)); i++) {
		unsigned r = rate >> i;
		if (r > cap)
			continue;
		if (sim && *sim ? rate_listed(sim, r) : !pcm || snd_pcm_hw_params_test_rate(pcm, hw, r, 0) == 0) {
			k = i;
			break;
		}
	}
	if (pcm)
		snd_pcm_close(pcm);
	return k;
}

/* ---- source stage: track events from MPD ---- */
enum { EV_TAG = 1, EV_CANCEL = 2 };
typedef struct { int type; unsigned long long off; } ctl_event;
#define MAX_EVENTS 64
static ctl_event events[MAX_EVENTS];
static int nevents, ctl_fd = -1;
static char ctl_line[256];
static size_t ctl_len;

/* "tag N" / "cancel N" lines, N = bytes written to the audio pipe before the event */
static void ctl_poll(void)
{
	char buf[1024];
	ssize_t n;
	while (ctl_fd >= 0 && (n = read(ctl_fd, buf, sizeof buf)) != 0) {
		if (n < 0) {
			if (errno == EINTR) continue;
			if (errno != EAGAIN && errno != EWOULDBLOCK) { close(ctl_fd); ctl_fd = -1; }
			return;
		}
		for (ssize_t i = 0; i < n; i++) {
			if (buf[i] != '\n') {
				if (ctl_len < sizeof ctl_line - 1) ctl_line[ctl_len++] = buf[i];
				continue;
			}
			ctl_line[ctl_len] = 0;
			ctl_len = 0;
			unsigned long long off;
			int type = !strncmp(ctl_line, "tag ", 4) ? EV_TAG : !strncmp(ctl_line, "cancel ", 7) ? EV_CANCEL : 0;
			if (!type || sscanf(strchr(ctl_line, ' ') + 1, "%llu", &off) != 1)
				continue;
			if (nevents == MAX_EVENTS) {  /* can't happen at MPD's pace; keep the newest */
				memmove(events, events + 1, sizeof *events * (MAX_EVENTS - 1));
				nevents--;
			}
			events[nevents].type = type;
			events[nevents].off = off;
			nevents++;
		}
	}
	if (ctl_fd >= 0) { close(ctl_fd); ctl_fd = -1; }  /* EOF: MPD closed it */
}

typedef struct {
	long songid;
	unsigned rate, channels;
	int bits, dsd, bitrate;
	char suffix[16];
} mpd_song;

static int mpd_dial_unix(const char *path)
{
	struct sockaddr_un a = {.sun_family = AF_UNIX};
	if (!path || !*path || strlen(path) >= sizeof a.sun_path)
		return -1;
	strcpy(a.sun_path, path);
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (fd >= 0 && connect(fd, (struct sockaddr *)&a, sizeof a) == 0)
		return fd;
	if (fd >= 0) close(fd);
	return -1;
}

static int mpd_dial(void)
{
	const char *env = getenv("CAPSTAN_MPD_SOCKET"), *host = getenv("MPD_HOST"), *home = getenv("HOME");
	char p[512];
	int fd;
	if (env && *env)
		return mpd_dial_unix(env);
	if (host && host[0] == '/' && (fd = mpd_dial_unix(host)) >= 0)
		return fd;
	static const char *const rel[] = {".config/capstan-player/mpd.socket", ".cache/capstan-player/mpd.socket",
					  ".config/mpd/socket"};
	for (unsigned i = 0; home && i < sizeof rel / sizeof *rel; i++) {
		snprintf(p, sizeof p, "%s/%s", home, rel[i]);
		if ((fd = mpd_dial_unix(p)) >= 0)
			return fd;
	}
	struct sockaddr_in in = {.sin_family = AF_INET, .sin_port = htons(6600)};
	in.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (fd >= 0 && connect(fd, (struct sockaddr *)&in, sizeof in) == 0)
		return fd;
	if (fd >= 0) close(fd);
	return -1;
}

static int starts_dsd(const char *s)
{
	return s && (s[0] == 'd' || s[0] == 'D') && (s[1] == 's' || s[1] == 'S') && (s[2] == 'd' || s[2] == 'D');
}

static int song_is_dsd(const mpd_song *m)
{
	if (!m)
		return 0;
	if (m->dsd)
		return 1;
	return !strcmp(m->suffix, "dsf") || !strcmp(m->suffix, "dff") || !strcmp(m->suffix, "dsdiff");
}

/* MPD's "audio" value: "44100:16:2", "48000:f:2", "2822400:dsd:2" or "dsd64:2" */
static void parse_audio(const char *a, mpd_song *m)
{
	if (!strncmp(a, "dsd", 3)) {  /* "dsd64:2" */
		m->dsd = 1;
		m->rate = (unsigned)strtoul(a + 3, NULL, 10) * 44100u;
		const char *c = strchr(a, ':');
		m->channels = c ? (unsigned)strtoul(c + 1, NULL, 10) : 0;
	} else {
		char *e;
		m->rate = (unsigned)strtoul(a, &e, 10);
		if (*e == ':') {
			const char *b = e + 1;
			if (!strncmp(b, "dsd", 3)) m->dsd = 1;
			else if (isdigit((unsigned char)*b)) m->bits = atoi(b);
			const char *c = strchr(b, ':');
			m->channels = c ? (unsigned)strtoul(c + 1, NULL, 10) : 0;
		}
	}
}

/* CAPSTAN_DSP_TRACK: the caller (not MPD) describes its one track; MPD is never asked. 1 = set */
static int track_is_fixed(void)
{
	const char *a = getenv("CAPSTAN_DSP_TRACK");
	return a && *a;
}

static int fixed_track(mpd_song *m)
{
	const char *a = getenv("CAPSTAN_DSP_TRACK");
	if (!track_is_fixed())
		return 0;
	memset(m, 0, sizeof *m);
	m->songid = 0;
	parse_audio(a, m);
	const char *sfx = getenv("CAPSTAN_DSP_TRACK_SUFFIX"), *br = getenv("CAPSTAN_DSP_TRACK_KBPS");
	size_t i = 0;
	for (const char *c = sfx ? sfx : ""; *c && i < sizeof m->suffix - 1; c++)
		m->suffix[i++] = (char)tolower((unsigned char)*c);
	m->suffix[i] = 0;
	if (br && *br) {
		long v = strtol(br, NULL, 10);
		m->bitrate = v > 0 && v < 100000 ? (int)v : 0;
	}
	return 1;
}

/* one round trip: status + currentsong. 0 = got a song */
static int mpd_query(mpd_song *m)
{
	if (fixed_track(m))
		return 0;
	memset(m, 0, sizeof *m);
	m->songid = -1;
	int fd = mpd_dial();
	if (fd < 0)
		return -1;
	struct timeval tv = {0, 500000};
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
	setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
	static const char cmd[] = "command_list_begin\nstatus\ncurrentsong\ncommand_list_end\nclose\n";
	char buf[8192];
	size_t len = 0;
	int done = 0, ok = 0;
	char file[1024] = "";
	if (write(fd, cmd, sizeof cmd - 1) == (ssize_t)(sizeof cmd - 1)) {
		while (!done) {
			ssize_t n = read(fd, buf + len, sizeof buf - 1 - len);
			if (n < 0 && errno == EINTR) continue;
			if (n <= 0) break;
			len += (size_t)n;
			buf[len] = 0;
			char *nl;
			while ((nl = memchr(buf, '\n', len))) {
				*nl = 0;
				const char *l = buf;
				if (!strncmp(l, "OK", 2) && (l[2] == 0 || l[2] == ' ')) {
					if (!strcmp(l, "OK")) { ok = 1; done = 1; }
				} else if (!strncmp(l, "ACK", 3)) {
					done = 1;
				} else if (!strncmp(l, "songid: ", 8)) {
					m->songid = strtol(l + 8, NULL, 10);
				} else if (!strncmp(l, "bitrate: ", 9)) {
					m->bitrate = atoi(l + 9);
				} else if (!strncmp(l, "audio: ", 7)) {
					parse_audio(l + 7, m);
				} else if (!strncmp(l, "Format: ", 8) || !strncmp(l, "format: ", 8)) {
					const char *a = l + 8;
					if (starts_dsd(a))
						m->dsd = 1;
					else {
						const char *c = strchr(a, ':');
						if (c && starts_dsd(c + 1))
							m->dsd = 1;
					}
				} else if (!strncmp(l, "file: ", 6)) {
					size_t k = strlen(l + 6) < sizeof file ? strlen(l + 6) : sizeof file - 1;
					memcpy(file, l + 6, k);
					file[k] = 0;
				}
				size_t used = (size_t)(nl - buf) + 1;
				memmove(buf, nl + 1, len - used);
				len -= used;
			}
			if (len == sizeof buf - 1)
				len = 0;  /* a line longer than the buffer: drop it */
		}
	}
	close(fd);
	const char *base = strrchr(file, '/'), *dot;
	base = base ? base + 1 : file;
	if ((dot = strrchr(base, '.')) && strlen(dot + 1) < sizeof m->suffix && !strchr(dot + 1, '?')) {
		size_t i = 0;
		for (const char *c = dot + 1; *c; c++)
			m->suffix[i++] = (char)tolower((unsigned char)*c);
		m->suffix[i] = 0;
	}
	return ok && m->songid >= 0 ? 0 : -1;
}

/* ---- status file ---- */
static char status_path[512];
static unsigned pipe_rate_g;  /* the rate MPD sends; rate is after any decimation */

static void status_init(void)
{
	const char *e = getenv("CAPSTAN_DSP_STATUS"), *rt = getenv("XDG_RUNTIME_DIR");
	if (e && *e) {
		snprintf(status_path, sizeof status_path, "%s", e);
	} else if (rt && *rt) {
		char dir[480];
		snprintf(dir, sizeof dir, "%s/capstan-dsp", rt);
		mkdir(dir, 0755);
		snprintf(status_path, sizeof status_path, "%s/status.json", dir);
	}
}

static void status_write(unsigned rate, unsigned out_rate, int chain_active, const capstan_dsp_source *sp, void *sh,
			 int track_events)
{
	if (!*status_path)
		return;
	char tmp[600], sj[1024] = "null";
	snprintf(tmp, sizeof tmp, "%s.tmp", status_path);
	if (sp && sh && sp->status(sh, sj, sizeof sj) <= 0)
		snprintf(sj, sizeof sj, "{}");
	FILE *f = fopen(tmp, "w");
	if (!f)
		return;
	fprintf(f, "{\"pid\": %ld, \"pipe_rate\": %u, \"rate\": %u, \"out_rate\": %u, \"chain\": %s, \"track_events\": %s, "
		"\"source\": ", (long)getpid(), pipe_rate_g ? pipe_rate_g : rate, rate, out_rate, chain_active ? "true" : "false",
		track_events ? "true" : "false");
	if (sp && sh) {
		fputs("{\"name\": ", f);
		fprintf(f, "\"%s\", \"state\": %s}", sp->name, sj);  /* plugin names are plain identifiers */
	} else {
		fputs("null", f);
	}
	fputs("}\n", f);
	if (fclose(f) == 0)
		rename(tmp, status_path);
	else
		unlink(tmp);
}

/* ---- the running stream ---- */
static struct {
	unsigned rate, out_rate;
	const char *device;
	int to_stdout, open;
	chain c;
	sink out;
	const capstan_dsp_source *sp;
	void *sh;
	long songid;
	mpd_song song;
	long br_sum, br_n;
	unsigned long long track_frames, poll_at, dsd_poll;
	int refreshes, dsd_track, dsd_force, dsd_polled;
} h = {.songid = -1};

static int32_t ob[2 * CAPSTAN_DSP_MAX_FRAMES];
static float fb[2 * CAPSTAN_DSP_MAX_FRAMES];
static float sb[2 * (CAPSTAN_DSP_MAX_FRAMES + 64) * CAPSTAN_DSP_SOURCE_MAX_RATIO];

static void publish(void)
{
	status_write(h.rate, h.out_rate, h.c.active, h.sp, h.sh, ctl_fd >= 0);
}

/* float frames at the output rate to the device as S32. rint() rounds like lrint() (current mode, to nearest
 * even) and is inlined (frintx); lrint() was a libm call per sample, since it may set errno: 352800 calls a
 * second at 176.4 kHz. Same output, bit for bit (tests: the S32 round trip). */
static int emit(const float *b, unsigned frames)
{
	while (frames) {
		unsigned n = frames < CAPSTAN_DSP_MAX_FRAMES ? frames : CAPSTAN_DSP_MAX_FRAMES;
		for (unsigned i = 0; i < 2 * n; i++) {
			double x = b[i] * 2147483648.0;
			ob[i] = x >= 2147483647.0 ? INT32_MAX : x <= -2147483648.0 ? INT32_MIN : (int32_t)rint(x);
		}
		if (sink_write(&h.out, ob, n))
			return 1;
		b += 2 * n;
		frames -= n;
	}
	return 0;
}

/* through the slots, which get whole multiples of 32 frames: a short remainder waits for the next call */
static float carry[2 * 32];
static unsigned ncarry;

static int flush_slots(void);

/* src: these frames come from a busy source stage (an effect), so the limiter runs even with no slot on */
static int write_float(float *b, unsigned frames, int src)
{
	if (!h.c.active && !src && !dsd_gain_apply) {
		if (h.c.limit_only && flush_slots())  /* the source stage just stopped: the limiter's tail first */
			return 1;
		return emit(b, frames);
	}
	if (!h.c.active && !h.c.limit_only) {
		chain_want_limiter(&h.c, h.out_rate);
		h.c.limit_only = 1;
	}
	if (ncarry) {
		unsigned take = frames < 32 - ncarry ? frames : 32 - ncarry;
		memcpy(carry + 2 * ncarry, b, (size_t)take * 8);
		ncarry += take;
		b += 2 * take;
		frames -= take;
		if (ncarry < 32)
			return 0;
		ncarry = 0;
		chain_run(&h.c, carry, 32);
		if (emit(carry, 32))
			return 1;
	}
	while (frames >= 32) {
		unsigned n = frames < CAPSTAN_DSP_MAX_FRAMES ? frames & ~31u : CAPSTAN_DSP_MAX_FRAMES;
		chain_run(&h.c, b, n);
		if (emit(b, n))
			return 1;
		b += 2 * n;
		frames -= n;
	}
	memcpy(carry, b, (size_t)frames * 8);
	ncarry = frames;
	return 0;
}

/* the limiter alone holds its look-ahead: push silence through it until that comes back out (capped at
 * 100 ms); the trailing digital silence is not emitted, so nothing is added to the stream */
static int drain_limiter(void)
{
	static float z[2 * 32];
	unsigned max_blocks = h.out_rate / 10 / 32 + 1;
	if (!h.c.h[SLOT_LIMITER])
		return 0;  /* the hard-clip fallback holds nothing */
	for (unsigned k = 0; k < max_blocks; k++) {
		memset(z, 0, sizeof z);
		h.c.p[SLOT_LIMITER]->process(h.c.h[SLOT_LIMITER], z, 32);
		unsigned last = 32;
		while (last && z[2 * last - 1] == 0.0f && z[2 * last - 2] == 0.0f)
			last--;
		if (!last)
			return 0;
		if (emit(z, last))
			return 1;
		if (last < 32)
			return 0;
	}
	return 0;
}

/* before the slots are rebuilt or the stream ends: the remainder is their last, short block */
static int flush_slots(void)
{
	unsigned n = ncarry;
	int lim = h.c.limit_only;
	ncarry = 0;
	h.c.limit_only = 0;
	if (n) {
		chain_run(&h.c, carry, n);
		if (emit(carry, n))
			return 1;
	}
	return lim && !h.c.active ? drain_limiter() : 0;
}

/* after track()/settings(): drain the source stage at the old rate, then move the device to new_rate */
static int settle(unsigned new_rate)
{
	unsigned n;
	while ((n = h.sp->drain(h.sh, sb, CAPSTAN_DSP_MAX_FRAMES)) > 0)
		if (write_float(sb, n, 1))
			return 1;
	if (new_rate && new_rate != h.out_rate) {
		if (flush_slots())
			return 1;
		if (h.open)
			sink_close(&h.out);
		h.open = 0;
		chain_free(&h.c);
		h.out_rate = new_rate;
		chain_build(&h.c, h.out_rate);
		if (sink_open(&h.out, h.device, h.out_rate, h.to_stdout))
			return 1;
		h.open = 1;
	}
	publish();
	return 0;
}

static void song_track(const mpd_song *m, int new_track, int bitrate, capstan_dsp_track *t)
{
	memset(t, 0, sizeof *t);
	t->size = sizeof *t;
	t->new_track = new_track;
	t->rate = h.rate;
	t->suffix = "";
	if (!m)
		return;
	t->source_rate = m->rate;
	t->source_bits = m->bits;
	t->source_channels = m->channels;
	t->dsd = m->dsd;
	t->suffix = m->suffix;
	t->bitrate_kbps = bitrate;
}

/* a song starts here (MPD's tag) or may have (polling without the control pipe) */
static int song_start(int from_tag)
{
	mpd_song m;
	int got = mpd_query(&m) == 0;
	if (!from_tag && (!got || m.songid == h.songid))
		return 0;
	capstan_dsp_track t;
	int new_track = !got || m.songid != h.songid;
	if (new_track) {
		h.songid = got ? m.songid : -1;
		h.br_sum = h.br_n = 0;
		h.track_frames = 0;
		h.refreshes = track_is_fixed() ? 2 : 0;  /* the caller's own track: no bitrate refreshes */
	}
	if (got) {
		h.song = m;
		h.dsd_track = song_is_dsd(&m);
		if (m.bitrate > 0) { h.br_sum += m.bitrate; h.br_n++; }
	}
	song_track(got ? &m : NULL, new_track, h.br_n ? (int)(h.br_sum / h.br_n) : 0, &t);
	return settle(h.sp->track(h.sh, &t));
}

/* MPD's bitrate for VBR files settles after the first frames: ask again at 0.5 s and 1.5 s into the track */
static int song_refresh(void)
{
	mpd_song m;
	h.refreshes++;
	if (mpd_query(&m) || m.songid != h.songid || m.bitrate <= 0)
		return 0;
	h.br_sum += m.bitrate;
	h.br_n++;
	capstan_dsp_track t;
	song_track(&h.song, 0, (int)(h.br_sum / h.br_n), &t);
	return settle(h.sp->track(h.sh, &t));
}

static int on_event(int type)
{
	if (!h.sh)
		return 0;
	if (type == EV_CANCEL) {
		h.sp->reset(h.sh);
		return 0;
	}
	return song_start(1);
}

static void source_start(void)
{
	const char *fd_s = getenv("CAPSTAN_PIPE_CTL_FD");
	for (int i = 0; i < nsources && !h.sh; i++) {
		if (sources[i].p->available() != 1)
			continue;
		if ((h.sh = sources[i].p->create(h.rate, kv))) {
			h.sp = sources[i].p;
			logmsg("source: %s", h.sp->name);
		}
	}
	if (fd_s && *fd_s) {
		int fd = atoi(fd_s);
		if (h.sh && fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK) == 0) {
			fcntl(fd, F_SETFD, FD_CLOEXEC);
			ctl_fd = fd;
		} else if (fd > 2) {
			close(fd);
		}
	}
	if (!h.sh)
		return;
	if (track_is_fixed()) {
		logmsg("track from the caller (CAPSTAN_DSP_TRACK), not from MPD");
	} else if (ctl_fd < 0)
		logmsg("no track events from MPD (control pipe missing): track changes are followed about once a second");
	/* the pipe may have been (re)opened mid-song, with no tag to come: ask now */
	song_start(1);
}

static int dsd_gain_wanted(void)
{
	if (h.c.dsd_gain == 1.0f)
		return 0;
	if (h.dsd_force)
		return 1;
	return h.dsd_track;
}

static void dsd_poll_song(unsigned n)
{
	if (h.c.dsd_gain == 1.0f)
		return;
	if (h.dsd_force) {
		h.dsd_track = 1;
		return;
	}
	if (h.sh && h.songid >= 0) {  /* source stage already queried this song */
		h.dsd_track = song_is_dsd(&h.song);
		return;
	}
	h.dsd_poll += n;
	if (h.dsd_polled && h.dsd_poll < h.rate)
		return;
	h.dsd_poll = 0;
	h.dsd_polled = 1;
	mpd_song m;
	if (mpd_query(&m) == 0)
		h.dsd_track = song_is_dsd(&m);
}

static int process_block(int32_t *p, unsigned n, int is_float, int fb_ready);

/* n frames at the pipe's rate: decimated first when the pipe's rate is above the DAC's */
static int run_segment(int32_t *p, unsigned n, int is_float)
{
	if (!ndec)
		return process_block(p, n, is_float, 0);
	if (is_float)
		memcpy(fb, p, (size_t)n * 8);
	else
		for (unsigned i = 0; i < 2 * n; i++)
			fb[i] = (float)(p[i] * (1.0 / 2147483648.0));
	n = dec_run(fb, n);
	return n ? process_block(NULL, n, 1, 1) : 0;
}

/* end of stream: silence through the decimator hands out its delay line */
static int dec_flush(void)
{
	unsigned len = (unsigned)(dec_delay + dec_skip) << ndec;  /* the delay line's worth of silence */
	static int32_t z[2 * BLOCK];
	memset(z, 0, sizeof z);
	while (len) {
		unsigned n = len < BLOCK ? len : BLOCK;
		if (run_segment(z, n, 0))
			return 1;
		len -= n;
	}
	return 0;
}

static int process_block(int32_t *p, unsigned n, int is_float, int fb_ready)
{
	dsd_poll_song(n);
	int want = dsd_gain_wanted();
	if (dsd_gain_apply && !want && h.c.limit_only) {
		if (flush_slots())
			return 1;
	}
	dsd_gain_apply = want;
	if (h.sh) {
		unsigned long long t0 = h.track_frames;
		h.track_frames += n;
		if (h.refreshes < 2 && h.songid >= 0) {
			unsigned long long at = h.refreshes ? 3ull * h.rate / 2 : h.rate / 2;
			if (t0 < at && h.track_frames >= at && song_refresh())
				return 1;
		}
		if (ctl_fd < 0 && (h.poll_at += n) >= h.rate) {
			h.poll_at = 0;
			if (song_start(0))
				return 1;
		}
	}
	int busy = h.sh && h.sp->busy(h.sh);
	if (!busy && !h.c.active && !is_float && !dsd_gain_apply) {
		if (h.c.limit_only && flush_slots())  /* the source stage just stopped: the limiter's tail first */
			return 1;
		return sink_write(&h.out, p, n) ? 1 : 0;  /* untouched: bit-perfect */
	}
	if (fb_ready)
		;
	else if (is_float)
		memcpy(fb, p, (size_t)n * 8);
	else
		for (unsigned i = 0; i < 2 * n; i++)
			fb[i] = (float)(p[i] * (1.0 / 2147483648.0));
	if (!busy)
		return write_float(fb, n, 0);
	unsigned m = h.sp->process(h.sh, fb, n, sb);
	return m ? write_float(sb, m, 1) : 0;
}

static void usage(void)
{
	fputs("usage: capstan-dsp [--rate N] [--format 32|f] [--device PCM] [--config FILE] [--plugin-dir DIR] [--stdout]\n"
	      "       capstan-dsp --list-plugins [--plugin-dir DIR]\n", stderr);
}

/* Optional Studio/Quiet real-time setup: active only when CAPSTAN_DSP_RT=1
 * or /run/capstan/audio-quiet exists (set by capstan-sys while USB-powered).
 * Always non-fatal if unprivileged or on smaller test hosts. */
static void maybe_enter_rt(int to_stdout)
{
	if (to_stdout)
		return;
	const char *env = getenv("CAPSTAN_DSP_RT");
	int want = (env && env[0] && strcmp(env, "0") != 0) || access("/run/capstan/audio-quiet", F_OK) == 0;
	if (!want)
		return;
	long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
	if (ncpu >= 4) {
		cpu_set_t set;
		CPU_ZERO(&set);
		CPU_SET(3, &set);
		(void)sched_setaffinity(0, sizeof(set), &set);
	}
	struct sched_param sp = { .sched_priority = 50 };
	int fifo_ok = sched_setscheduler(0, SCHED_FIFO, &sp) == 0;
	int lock_ok = mlockall(MCL_CURRENT | MCL_FUTURE) == 0;
	if (fifo_ok || lock_ok)
		logmsg("quiet-rt: cpu3=%d fifo=%d mlock=%d", ncpu >= 4 ? 1 : 0, fifo_ok, lock_ok);
}

int main(int argc, char **argv)
{
	setlocale(LC_ALL, "C");
	const char *rate_s = getenv("CAPSTAN_PIPE_RATE"), *fmt = getenv("CAPSTAN_PIPE_FORMAT");
	const char *chans = getenv("CAPSTAN_PIPE_CHANNELS");
	const char *device = DEFAULT_DEVICE, *config = getenv("CAPSTAN_DSP_CONFIG");
	const char *pdir = getenv("CAPSTAN_DSP_PLUGIN_DIR");
	int list = 0, to_stdout = 0;
	for (int i = 1; i < argc; i++) {
		const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
		if (!strcmp(a, "--list-plugins")) list = 1;
		else if (!strcmp(a, "--stdout")) to_stdout = 1;
		else if (v && !strcmp(a, "--rate")) { rate_s = v; i++; }
		else if (v && !strcmp(a, "--format")) { fmt = v; i++; }
		else if (v && !strcmp(a, "--device")) { device = v; i++; }
		else if (v && !strcmp(a, "--config")) { config = v; i++; }
		else if (v && !strcmp(a, "--plugin-dir")) { pdir = v; i++; }
		else { usage(); return 2; }
	}
	load_plugins(pdir ? pdir : DEFAULT_PLUGIN_DIR);
	if (list)
		return list_plugins();

	unsigned rate = rate_s ? (unsigned)strtoul(rate_s, NULL, 10) : 0;
	if (!fmt) fmt = "32";
	int is_float = !strcmp(fmt, "f") || !strcmp(fmt, "f32");
	if (rate < 8000 || rate > 3072000 || (!is_float && strcmp(fmt, "32") && strcmp(fmt, "s32"))
	    || (chans && strcmp(chans, "2"))) {
		logmsg("need stereo 32-bit or float input at a known rate (rate=%s format=%s channels=%s)",
		       rate_s ? rate_s : "?", fmt, chans ? chans : "2");
		return 2;
	}

	struct sigaction sa = {0};
	sa.sa_handler = on_hup;
	sigaction(SIGHUP, &sa, NULL);
	sa.sa_handler = on_term;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);

	unsigned pipe_rate = rate;
	int k = 0, early = rate > DAC_PCM_MAX || getenv("CAPSTAN_DSP_MAX_RATE") || getenv("CAPSTAN_DSP_STDOUT_RATES");
	if (early) {
		unsigned cap, rmax;
		k = dac_pick_stages(rate, device, to_stdout, &cap, &rmax);
		if (k < 0 || dec_init(rate, k)) {
			logmsg("%u Hz: no rate the device takes at or below %u Hz by halving (rate_max %u)", rate, cap, rmax);
			return 2;
		}
		if (k || rate > cap)
			logmsg("input %u Hz, device rate_max %u, cap %u Hz", rate, rmax, cap);
		/* open the device now, at the decimated rate; EINVAL (a rate the probe couldn't rule out) halves again */
		for (;;) {
			in_rate_g = rate >> k;
			int err = sink_open(&h.out, device, rate >> k, to_stdout);
			if (!err) {
				h.open = 1;
				break;
			}
			if (err != -EINVAL || dec_init(rate, k + 1))
				return 1;
			k++;
			logmsg("retrying at %u Hz", rate >> k);
		}
		if (k)
			logmsg("input %u Hz is above what the device takes: halfband decimation by %u to %u Hz", rate, 1u << k,
			       rate >> k);
		rate >>= k;
	}
	pipe_rate_g = pipe_rate;

	read_config(config ? config : DEFAULT_CONFIG);
	in_rate_g = rate;
	h.rate = h.out_rate = rate;
	h.device = device;
	h.to_stdout = to_stdout;
	maybe_enter_rt(to_stdout);
	status_init();
	{
		const char *e = getenv("CAPSTAN_DSP_DSD");
		h.dsd_force = e && e[0] && strcmp(e, "0") != 0;
	}
	chain_build(&h.c, h.out_rate);
	source_start();  /* may already have moved the rate and opened the device */
	if (!h.open && sink_open(&h.out, device, h.out_rate, to_stdout))
		return 1;
	h.open = 1;
	publish();

	static int32_t ib[2 * BLOCK];
	int rc = 0;
	unsigned long long pos = 0;  /* bytes read from MPD so far, the unit of the control pipe's offsets */
	while (!stop && !rc) {
		if (reload) {
			reload = 0;
			read_config(config ? config : DEFAULT_CONFIG);
			if (h.sh) {
				h.sp->settings(h.sh, kv);
				rc |= settle(h.out_rate);
			}
			rc |= flush_slots();
			chain_free(&h.c);
			chain_build(&h.c, h.out_rate);
			publish();
		}
		size_t got = read_full(ib, sizeof ib);
		unsigned frames = (unsigned)(got / 8);
		if (!frames)
			break;
		if (h.sh)
			ctl_poll();
		unsigned done = 0;
		while (done < frames && !rc) {
			unsigned end = frames;
			while (nevents && events[0].off <= pos + 8ull * done) {
				ctl_event ev = events[0];
				memmove(events, events + 1, sizeof *events * (size_t)--nevents);
				rc |= on_event(ev.type);
			}
			if (nevents && events[0].off < pos + 8ull * frames)
				end = (unsigned)((events[0].off - pos + 7) / 8);  /* MPD writes whole frames */
			rc |= run_segment(ib + 2 * done, end - done, is_float);
			done = end;
		}
		pos += got;
		if (got % 8 || got < sizeof ib)
			break;
	}
	if (ndec && !rc && !stop)
		rc |= dec_flush();
	if (h.sh && !rc)
		rc |= settle(h.sp->track(h.sh, NULL));  /* end of stream: the plugin hands out what it holds */
	if (!rc)
		rc |= flush_slots();
	sink_close(&h.out);
	chain_free(&h.c);
	if (h.sh)
		h.sp->destroy(h.sh);
	if (*status_path)
		unlink(status_path);
	return rc;
}
