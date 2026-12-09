/* SPDX-License-Identifier: MIT
 * capstan-uac2-bridge - low-latency ALSA bridge from USB UAC2 gadget capture to the Walkman DAC.
 *
 * Bridges Linux f_uac2 capture (host -> Walkman, interleaved stereo S32_LE) directly to
 * hw:imxaudiocxd3778,0 (bit-perfect) or through capstan-dsp (--dsp).
 *
 * Sample-rate tracking:
 *   Watches the UAC2 gadget card's "Capture Rate" PCM kcontrol (SNDRV_CTL_ELEM_IFACE_PCM) via ALSA
 *   ctl event subscription. When the host is idle (rate == 0) the playback device is closed so the
 *   DAC is free for local playback and CPU sleeps on poll(). When the host starts streaming or
 *   changes sample rate (44.1..192 kHz), MPD is paused (unless --no-pause-mpd) and both streams
 *   open at the exact native sample rate with zero resampling. The pause is fail-safe: if MPD is
 *   contacted but cannot be confirmed paused or stopped, the DAC is not opened. Opening the
 *   playback device goes through capstan-audio-route (apply on /run/capstan/audio.sock, or
 *   CAPSTAN_AUDIO_SOCKET) so the current route, user mute and safe-start volume are honoured;
 *   the DAC is never opened at a hardware volume above the stored user volume.
 *
 * Clock matching:
 *   When mainline f_uac2 exposes "Capture Pitch 1000000" (asynchronous USB sync), the bridge
 *   watches total queued frames and nudges USB feedback by +/-0.01% steps (+/-100 ppm) so the
 *   host paces itself to the Walkman's crystal with zero dropped/inserted frames and zero
 *   resampling. When running in adaptive USB mode (no Capture Pitch control), samples pass
 *   bit-for-bit unchanged inside [low_water, high_water] and a single frame is inserted or
 *   dropped at the quietest point only if crystal drift reaches a watermark (disabled for DSD).
 *
 * DoP (DSD over PCM):
 *   On 176.4 kHz (DSD64) and 352.8 kHz (DSD128) bit-perfect streams (--dop auto, default),
 *   alternating 0x05/0xFA markers are detected across 8 periods before opening the DAC so DoP
 *   never plays as PCM noise, then unpacked into native SND_PCM_FORMAT_DSD_U32_LE at rate/2
 *   (88.2 / 176.4 kHz ALSA frame rate for CXD3778GF).
 */
#define _GNU_SOURCE
#include <alsa/asoundlib.h>
#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

#define DEFAULT_PLAYBACK "hw:imxaudiocxd3778,0"
#define DEFAULT_DSP_BIN "/usr/bin/capstan-dsp"
#define DEFAULT_STATUS "/run/capstan/usb-dac.json"
#define DEFAULT_CARDS_PATH "/proc/asound/cards"
#define DEFAULT_AUDIO_SOCK "/run/capstan/audio.sock"
#define DEFAULT_FALLBACK_RATE 48000u
#define CHANNELS 2u
#define FRAME_BYTES (CHANNELS * sizeof(int32_t))
#define MAX_PERIOD_FRAMES 8192u

static volatile sig_atomic_t g_stop;

static void on_sig(int s)
{
	(void)s;
	g_stop = 1;
}

static void logmsg(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	fputs("capstan-uac2-bridge: ", stderr);
	vfprintf(stderr, fmt, ap);
	fputc('\n', stderr);
	va_end(ap);
}

typedef struct {
	const char *capture;       /* NULL = auto-detect UAC2 card */
	const char *playback;
	const char *status_path;
	const char *raw_in;        /* host-test raw S32_LE stereo input file */
	const char *raw_out;       /* host-test raw S32_LE stereo output file */
	unsigned fixed_rate;       /* 0 = track "Capture Rate" kcontrol */
	unsigned fallback_rate;    /* used when card has no "Capture Rate" kcontrol */
	unsigned period_ms;
	unsigned period_frames;    /* 0 = derive from period_ms & rate */
	unsigned buffer_periods;
	bool use_dsp;
	bool drift_auto;
	bool dop_auto;
	bool pause_mpd;
	bool prepare_dac;      /* honour capstan-audio-route before opening the DAC */
	bool once;
} config_t;

typedef struct {
	const char *state;
	const char *format;    /* "pcm" or "dsd_native" */
	const char *sync;      /* "async" or "adaptive" */
	unsigned rate;         /* Hz (DSD bit rate when format is dsd_native) */
	unsigned bits;         /* 32 for PCM, 1 for DSD */
	int pitch_ppm;         /* -100, 0, +100 when async feedback is active */
	uint64_t frames;
	uint64_t xruns;
	uint64_t drift_inserts;
	uint64_t drift_drops;
} stats_t;

/* JSON string escape for status file fields (device names, state). */
static void json_str(FILE *f, const char *s)
{
	fputc('"', f);
	for (; s && *s; s++) {
		unsigned char c = (unsigned char)*s;
		if (c == '"' || c == '\\') {
			fputc('\\', f);
			fputc(c, f);
		} else if (c < 0x20) {
			fprintf(f, "\\u%04x", c);
		} else {
			fputc(c, f);
		}
	}
	fputc('"', f);
}

static void write_status(const config_t *cfg, const char *cap_dev, const stats_t *st)
{
	if (!cfg->status_path || !cfg->status_path[0])
		return;
	char tmp[512];
	int n = snprintf(tmp, sizeof tmp, "%s.tmp.%ld", cfg->status_path, (long)getpid());
	if (n < 0 || (size_t)n >= sizeof tmp)
		return;
	FILE *f = fopen(tmp, "w");
	if (!f)
		return;
	fprintf(f, "{\"state\":");
	json_str(f, st->state ? st->state : "unknown");
	fprintf(f, ",\"format\":");
	json_str(f, st->format ? st->format : "pcm");
	fprintf(f, ",\"sync\":");
	json_str(f, st->sync ? st->sync : "adaptive");
	fprintf(f, ",\"rate\":%u,\"channels\":%u,\"bits\":%u,\"pitch_ppm\":%d,\"capture\":",
		st->rate, CHANNELS, st->bits ? st->bits : 32u, st->pitch_ppm);
	json_str(f, cap_dev ? cap_dev : "");
	fprintf(f, ",\"playback\":");
	json_str(f, cfg->raw_out ? cfg->raw_out : cfg->playback);
	fprintf(f, ",\"dsp\":%s,\"drift\":%s,\"frames\":%llu,\"xruns\":%llu,"
		   "\"drift_inserts\":%llu,\"drift_drops\":%llu,\"pid\":%ld}\n",
		cfg->use_dsp ? "true" : "false",
		cfg->drift_auto ? "true" : "false",
		(unsigned long long)st->frames,
		(unsigned long long)st->xruns,
		(unsigned long long)st->drift_inserts,
		(unsigned long long)st->drift_drops,
		(long)getpid());
	if (fclose(f) == 0) {
		chmod(tmp, 0644);
		if (rename(tmp, cfg->status_path) != 0)
			unlink(tmp);
	} else {
		unlink(tmp);
	}
}

/* Scan /proc/asound/cards (or CAPSTAN_ASOUND_CARDS) for a UAC2 gadget card and return its ALSA id. */
static int find_uac2_card_in(const char *cards_path, char *id_out, size_t id_sz)
{
	FILE *f = fopen(cards_path, "r");
	if (!f)
		return -1;
	char line[256];
	int found = -1;
	while (fgets(line, sizeof line, f)) {
		/* Header line looks like: " 2 [UAC2Gadget     ]: UAC2_Gadget - UAC2_Gadget" */
		char *lb = strchr(line, '[');
		char *rb = lb ? strchr(lb + 1, ']') : NULL;
		if (!lb || !rb)
			continue;
		if (!strstr(line, "UAC2"))
			continue;
		char *s = lb + 1;
		char *e = rb;
		while (s < e && isspace((unsigned char)*s))
			s++;
		while (e > s && isspace((unsigned char)e[-1]))
			e--;
		size_t len = (size_t)(e - s);
		if (len == 0 || len >= id_sz)
			continue;
		memcpy(id_out, s, len);
		id_out[len] = '\0';
		found = 0;
		break;
	}
	fclose(f);
	return found;
}

static int find_uac2_card(char *id_out, size_t id_sz)
{
	const char *p = getenv("CAPSTAN_ASOUND_CARDS");
	return find_uac2_card_in((p && p[0]) ? p : DEFAULT_CARDS_PATH, id_out, id_sz);
}

/* Compute a clean period size in frames (multiple of 32, clamped to [64, MAX_PERIOD_FRAMES]). */
static unsigned choose_period_frames(const config_t *cfg, unsigned rate)
{
	unsigned f = cfg->period_frames;
	if (f == 0) {
		unsigned ms = cfg->period_ms ? cfg->period_ms : 5u;
		f = (rate * ms + 500u) / 1000u;
	}
	f = (f + 31u) & ~31u;
	if (f < 64u)
		f = 64u;
	if (f > MAX_PERIOD_FRAMES)
		f = MAX_PERIOD_FRAMES;
	return f;
}

/* ---- MPD pause (fail-safe) and capstan-audio-route prepare ---- */

static int mpd_read_line(int fd, char *buf, size_t sz)
{
	size_t n = 0;
	while (n + 1 < sz) {
		ssize_t r = read(fd, buf + n, 1);
		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0) {
			buf[n] = 0;
			return (r == 0 && n) ? (int)n : -1;
		}
		if (buf[n] == '\n') {
			buf[n] = 0;
			if (n && buf[n - 1] == '\r')
				buf[n - 1] = 0;
			return (int)n;
		}
		n++;
	}
	buf[sz - 1] = 0;
	return -1;
}

static int mpd_write_all(int fd, const char *msg)
{
	size_t off = 0, len = strlen(msg);
	while (off < len) {
		ssize_t w = write(fd, msg + off, len - off);
		if (w < 0 && errno == EINTR)
			continue;
		if (w <= 0)
			return -1;
		off += (size_t)w;
	}
	return 0;
}

/* Read an MPD response: lines until OK or ACK. Optional body collects the non-OK lines. */
static int mpd_read_ok(int fd, char *body, size_t body_sz)
{
	if (body && body_sz)
		body[0] = 0;
	char line[256];
	for (;;) {
		if (mpd_read_line(fd, line, sizeof line) < 0)
			return -1;
		if (!strncmp(line, "OK", 2) && (line[2] == 0 || line[2] == ' '))
			return 0;
		if (!strncmp(line, "ACK", 3))
			return -1;
		if (body && body_sz > 1) {
			size_t used = strlen(body);
			if (used + 1 < body_sz)
				snprintf(body + used, body_sz - used, "%s\n", line);
		}
	}
}

/* Connect to MPD: CAPSTAN_MPD_SOCKET if set, otherwise TCP CAPSTAN_MPD_HOST:PORT
 * (default 127.0.0.1:6600). 0.25 s I/O timeout. Returns fd or -1. */
static int mpd_connect(void)
{
	int fd = -1;
	const char *sock = getenv("CAPSTAN_MPD_SOCKET");
	struct timeval tv = {0, 250000};
	if (sock && sock[0]) {
		fd = socket(AF_UNIX, SOCK_STREAM, 0);
		if (fd < 0)
			return -1;
		setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
		setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
		struct sockaddr_un un;
		memset(&un, 0, sizeof un);
		un.sun_family = AF_UNIX;
		if (strlen(sock) >= sizeof un.sun_path) {
			close(fd);
			return -1;
		}
		memcpy(un.sun_path, sock, strlen(sock) + 1);
		if (connect(fd, (struct sockaddr *)&un, sizeof un) < 0) {
			close(fd);
			return -1;
		}
		return fd;
	}
	const char *host = getenv("CAPSTAN_MPD_HOST");
	const char *port_s = getenv("CAPSTAN_MPD_PORT");
	unsigned port = (port_s && port_s[0]) ? (unsigned)strtoul(port_s, NULL, 10) : 6600u;
	if (!host || !host[0])
		host = "127.0.0.1";
	fd = socket(AF_INET, SOCK_STREAM, 0);
	if (fd < 0)
		return -1;
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
	setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
	struct sockaddr_in in;
	memset(&in, 0, sizeof in);
	in.sin_family = AF_INET;
	in.sin_port = htons((uint16_t)port);
	if (inet_pton(AF_INET, host, &in.sin_addr) != 1) {
		close(fd);
		return -1;
	}
	if (connect(fd, (struct sockaddr *)&in, sizeof in) < 0) {
		close(fd);
		return -1;
	}
	return fd;
}

/*
 * Pause MPD so it releases hw:imxaudiocxd3778,0.
 * Returns 0 if MPD is paused or already not playing, or if nothing is listening
 * (the DAC is free). Returns -1 if MPD was contacted but pause could not be
 * confirmed: the caller must not open the DAC.
 */
static int pause_mpd_once(void)
{
	int fd = mpd_connect();
	if (fd < 0)
		return 0;  /* MPD not running: nothing to pause */
	char greet[256], body[1024];
	if (mpd_read_line(fd, greet, sizeof greet) < 0 || strncmp(greet, "OK MPD", 6) != 0) {
		logmsg("MPD greeting not confirmed; not opening the DAC");
		close(fd);
		return -1;
	}
	if (mpd_write_all(fd, "status\n") < 0 || mpd_read_ok(fd, body, sizeof body) < 0) {
		logmsg("MPD status failed; not opening the DAC");
		close(fd);
		return -1;
	}
	if (strstr(body, "state: play")) {
		if (mpd_write_all(fd, "pause 1\n") < 0 || mpd_read_ok(fd, NULL, 0) < 0) {
			logmsg("MPD pause was not acknowledged; not opening the DAC");
			close(fd);
			return -1;
		}
		if (mpd_write_all(fd, "status\n") < 0 || mpd_read_ok(fd, body, sizeof body) < 0
		    || strstr(body, "state: play")) {
			logmsg("MPD still reported state play after pause; not opening the DAC");
			close(fd);
			return -1;
		}
	}
	mpd_write_all(fd, "close\n");
	close(fd);
	return 0;
}

/* Minimal top-level (or in-scope) JSON key lookup. The first "key": after `json` is used. */
static const char *json_find_key(const char *json, const char *key)
{
	char pat[64];
	int n = snprintf(pat, sizeof pat, "\"%s\"", key);
	if (n < 0 || (size_t)n >= sizeof pat)
		return NULL;
	const char *p = json;
	while ((p = strstr(p, pat))) {
		const char *q = p + (size_t)n;
		while (*q == ' ' || *q == '\t' || *q == '\n')
			q++;
		if (*q == ':') {
			q++;
			while (*q == ' ' || *q == '\t' || *q == '\n')
				q++;
			return q;
		}
		p++;
	}
	return NULL;
}

/* Prefer the "wired" object when present, so Bluetooth top-level volume is not used. */
static const char *json_scope_wired(const char *json)
{
	const char *w = json_find_key(json, "wired");
	if (w && *w == '{')
		return w;
	return json;
}

static int json_int(const char *json, const char *key, int *out)
{
	const char *p = json_find_key(json, key);
	if (!p || (*p != '-' && !isdigit((unsigned char)*p)))
		return -1;
	*out = atoi(p);
	return 0;
}

static int json_bool(const char *json, const char *key, int *out)
{
	const char *p = json_find_key(json, key);
	if (!p)
		return -1;
	if (!strncmp(p, "true", 4)) {
		*out = 1;
		return 0;
	}
	if (!strncmp(p, "false", 5)) {
		*out = 0;
		return 0;
	}
	return -1;
}

static int audio_sock_request(const char *req, char *reply, size_t reply_sz)
{
	const char *path = getenv("CAPSTAN_AUDIO_SOCKET");
	if (!path || !path[0])
		path = DEFAULT_AUDIO_SOCK;
	int fd = socket(AF_UNIX, SOCK_STREAM, 0);
	if (fd < 0)
		return -1;
	struct timeval tv = {1, 0};
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
	setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
	struct sockaddr_un un;
	memset(&un, 0, sizeof un);
	un.sun_family = AF_UNIX;
	if (strlen(path) >= sizeof un.sun_path) {
		close(fd);
		return -1;
	}
	memcpy(un.sun_path, path, strlen(path) + 1);
	if (connect(fd, (struct sockaddr *)&un, sizeof un) < 0) {
		close(fd);
		return -1;
	}
	if (mpd_write_all(fd, req) < 0) {
		close(fd);
		return -1;
	}
	size_t n = 0;
	while (n + 1 < reply_sz) {
		ssize_t r = read(fd, reply + n, reply_sz - 1 - n);
		if (r < 0 && errno == EINTR)
			continue;
		if (r < 0) {
			close(fd);
			return -1;
		}
		if (r == 0)
			break;
		n += (size_t)r;
		reply[n] = 0;
		if (strchr(reply, '\n'))
			break;
	}
	close(fd);
	reply[n] = 0;
	return n > 0 ? 0 : -1;
}

/*
 * Ask capstan-audio-route to apply the current route (safe-start cap, mute, jack
 * path) and refuse to open the DAC if hardware volume would be above user volume.
 */
static int prepare_dac_route(void)
{
	char reply[4096];
	const char *path = getenv("CAPSTAN_AUDIO_SOCKET");
	if (!path || !path[0])
		path = DEFAULT_AUDIO_SOCK;
	if (audio_sock_request("{\"cmd\":\"apply\",\"reason\":\"uac2-bridge\"}\n", reply, sizeof reply) < 0) {
		logmsg("capstan-audio-route apply failed on %s; not opening the DAC at an unknown volume", path);
		return -1;
	}
	int ok = 1;
	if (json_bool(reply, "ok", &ok) == 0 && !ok) {
		logmsg("capstan-audio-route apply returned ok=false; not opening the DAC");
		return -1;
	}
	const char *scope = json_scope_wired(reply);
	int user_vol = -1, hw_vol = -1, muted = 0;
	if (json_int(scope, "user_volume", &user_vol) < 0) {
		logmsg("capstan-audio-route reply lacked user_volume; not opening the DAC");
		return -1;
	}
	json_int(scope, "volume", &hw_vol);
	json_bool(scope, "muted", &muted);
	if (hw_vol > user_vol) {
		logmsg("DAC volume %d is above user volume %d; not opening", hw_vol, user_vol);
		return -1;
	}
	logmsg("audio-route ready user_volume=%d volume=%d muted=%d", user_vol, hw_vol, muted);
	return 0;
}

static int maybe_pause_mpd(const config_t *cfg)
{
	if (!cfg->pause_mpd)
		return 0;
	if (pause_mpd_once() < 0)
		return -1;
	return 0;
}

static int maybe_prepare_dac(const config_t *cfg)
{
	if (!cfg->prepare_dac)
		return 0;
	/* Host raw-out tests skip this unless a test socket is provided. */
	if (cfg->raw_out && !(getenv("CAPSTAN_AUDIO_SOCKET") && getenv("CAPSTAN_AUDIO_SOCKET")[0]))
		return 0;
	return prepare_dac_route();
}

/*
 * Adaptive drift adjustment for stereo S32_LE frames.
 *   adj ==  0: untouched (100% bit-exact).
 *   adj == -1: drop 1 frame at the quietest/lowest-slope point in [1 .. nframes-2].
 *   adj == +1: insert 1 linearly interpolated frame at the quietest/lowest-slope point
 *              (buf must have room for nframes + 1 frames).
 * Returns the new frame count.
 */
static size_t apply_drift_adjust(int32_t *buf, size_t nframes, int adj)
{
	if (adj == 0 || nframes < 4)
		return nframes;

	size_t best = nframes / 2;
	uint64_t best_cost = UINT64_MAX;
	for (size_t i = 1; i + 1 < nframes; i++) {
		int64_t l0 = buf[(i - 1) * 2], r0 = buf[(i - 1) * 2 + 1];
		int64_t l1 = buf[i * 2],       r1 = buf[i * 2 + 1];
		int64_t l2 = buf[(i + 1) * 2], r2 = buf[(i + 1) * 2 + 1];
		uint64_t dl = (uint64_t)(llabs(l1 - l0) + llabs(l2 - l1));
		uint64_t dr = (uint64_t)(llabs(r1 - r0) + llabs(r2 - r1));
		uint64_t amp = (uint64_t)(llabs(l1) + llabs(r1));
		/* Prefer small sample-to-sample slope and low amplitude (near zero crossings). */
		uint64_t cost = dl + dr + (amp >> 2);
		if (cost < best_cost) {
			best_cost = cost;
			best = i;
			if (cost == 0)
				break;
		}
	}

	if (adj < 0) {
		memmove(&buf[best * 2], &buf[(best + 1) * 2], (nframes - best - 1) * FRAME_BYTES);
		return nframes - 1;
	}

	/* adj > 0: insert midpoint between best and best + 1 */
	int64_t ml = ((int64_t)buf[best * 2] + (int64_t)buf[(best + 1) * 2]) / 2;
	int64_t mr = ((int64_t)buf[best * 2 + 1] + (int64_t)buf[(best + 1) * 2 + 1]) / 2;
	memmove(&buf[(best + 2) * 2], &buf[(best + 1) * 2], (nframes - best - 1) * FRAME_BYTES);
	buf[(best + 1) * 2]     = (int32_t)ml;
	buf[(best + 1) * 2 + 1] = (int32_t)mr;
	return nframes + 1;
}

/* ---- DoP (DSD over PCM) detection & native DSD_U32_LE unpacking ---- */

static bool dop_rate_eligible(unsigned rate)
{
	return rate == 176400u || rate == 352800u;
}

/*
 * Check whether an S32_LE stereo period carries DoP markers: bits [31:24] in every frame
 * alternate 0x05 / 0xFA and match across L and R channels. Requires >= 32 frames.
 */
static bool dop_check_period(const int32_t *s, size_t frames, uint8_t *last_marker)
{
	if (frames < 32)
		return false;
	uint8_t prev = *last_marker;
	for (size_t i = 0; i < 32; i++) {
		uint8_t ml = (uint8_t)(((uint32_t)s[i * 2] >> 24) & 0xffu);
		uint8_t mr = (uint8_t)(((uint32_t)s[i * 2 + 1] >> 24) & 0xffu);
		if ((ml != 0x05u && ml != 0xFAu) || mr != ml) {
			*last_marker = 0;
			return false;
		}
		if (i > 0 && ml == prev) {
			*last_marker = 0;
			return false;
		}
		prev = ml;
	}
	*last_marker = (uint8_t)(((uint32_t)s[(frames - 1) * 2] >> 24) & 0xffu);
	return true;
}

/*
 * Unpack pairs of DoP S32_LE stereo frames into stereo DSD_U32_LE frames (oldest byte in MSB):
 * each S32_LE DoP sample carries 16 DSD bits in bits [23:8]. Carries an odd half-frame across
 * calls via *have_half / *hl / *hr. Safe for in-place use (out == in).
 */
static size_t dop_unpack_u32(const int32_t *in, size_t in_frames, int32_t *out,
			     bool *have_half, uint32_t *hl, uint32_t *hr)
{
	size_t o = 0;
	for (size_t i = 0; i < in_frames; i++) {
		uint32_t l = ((uint32_t)in[i * 2] >> 8) & 0xffffu;
		uint32_t r = ((uint32_t)in[i * 2 + 1] >> 8) & 0xffffu;
		if (!*have_half) {
			*hl = l;
			*hr = r;
			*have_half = true;
		} else {
			out[o * 2] = (int32_t)((*hl << 16) | l);
			out[o * 2 + 1] = (int32_t)((*hr << 16) | r);
			o++;
			*have_half = false;
		}
	}
	return o;
}

/*
 * Hysteresis controller for async USB feedback ("Capture Pitch 1000000"):
 *   +1 -> +0.01% (ask host to send faster; queue below target - win)
 *   -1 -> -0.01% (ask host to send slower; queue above target + win)
 *    0 -> nominal (inside target +/- win/2)
 */
static int pitch_decide(long queue_frames, long target_frames, long win_frames, int cur_step)
{
	if (win_frames < 1)
		win_frames = 1;
	if (queue_frames > target_frames + win_frames)
		return -1;
	if (queue_frames < target_frames - win_frames)
		return 1;
	if (queue_frames > target_frames - win_frames / 2 &&
	    queue_frames < target_frames + win_frames / 2)
		return 0;
	return cur_step;
}

/* ---- Sink abstraction: ALSA playback PCM, capstan-dsp pipe, or raw output file ---- */

typedef struct {
	snd_pcm_t *pcm;
	int fd;
	pid_t child;
	snd_pcm_uframes_t period_frames;
	snd_pcm_uframes_t buffer_frames;
} sink_t;

static int open_alsa_pcm_fmt(snd_pcm_t **out, const char *dev, snd_pcm_stream_t stream,
			     snd_pcm_format_t fmt, unsigned rate,
			     snd_pcm_uframes_t *period_io, snd_pcm_uframes_t *buf_io)
{
	snd_pcm_t *h = NULL;
	int err = snd_pcm_open(&h, dev, stream, 0);
	if (err < 0)
		return err;

	snd_pcm_hw_params_t *hw;
	snd_pcm_hw_params_alloca(&hw);
	if ((err = snd_pcm_hw_params_any(h, hw)) < 0 ||
	    (err = snd_pcm_hw_params_set_access(h, hw, SND_PCM_ACCESS_RW_INTERLEAVED)) < 0 ||
	    (err = snd_pcm_hw_params_set_format(h, hw, fmt)) < 0 ||
	    (err = snd_pcm_hw_params_set_channels(h, hw, CHANNELS)) < 0) {
		snd_pcm_close(h);
		return err;
	}
	unsigned actual_rate = rate;
	if ((err = snd_pcm_hw_params_set_rate_near(h, hw, &actual_rate, 0)) < 0) {
		snd_pcm_close(h);
		return err;
	}
	if (actual_rate != rate) {
		logmsg("%s: requested %u Hz, device offered %u Hz", dev, rate, actual_rate);
		snd_pcm_close(h);
		return -EINVAL;
	}
	snd_pcm_uframes_t p = *period_io;
	snd_pcm_uframes_t b = *buf_io;
	if ((err = snd_pcm_hw_params_set_period_size_near(h, hw, &p, 0)) < 0 ||
	    (err = snd_pcm_hw_params_set_buffer_size_near(h, hw, &b)) < 0 ||
	    (err = snd_pcm_hw_params(h, hw)) < 0) {
		snd_pcm_close(h);
		return err;
	}

	snd_pcm_sw_params_t *sw;
	snd_pcm_sw_params_alloca(&sw);
	if (snd_pcm_sw_params_current(h, sw) == 0) {
		snd_pcm_sw_params_set_avail_min(h, sw, p);
		if (stream == SND_PCM_STREAM_PLAYBACK) {
			snd_pcm_uframes_t start_th = b / 2;
			if (start_th < p)
				start_th = p;
			if (start_th > b)
				start_th = b;
			snd_pcm_sw_params_set_start_threshold(h, sw, start_th);
		}
		snd_pcm_sw_params(h, sw);
	}

	*period_io = p;
	*buf_io = b;
	*out = h;
	return 0;
}

static int open_alsa_pcm(snd_pcm_t **out, const char *dev, snd_pcm_stream_t stream,
			 unsigned rate, snd_pcm_uframes_t *period_io, snd_pcm_uframes_t *buf_io)
{
	return open_alsa_pcm_fmt(out, dev, stream, SND_PCM_FORMAT_S32_LE, rate, period_io, buf_io);
}

static int sink_open_fmt(sink_t *s, const config_t *cfg, snd_pcm_format_t fmt, unsigned rate,
			 snd_pcm_uframes_t period_frames, snd_pcm_uframes_t buffer_frames)
{
	memset(s, 0, sizeof *s);
	s->fd = -1;
	s->child = -1;
	s->period_frames = period_frames;
	s->buffer_frames = buffer_frames;

	if (cfg->use_dsp && fmt == SND_PCM_FORMAT_S32_LE) {
		int pfd[2];
		if (pipe(pfd) < 0)
			return -errno;
		pid_t pid = fork();
		if (pid < 0) {
			int e = errno;
			close(pfd[0]);
			close(pfd[1]);
			return -e;
		}
		if (pid == 0) {
			if (dup2(pfd[0], STDIN_FILENO) < 0)
				_exit(126);
			close(pfd[0]);
			close(pfd[1]);
			const char *bin = getenv("CAPSTAN_DSP_BIN");
			if (!bin || !bin[0])
				bin = DEFAULT_DSP_BIN;
			char rstr[32];
			snprintf(rstr, sizeof rstr, "%u", rate);
			if (cfg->raw_out) {
				int ofd = open(cfg->raw_out, O_WRONLY | O_CREAT | O_TRUNC, 0644);
				if (ofd < 0 || dup2(ofd, STDOUT_FILENO) < 0)
					_exit(126);
				if (ofd != STDOUT_FILENO)
					close(ofd);
				execlp(bin, bin, "--rate", rstr, "--format", "32", "--stdout", (char *)NULL);
			} else {
				execlp(bin, bin, "--rate", rstr, "--format", "32", "--device", cfg->playback, (char *)NULL);
			}
			_exit(127);
		}
		close(pfd[0]);
		s->fd = pfd[1];
		s->child = pid;
		return 0;
	}

	if (cfg->raw_out) {
		int fd = open(cfg->raw_out, O_WRONLY | O_CREAT | O_TRUNC, 0644);
		if (fd < 0)
			return -errno;
		s->fd = fd;
		return 0;
	}

	return open_alsa_pcm_fmt(&s->pcm, cfg->playback, SND_PCM_STREAM_PLAYBACK,
				 fmt, rate, &s->period_frames, &s->buffer_frames);
}

static int sink_open(sink_t *s, const config_t *cfg, unsigned rate,
		     snd_pcm_uframes_t period_frames, snd_pcm_uframes_t buffer_frames)
{
	return sink_open_fmt(s, cfg, SND_PCM_FORMAT_S32_LE, rate, period_frames, buffer_frames);
}

static void sink_close(sink_t *s)
{
	if (s->pcm) {
		snd_pcm_drop(s->pcm);
		snd_pcm_close(s->pcm);
		s->pcm = NULL;
	}
	if (s->fd >= 0) {
		close(s->fd);
		s->fd = -1;
	}
	if (s->child > 0) {
		int status = 0;
		for (int i = 0; i < 40; i++) {
			pid_t r = waitpid(s->child, &status, WNOHANG);
			if (r == s->child || r < 0) {
				s->child = -1;
				break;
			}
			usleep(25000);
		}
		if (s->child > 0) {
			kill(s->child, SIGTERM);
			waitpid(s->child, &status, 0);
			s->child = -1;
		}
	}
}

static int write_all(int fd, const void *buf, size_t len)
{
	const uint8_t *p = (const uint8_t *)buf;
	while (len > 0) {
		ssize_t w = write(fd, p, len);
		if (w < 0) {
			if (errno == EINTR)
				continue;
			return -errno;
		}
		p += (size_t)w;
		len -= (size_t)w;
	}
	return 0;
}

static int sink_write(sink_t *s, const int32_t *buf, size_t nframes, uint64_t *xruns)
{
	if (s->fd >= 0)
		return write_all(s->fd, buf, nframes * FRAME_BYTES);

	size_t done = 0;
	while (done < nframes && !g_stop) {
		snd_pcm_sframes_t w = snd_pcm_writei(s->pcm, buf + done * CHANNELS, nframes - done);
		if (w == -EPIPE) {
			(*xruns)++;
			if (snd_pcm_prepare(s->pcm) < 0)
				return -EPIPE;
			continue;
		}
		if (w == -ESTRPIPE) {
			while ((w = snd_pcm_resume(s->pcm)) == -EAGAIN && !g_stop)
				usleep(10000);
			if (w < 0 && snd_pcm_prepare(s->pcm) < 0)
				return (int)w;
			continue;
		}
		if (w < 0)
			return (int)w;
		done += (size_t)w;
	}
	return 0;
}

/* ---- UAC2 "Capture Rate" & "Capture Pitch 1000000" ALSA kcontrol watcher ---- */

typedef struct {
	snd_ctl_t *ctl;
	snd_ctl_elem_id_t *rate_id;
	snd_ctl_elem_id_t *pitch_id;
	bool has_rate_ctl;
	bool has_pitch_ctl;
} uac2_ctl_t;

static void ctl_close(uac2_ctl_t *c)
{
	if (c->rate_id) {
		snd_ctl_elem_id_free(c->rate_id);
		c->rate_id = NULL;
	}
	if (c->pitch_id) {
		snd_ctl_elem_id_free(c->pitch_id);
		c->pitch_id = NULL;
	}
	if (c->ctl) {
		snd_ctl_close(c->ctl);
		c->ctl = NULL;
	}
	c->has_rate_ctl = false;
	c->has_pitch_ctl = false;
}

static int ctl_open(uac2_ctl_t *c, const char *card_ctl)
{
	memset(c, 0, sizeof *c);
	int err = snd_ctl_open(&c->ctl, card_ctl, SND_CTL_NONBLOCK);
	if (err < 0)
		return err;

	snd_ctl_elem_id_malloc(&c->rate_id);
	snd_ctl_elem_id_malloc(&c->pitch_id);
	if (!c->rate_id || !c->pitch_id) {
		ctl_close(c);
		return -ENOMEM;
	}
	snd_ctl_elem_id_set_interface(c->rate_id, SND_CTL_ELEM_IFACE_PCM);
	snd_ctl_elem_id_set_device(c->rate_id, 0);
	snd_ctl_elem_id_set_subdevice(c->rate_id, 0);
	snd_ctl_elem_id_set_name(c->rate_id, "Capture Rate");

	snd_ctl_elem_info_t *info;
	snd_ctl_elem_info_alloca(&info);
	snd_ctl_elem_info_set_id(info, c->rate_id);
	if (snd_ctl_elem_info(c->ctl, info) == 0) {
		snd_ctl_elem_info_get_id(info, c->rate_id);
		c->has_rate_ctl = true;
		snd_ctl_subscribe_events(c->ctl, 1);
	}

	snd_ctl_elem_id_set_interface(c->pitch_id, SND_CTL_ELEM_IFACE_PCM);
	snd_ctl_elem_id_set_device(c->pitch_id, 0);
	snd_ctl_elem_id_set_subdevice(c->pitch_id, 0);
	snd_ctl_elem_id_set_name(c->pitch_id, "Capture Pitch 1000000");
	snd_ctl_elem_info_set_id(info, c->pitch_id);
	if (snd_ctl_elem_info(c->ctl, info) == 0) {
		snd_ctl_elem_info_get_id(info, c->pitch_id);
		c->has_pitch_ctl = true;
	}
	return 0;
}

/* Set async USB feedback pitch step: +1 = +0.01% (+100 ppm), -1 = -0.01% (-100 ppm), 0 = nominal. */
static int ctl_set_pitch_step(uac2_ctl_t *c, int step)
{
	if (!c || !c->ctl || !c->has_pitch_ctl)
		return -ENOENT;
	if (step > 1)
		step = 1;
	else if (step < -1)
		step = -1;
	snd_ctl_elem_value_t *val;
	snd_ctl_elem_value_alloca(&val);
	snd_ctl_elem_value_set_id(val, c->pitch_id);
	snd_ctl_elem_value_set_integer(val, 0, 1000000L + 100L * (long)step);
	return snd_ctl_elem_write(c->ctl, val);
}

static int ctl_read_rate(uac2_ctl_t *c, unsigned *rate_out)
{
	if (!c->has_rate_ctl)
		return -ENOENT;
	snd_ctl_elem_value_t *val;
	snd_ctl_elem_value_alloca(&val);
	snd_ctl_elem_value_set_id(val, c->rate_id);
	int err = snd_ctl_elem_read(c->ctl, val);
	if (err < 0)
		return err;
	long v = snd_ctl_elem_value_get_integer(val, 0);
	*rate_out = (v > 0) ? (unsigned)v : 0u;
	return 0;
}

/* Drain pending ctl events; return 1 if rate changed/notified, 0 if no change, <0 on disconnect. */
static int ctl_poll_events(uac2_ctl_t *c, int timeout_ms)
{
	if (!c->ctl || !c->has_rate_ctl)
		return 0;
	int nfds = snd_ctl_poll_descriptors_count(c->ctl);
	if (nfds <= 0 || nfds > 8)
		return 0;
	struct pollfd pfds[8];
	int n = snd_ctl_poll_descriptors(c->ctl, pfds, (unsigned)nfds);
	if (n <= 0)
		return 0;
	int r = poll(pfds, (nfds_t)n, timeout_ms);
	if (r < 0)
		return (errno == EINTR) ? 0 : -errno;
	if (r == 0)
		return 0;

	unsigned short revents = 0;
	snd_ctl_poll_descriptors_revents(c->ctl, pfds, (unsigned)n, &revents);
	if (revents & (POLLERR | POLLHUP | POLLNVAL))
		return -ENODEV;
	if (!(revents & POLLIN))
		return 0;

	int changed = 0;
	snd_ctl_event_t *ev;
	snd_ctl_event_alloca(&ev);
	while (snd_ctl_read(c->ctl, ev) > 0) {
		if (snd_ctl_event_get_type(ev) == SND_CTL_EVENT_ELEM) {
			unsigned mask = snd_ctl_event_elem_get_mask(ev);
			if (mask == SND_CTL_EVENT_MASK_REMOVE)
				return -ENODEV;
			if (mask & SND_CTL_EVENT_MASK_VALUE)
				changed = 1;
		}
	}
	return changed;
}

/* Extract the ALSA ctl name ("hw:CARD") from a PCM name like "hw:UAC2Gadget,0" or "plughw:2,0". */
static void pcm_to_ctl_name(const char *pcm_dev, char *ctl_out, size_t ctl_sz)
{
	const char *colon = strchr(pcm_dev, ':');
	if (!colon) {
		snprintf(ctl_out, ctl_sz, "%s", pcm_dev);
		return;
	}
	const char *card = colon + 1;
	const char *comma = strchr(card, ',');
	size_t len = comma ? (size_t)(comma - card) : strlen(card);
	if (len + 4 >= ctl_sz)
		len = ctl_sz - 4;
	snprintf(ctl_out, ctl_sz, "hw:%.*s", (int)len, card);
}

/* ---- Raw-file bridge mode (used by host tests without USB hardware) ---- */

static int run_raw_mode(const config_t *cfg)
{
	unsigned rate = cfg->fixed_rate ? cfg->fixed_rate : cfg->fallback_rate;
	unsigned pframes = choose_period_frames(cfg, rate);
	stats_t st = {.state = "streaming", .format = "pcm", .sync = "adaptive", .rate = rate, .bits = 32};

	if (maybe_pause_mpd(cfg) < 0)
		return 1;
	if (maybe_prepare_dac(cfg) < 0)
		return 1;

	int ifd = open(cfg->raw_in, O_RDONLY);
	if (ifd < 0) {
		logmsg("open %s: %s", cfg->raw_in, strerror(errno));
		return 1;
	}

	sink_t sink;
	int err = sink_open(&sink, cfg, rate, pframes, pframes * cfg->buffer_periods);
	if (err < 0) {
		logmsg("open sink: %s", strerror(-err));
		close(ifd);
		return 1;
	}
	write_status(cfg, cfg->raw_in, &st);

	int32_t *buf = malloc((size_t)(pframes + 1) * FRAME_BYTES);
	if (!buf) {
		sink_close(&sink);
		close(ifd);
		return 1;
	}

	bool check_dop = cfg->dop_auto && !cfg->use_dsp && dop_rate_eligible(rate);
	bool dop = false, have_half = false;
	uint8_t dop_last = 0;
	uint32_t hl = 0, hr = 0;
	int rc = 0;
	while (!g_stop) {
		size_t want = (size_t)pframes * FRAME_BYTES;
		size_t got = 0;
		while (got < want) {
			ssize_t r = read(ifd, (uint8_t *)buf + got, want - got);
			if (r < 0 && errno == EINTR)
				continue;
			if (r < 0) {
				rc = 1;
				break;
			}
			if (r == 0)
				break;
			got += (size_t)r;
		}
		size_t nframes = got / FRAME_BYTES;
		if (nframes == 0)
			break;
		if (check_dop && dop_check_period(buf, nframes, &dop_last)) {
			dop = true;
			st.format = "dsd_native";
			st.rate = rate * 16u;
			st.bits = 1u;
		} else if (dop) {
			dop = false;
			have_half = false;
			st.format = "pcm";
			st.rate = rate;
			st.bits = 32u;
		}
		size_t out_frames = dop ? dop_unpack_u32(buf, nframes, buf, &have_half, &hl, &hr) : nframes;
		if (out_frames == 0)
			continue;
		if (sink_write(&sink, buf, out_frames, &st.xruns) < 0) {
			rc = 1;
			break;
		}
		st.frames += out_frames;
	}

	free(buf);
	sink_close(&sink);
	close(ifd);
	st.state = "stopped";
	write_status(cfg, cfg->raw_in, &st);
	return rc;
}

/* ---- Live ALSA UAC2 -> Walkman DAC streaming session for one active rate ---- */

static int stream_session(const config_t *cfg, const char *cap_dev, uac2_ctl_t *ctl,
			  unsigned rate, stats_t *st)
{
	snd_pcm_uframes_t cap_period = choose_period_frames(cfg, rate);
	snd_pcm_uframes_t cap_buf = cap_period * cfg->buffer_periods;

	if (maybe_pause_mpd(cfg) < 0)
		return 1;
	if (maybe_prepare_dac(cfg) < 0)
		return 1;

	snd_pcm_t *cap = NULL;
	int err = open_alsa_pcm(&cap, cap_dev, SND_PCM_STREAM_CAPTURE, rate, &cap_period, &cap_buf);
	if (err < 0) {
		logmsg("capture %s (%u Hz): %s", cap_dev, rate, snd_strerror(err));
		return err;
	}

	bool use_async = (ctl && ctl->has_pitch_ctl && cfg->drift_auto);
	bool check_dop = (cfg->dop_auto && !cfg->use_dsp && dop_rate_eligible(rate));
	if (ctl && ctl->has_pitch_ctl)
		ctl_set_pitch_step(ctl, 0);

	size_t max_frames = (size_t)cap_period;
	int32_t *buf = malloc((max_frames + 1) * FRAME_BYTES);
	if (!buf) {
		snd_pcm_close(cap);
		return -ENOMEM;
	}

	sink_t sink;
	memset(&sink, 0, sizeof sink);
	sink.fd = -1;
	sink.child = -1;
	int opened_dsd = -1; /* -1 = not open yet, 0 = PCM S32_LE, 1 = DSD_U32_LE */
	bool dop = false, have_half = false;
	uint8_t dop_last = 0;
	uint32_t hl = 0, hr = 0;
	int dop_seen = 0;

	st->state = "streaming";
	st->format = "pcm";
	st->sync = use_async ? "async" : "adaptive";
	st->rate = rate;
	st->bits = 32u;
	st->pitch_ppm = 0;

	/* Open playback immediately unless DoP detection needs to classify 176.4/352.8 kHz first. */
	if (!check_dop) {
		snd_pcm_uframes_t pb_period = cap_period;
		snd_pcm_uframes_t pb_buf = cap_buf;
		err = sink_open_fmt(&sink, cfg, SND_PCM_FORMAT_S32_LE, rate, pb_period, pb_buf);
		if (err < 0) {
			if (err == -EBUSY) {
				st->state = "busy";
				write_status(cfg, cap_dev, st);
			}
			logmsg("playback %s (%u Hz): %s", cfg->playback, rate, snd_strerror(err));
			free(buf);
			snd_pcm_close(cap);
			return err;
		}
		opened_dsd = 0;
		write_status(cfg, cap_dev, st);
		logmsg("streaming %u Hz S32_LE stereo (%s -> %s%s, sync=%s, period=%lu buf=%lu)",
		       rate, cap_dev, cfg->playback, cfg->use_dsp ? " via capstan-dsp" : "",
		       st->sync, (unsigned long)cap_period, (unsigned long)sink.buffer_frames);
		if (sink.pcm && !use_async) {
			memset(buf, 0, max_frames * FRAME_BYTES);
			sink_write(&sink, buf, max_frames, &st->xruns);
		}
	}

	snd_pcm_sframes_t low_water = (snd_pcm_sframes_t)sink.period_frames;
	snd_pcm_sframes_t high_water = (snd_pcm_sframes_t)(sink.buffer_frames > sink.period_frames * 2
							   ? sink.buffer_frames - sink.period_frames
							   : sink.buffer_frames);
	unsigned drift_cooldown = 8;
	unsigned status_tick = 0;
	bool async_prime = true;
	long async_target = 0;
	int pitch_step = 0;
	int mul = 1;

	int ret = 0;
	while (!g_stop) {
		/* Non-blocking check for host stop / sample-rate switch. */
		if (ctl && ctl->has_rate_ctl && cfg->fixed_rate == 0) {
			int ev = ctl_poll_events(ctl, 0);
			if (ev < 0) {
				ret = ev;
				break;
			}
			if (ev > 0) {
				unsigned new_rate = 0;
				if (ctl_read_rate(ctl, &new_rate) < 0 || new_rate != rate) {
					logmsg("host rate changed: %u -> %u Hz", rate, new_rate);
					ret = 0;
					break;
				}
			}
		}

		snd_pcm_sframes_t n = snd_pcm_readi(cap, buf, cap_period);
		if (n == -EPIPE) {
			st->xruns++;
			if (snd_pcm_prepare(cap) < 0) {
				ret = -EPIPE;
				break;
			}
			continue;
		}
		if (n == -ESTRPIPE) {
			while ((n = snd_pcm_resume(cap)) == -EAGAIN && !g_stop)
				usleep(10000);
			if (n < 0 && snd_pcm_prepare(cap) < 0) {
				ret = (int)n;
				break;
			}
			continue;
		}
		if (n < 0) {
			if (n == -EINTR)
				continue;
			ret = (int)n;
			break;
		}

		size_t in_frames = (size_t)n;
		if (check_dop) {
			bool is_d = dop_check_period(buf, in_frames, &dop_last);
			dop_seen = is_d ? (dop_seen < 0 ? 1 : dop_seen + 1)
					: (dop_seen > 0 ? -1 : dop_seen - 1);
			if (dop_seen >= 8)
				dop = true;
			else if (dop_seen <= -8)
				dop = false;
			if (opened_dsd < 0 && dop_seen > -8 && dop_seen < 8)
				continue; /* hold opening DAC (~40 ms) so DoP never plays as PCM noise */
		}

		int want_dsd = dop ? 1 : 0;
		if (opened_dsd != want_dsd) {
			if (opened_dsd >= 0)
				sink_close(&sink);
			have_half = false;
			mul = want_dsd ? 2 : 1;
			unsigned dac_rate = rate / (unsigned)mul;
			snd_pcm_format_t dac_fmt = want_dsd ? SND_PCM_FORMAT_DSD_U32_LE : SND_PCM_FORMAT_S32_LE;
			snd_pcm_uframes_t pb_period = cap_period / (unsigned)mul;
			if (pb_period < 32)
				pb_period = 32;
			snd_pcm_uframes_t pb_buf = pb_period * cfg->buffer_periods;
			err = sink_open_fmt(&sink, cfg, dac_fmt, dac_rate, pb_period, pb_buf);
			if (err < 0) {
				if (err == -EBUSY) {
					st->state = "busy";
					write_status(cfg, cap_dev, st);
				}
				logmsg("playback %s (%s @ %u Hz): %s", cfg->playback,
				       snd_pcm_format_name(dac_fmt), dac_rate, snd_strerror(err));
				ret = err;
				break;
			}
			opened_dsd = want_dsd;
			low_water = (snd_pcm_sframes_t)sink.period_frames;
			high_water = (snd_pcm_sframes_t)(sink.buffer_frames > sink.period_frames * 2
							 ? sink.buffer_frames - sink.period_frames
							 : sink.buffer_frames);
			async_prime = true;
			async_target = 0;
			if (pitch_step != 0 && ctl && ctl->has_pitch_ctl) {
				ctl_set_pitch_step(ctl, 0);
				pitch_step = 0;
				st->pitch_ppm = 0;
			}
			st->format = want_dsd ? "dsd_native" : "pcm";
			st->rate = want_dsd ? rate * 16u : rate;
			st->bits = want_dsd ? 1u : 32u;
			write_status(cfg, cap_dev, st);
			logmsg("streaming %s @ %u Hz (%s -> %s%s, sync=%s, period=%lu buf=%lu)",
			       want_dsd ? "DSD (DoP->DSD_U32_LE)" : "PCM S32_LE",
			       dac_rate, cap_dev, cfg->playback,
			       (!want_dsd && cfg->use_dsp) ? " via capstan-dsp" : "",
			       st->sync, (unsigned long)sink.period_frames,
			       (unsigned long)sink.buffer_frames);
		}

		size_t out_frames = dop ? dop_unpack_u32(buf, in_frames, buf, &have_half, &hl, &hr)
					: in_frames;
		if (out_frames == 0)
			continue;

		if (!use_async && !dop && cfg->drift_auto && sink.pcm && drift_cooldown == 0) {
			snd_pcm_sframes_t delay = 0;
			if (snd_pcm_delay(sink.pcm, &delay) == 0 && delay >= 0) {
				if (delay < low_water) {
					out_frames = apply_drift_adjust(buf, out_frames, +1);
					st->drift_inserts++;
					drift_cooldown = 8;
				} else if (delay > high_water) {
					out_frames = apply_drift_adjust(buf, out_frames, -1);
					st->drift_drops++;
					drift_cooldown = 8;
				}
			}
		} else if (drift_cooldown > 0) {
			drift_cooldown--;
		}

		int werr = sink_write(&sink, buf, out_frames, &st->xruns);
		if (werr < 0) {
			ret = werr;
			break;
		}
		st->frames += out_frames;

		/* Asynchronous USB feedback via mainline f_uac2 "Capture Pitch 1000000". */
		if (use_async && sink.pcm) {
			if (async_prime) {
				if (snd_pcm_state(sink.pcm) == SND_PCM_STATE_RUNNING)
					async_prime = false;
			} else {
				snd_pcm_sframes_t dd = 0;
				snd_pcm_sframes_t ca = snd_pcm_avail(cap);
				if (snd_pcm_delay(sink.pcm, &dd) == 0 && dd >= 0) {
					long q = (long)dd * (long)mul + (ca > 0 ? (long)ca : 0L);
					if (async_target == 0) {
						async_target = q;
					} else {
						int want = pitch_decide(q, async_target, (long)cap_period, pitch_step);
						if (want != pitch_step) {
							if (ctl_set_pitch_step(ctl, want) == 0) {
								pitch_step = want;
								st->pitch_ppm = want * 100;
								logmsg("async feedback %+d ppm (queue=%ld target=%ld)",
								       st->pitch_ppm, q, async_target);
							}
						}
					}
				}
			}
		}

		if (++status_tick >= 200) { /* ~1 Hz status refresh while streaming */
			status_tick = 0;
			write_status(cfg, cap_dev, st);
		}
	}

	if (ctl && ctl->has_pitch_ctl)
		ctl_set_pitch_step(ctl, 0);
	st->pitch_ppm = 0;
	free(buf);
	if (opened_dsd >= 0)
		sink_close(&sink);
	snd_pcm_drop(cap);
	snd_pcm_close(cap);
	return ret;
}

/* ---- Built-in self-test (verifies pure C helpers without audio hardware) ---- */

static int run_self_test(void)
{
	/* 1. Bit-exact adj == 0 */
	int32_t a[16] = {100, -100, 500, -500, 0, 0, -500, 500, 1000, -1000, 2000, -2000, 3000, -3000, 4000, -4000};
	int32_t copy[16];
	memcpy(copy, a, sizeof a);
	if (apply_drift_adjust(a, 8, 0) != 8 || memcmp(a, copy, sizeof a) != 0) {
		fprintf(stderr, "self-test FAIL: adj=0 modified buffer\n");
		return 1;
	}

	/* 2. Drop (-1) picks the quietest / zero-crossing frame (index 2: 0,0) */
	int32_t d[16] = {100000, 100000, 50000, 50000, 0, 0, 10, -10, 50000, 50000, 100000, 100000, 200000, 200000, 300000, 300000};
	size_t nd = apply_drift_adjust(d, 8, -1);
	if (nd != 7 || d[4] != 10 || d[5] != -10) {
		fprintf(stderr, "self-test FAIL: drop picked wrong frame (nd=%zu d[4]=%d)\n", nd, d[4]);
		return 1;
	}

	/* 3. Insert (+1) overflow-safe midpoint even at INT32_MAX / INT32_MIN */
	int32_t ins[18] = {
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		INT32_MAX, INT32_MIN,
		0, 0
	};
	size_t ni = apply_drift_adjust(ins, 8, +1);
	if (ni != 9) {
		fprintf(stderr, "self-test FAIL: insert returned %zu\n", ni);
		return 1;
	}
	for (size_t i = 0; i < ni; i++) {
		if (ins[i * 2] != INT32_MAX || ins[i * 2 + 1] != INT32_MIN) {
			fprintf(stderr, "self-test FAIL: insert overflow at frame %zu\n", i);
			return 1;
		}
	}

	/* 4. pcm_to_ctl_name */
	char ctl[64];
	pcm_to_ctl_name("hw:UAC2Gadget,0", ctl, sizeof ctl);
	if (strcmp(ctl, "hw:UAC2Gadget") != 0) {
		fprintf(stderr, "self-test FAIL: pcm_to_ctl_name -> %s\n", ctl);
		return 1;
	}

	/* 5. choose_period_frames alignment */
	config_t cfg = {.period_ms = 5};
	unsigned p48 = choose_period_frames(&cfg, 48000);
	unsigned p192 = choose_period_frames(&cfg, 192000);
	if ((p48 % 32) != 0 || p48 < 128 || p48 > 512 || (p192 % 32) != 0 || p192 < 512) {
		fprintf(stderr, "self-test FAIL: period sizing p48=%u p192=%u\n", p48, p192);
		return 1;
	}

	/* 6. JSON helpers used by prepare_dac_route */
	const char *sample = "{\"ok\":true,\"user_volume\":20,\"volume\":20,\"muted\":false,"
			     "\"wired\":{\"user_volume\":15,\"volume\":10}}";
	int v = 0, b = 0;
	if (json_int(sample, "user_volume", &v) < 0 || v != 20) {
		fprintf(stderr, "self-test FAIL: json_int top-level user_volume=%d\n", v);
		return 1;
	}
	const char *scope = json_scope_wired(sample);
	if (json_int(scope, "user_volume", &v) < 0 || v != 15 ||
	    json_int(scope, "volume", &v) < 0 || v != 10 ||
	    json_bool(sample, "ok", &b) < 0 || !b ||
	    json_bool(sample, "muted", &b) < 0 || b) {
		fprintf(stderr, "self-test FAIL: json wired/bool helpers\n");
		return 1;
	}

	/* 7. DoP detection & native DSD_U32_LE unpacking (including odd-frame carry) */
	int32_t dop_in[66 * 2];
	for (size_t i = 0; i < 66; i++) {
		uint32_t m = (i & 1) ? 0xFAu : 0x05u;
		uint32_t dl = (uint32_t)(0x1100u + i);
		uint32_t dr = (uint32_t)(0x2200u + i);
		dop_in[i * 2] = (int32_t)((m << 24) | (dl << 8));
		dop_in[i * 2 + 1] = (int32_t)((m << 24) | (dr << 8));
	}
	uint8_t last_m = 0;
	if (!dop_rate_eligible(176400) || !dop_rate_eligible(352800) || dop_rate_eligible(96000) ||
	    !dop_check_period(dop_in, 66, &last_m) || last_m != 0xFAu) {
		fprintf(stderr, "self-test FAIL: dop_check_period valid stream\n");
		return 1;
	}
	int32_t pcm_fake[64 * 2] = {0};
	if (dop_check_period(pcm_fake, 64, &last_m)) {
		fprintf(stderr, "self-test FAIL: dop_check_period false positive on zeros\n");
		return 1;
	}
	int32_t dsd_out[33 * 2];
	bool half = false;
	uint32_t hl = 0, hr = 0;
	size_t n1 = dop_unpack_u32(dop_in, 33, dsd_out, &half, &hl, &hr);
	size_t n2 = dop_unpack_u32(dop_in + 33 * 2, 33, dsd_out + n1 * 2, &half, &hl, &hr);
	if (n1 != 16 || n2 != 17 || half ||
	    (uint32_t)dsd_out[0] != 0x11001101u || (uint32_t)dsd_out[1] != 0x22002201u ||
	    (uint32_t)dsd_out[32 * 2] != 0x11401141u || (uint32_t)dsd_out[32 * 2 + 1] != 0x22402241u) {
		fprintf(stderr, "self-test FAIL: dop_unpack_u32 n1=%zu n2=%zu half=%d w0=%08x\n",
			n1, n2, (int)half, (unsigned)dsd_out[0]);
		return 1;
	}

	/* 8. Async feedback pitch hysteresis */
	if (pitch_decide(1300, 1000, 200, 0) != -1 ||
	    pitch_decide(700, 1000, 200, 0) != 1 ||
	    pitch_decide(1050, 1000, 200, -1) != 0 ||
	    pitch_decide(1150, 1000, 200, -1) != -1) {
		fprintf(stderr, "self-test FAIL: pitch_decide hysteresis\n");
		return 1;
	}

	puts("self-test ok");
	return 0;
}

static void usage(FILE *f)
{
	fprintf(f,
		"usage: capstan-uac2-bridge [OPTIONS]\n"
		"  --capture DEV        UAC2 ALSA capture PCM (default: auto-detect UAC2 card)\n"
		"  --playback DEV       DAC ALSA playback PCM (default: %s)\n"
		"  --dsp                pipe audio through capstan-dsp instead of direct ALSA\n"
		"  --rate HZ            fixed sample rate (skip Capture Rate kcontrol tracking)\n"
		"  --fallback-rate HZ   rate when kernel lacks Capture Rate control (default: %u)\n"
		"  --period-ms MS       target ALSA period duration in ms (default: 5)\n"
		"  --period-frames N    explicit ALSA period size in frames\n"
		"  --buffer-periods N   ALSA ring buffer size in periods (default: 8)\n"
		"  --drift auto|off     async Capture Pitch / adaptive drift control (default: auto)\n"
		"  --dop auto|off       auto-detect DoP DSD64/DSD128 and unpack to native DSD (default: auto)\n"
		"  --no-pause-mpd       do not pause MPD when USB host starts streaming\n"
		"  --no-prepare-dac     skip capstan-audio-route apply (unsafe; tests/debug)\n"
		"  --status PATH        JSON status file (default: %s; empty to disable)\n"
		"  --once               exit after first streaming session or card removal\n"
		"  --find-card          print detected UAC2 ALSA card id and exit\n"
		"  --raw-in PATH        read raw stereo S32_LE PCM from file (host tests)\n"
		"  --raw-out PATH       write raw stereo S32_LE / DSD_U32_LE to file (host tests)\n"
		"  --self-test          run built-in drift/DoP/helper self-tests and exit\n"
		"  --help               show this help\n",
		DEFAULT_PLAYBACK, DEFAULT_FALLBACK_RATE, DEFAULT_STATUS);
}

int main(int argc, char **argv)
{
	config_t cfg = {
		.capture = NULL,
		.playback = DEFAULT_PLAYBACK,
		.status_path = DEFAULT_STATUS,
		.raw_in = NULL,
		.raw_out = NULL,
		.fixed_rate = 0,
		.fallback_rate = DEFAULT_FALLBACK_RATE,
		.period_ms = 5,
		.period_frames = 0,
		.buffer_periods = 8,
		.use_dsp = false,
		.drift_auto = true,
		.dop_auto = true,
		.pause_mpd = true,
		.prepare_dac = true,
		.once = false,
	};

	for (int i = 1; i < argc; i++) {
		const char *a = argv[i];
		if (!strcmp(a, "--help") || !strcmp(a, "-h")) {
			usage(stdout);
			return 0;
		} else if (!strcmp(a, "--self-test")) {
			return run_self_test();
		} else if (!strcmp(a, "--find-card")) {
			char id[64];
			if (find_uac2_card(id, sizeof id) == 0) {
				puts(id);
				return 0;
			}
			return 1;
		} else if (!strcmp(a, "--capture") && i + 1 < argc) {
			cfg.capture = argv[++i];
		} else if (!strcmp(a, "--playback") && i + 1 < argc) {
			cfg.playback = argv[++i];
		} else if (!strcmp(a, "--dsp")) {
			cfg.use_dsp = true;
		} else if (!strcmp(a, "--rate") && i + 1 < argc) {
			cfg.fixed_rate = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--fallback-rate") && i + 1 < argc) {
			cfg.fallback_rate = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--period-ms") && i + 1 < argc) {
			cfg.period_ms = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--period-frames") && i + 1 < argc) {
			cfg.period_frames = (unsigned)strtoul(argv[++i], NULL, 10);
		} else if (!strcmp(a, "--buffer-periods") && i + 1 < argc) {
			cfg.buffer_periods = (unsigned)strtoul(argv[++i], NULL, 10);
			if (cfg.buffer_periods < 2)
				cfg.buffer_periods = 2;
		} else if (!strcmp(a, "--drift") && i + 1 < argc) {
			const char *v = argv[++i];
			if (!strcmp(v, "auto")) cfg.drift_auto = true;
			else if (!strcmp(v, "off")) cfg.drift_auto = false;
			else {
				fprintf(stderr, "capstan-uac2-bridge: --drift expects auto|off\n");
				return 2;
			}
		} else if (!strcmp(a, "--dop") && i + 1 < argc) {
			const char *v = argv[++i];
			if (!strcmp(v, "auto")) cfg.dop_auto = true;
			else if (!strcmp(v, "off")) cfg.dop_auto = false;
			else {
				fprintf(stderr, "capstan-uac2-bridge: --dop expects auto|off\n");
				return 2;
			}
		} else if (!strcmp(a, "--no-pause-mpd")) {
			cfg.pause_mpd = false;
		} else if (!strcmp(a, "--no-prepare-dac")) {
			cfg.prepare_dac = false;
		} else if (!strcmp(a, "--status") && i + 1 < argc) {
			cfg.status_path = argv[++i];
		} else if (!strcmp(a, "--once")) {
			cfg.once = true;
		} else if (!strcmp(a, "--raw-in") && i + 1 < argc) {
			cfg.raw_in = argv[++i];
		} else if (!strcmp(a, "--raw-out") && i + 1 < argc) {
			cfg.raw_out = argv[++i];
		} else {
			fprintf(stderr, "capstan-uac2-bridge: unknown option '%s'\n", a);
			usage(stderr);
			return 2;
		}
	}

	signal(SIGTERM, on_sig);
	signal(SIGINT, on_sig);
	signal(SIGPIPE, SIG_IGN);

	if (cfg.raw_in)
		return run_raw_mode(&cfg);

	stats_t st = {.state = "waiting"};
	while (!g_stop) {
		char cap_buf[96];
		const char *cap_dev = cfg.capture;
		if (!cap_dev) {
			char card_id[64];
			if (find_uac2_card(card_id, sizeof card_id) != 0) {
				st.state = "waiting";
				st.rate = 0;
				write_status(&cfg, "", &st);
				if (cfg.once)
					return 1;
				usleep(250000);
				continue;
			}
			snprintf(cap_buf, sizeof cap_buf, "hw:%s,0", card_id);
			cap_dev = cap_buf;
		}

		char ctl_dev[96];
		pcm_to_ctl_name(cap_dev, ctl_dev, sizeof ctl_dev);
		uac2_ctl_t ctl;
		if (ctl_open(&ctl, ctl_dev) < 0) {
			st.state = "waiting";
			st.rate = 0;
			write_status(&cfg, cap_dev, &st);
			if (cfg.once)
				return 1;
			usleep(250000);
			continue;
		}

		logmsg("attached to %s (ctl=%s, rate_ctl=%s, pitch_ctl=%s)", cap_dev, ctl_dev,
		       ctl.has_rate_ctl ? "yes" : "no", ctl.has_pitch_ctl ? "yes" : "no");
		if (ctl.has_pitch_ctl)
			ctl_set_pitch_step(&ctl, 0);

		while (!g_stop) {
			unsigned rate = cfg.fixed_rate;
			if (rate == 0) {
				if (ctl.has_rate_ctl) {
					int rerr = ctl_read_rate(&ctl, &rate);
					if (rerr < 0) {
						logmsg("ctl lost: %s", snd_strerror(rerr));
						break;
					}
					if (rate == 0) {
						if (strcmp(st.state, "idle") != 0 || st.rate != 0) {
							st.state = "idle";
							st.rate = 0;
							write_status(&cfg, cap_dev, &st);
						}
						int ev = ctl_poll_events(&ctl, 250);
						if (ev < 0)
							break;
						continue;
					}
				} else {
					rate = cfg.fallback_rate;
				}
			}

			int sret = stream_session(&cfg, cap_dev, &ctl, rate, &st);
			if (cfg.once) {
				ctl_close(&ctl);
				st.state = "stopped";
				st.rate = 0;
				write_status(&cfg, cap_dev, &st);
				return sret < 0 ? 1 : 0;
			}
			if (sret == -ENODEV)
				break;
			if (sret < 0)
				usleep(250000);
		}

		ctl_close(&ctl);
		if (cfg.once)
			break;
	}

	st.state = "stopped";
	st.rate = 0;
	write_status(&cfg, cfg.capture ? cfg.capture : "", &st);
	return 0;
}
