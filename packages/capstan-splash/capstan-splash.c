// SPDX-License-Identifier: MIT
/*
 * capstan-splash 2.6: tiny static boot-splash for the Capstan NW-WM1AM2 / NW-WM1ZM2
 * (imx-drm). Raw DRM ioctls only (no libdrm), legacy KMS (SETCRTC) with one dumb buffer.
 *
 * The sole built-in splash is fallback-modern.pack (720x1280 XRGB8888 frame + progress bar, built from
 * original Capstan splash-modern.png; zero Sony/Walkman art is shipped). The daemon paints the progress
 * line itself at ~30 fps by writing only the bar rectangle into the still-scanned-out buffer.
 *
 *   capstan-splash probe [--card DEV] [--frame FILE] [--no-alloc]
 *   capstan-splash start [--card DEV] [--wait-card S] [--timeout S] [--ready-wait S]
 *                        [--rotate auto|0|cw|ccw] [--variant default|midnight-gold] [--theme ID --pack FILE
 *                        [--pack-cache FILE]]
 *                        [--foreground] FRAME
 *       --variant picks the compiled-in progress-line colours matching FRAME (2.3); unknown or absent
 *       means default (modern dark: gold #C39F64 on #3A3A3C). midnight-gold is the 0.1.0-5 gold line.
 *       Loads the background, shows it, DROPS DRM MASTER right after the modeset, then lingers as a
 *       non-master holding its buffer so the picture stays up (closing a DRM fd removes its
 *       framebuffers and would blank the CRTC on 5.4). Paints the bar in place until anyone else
 *       puts a different framebuffer on the CRTC (Hyprland), on `quit`, or after --timeout (180 s).
 *       The parent returns after the child is up (or --ready-wait, default 4 s); never blocks boot.
 *   capstan-splash late N FILE    milestone N (1 = root mount, 2 = systemd service) if the daemon
 *                                 is alive; else start a 1-frame daemon with FILE
 *   capstan-splash frame N        same signal as late N (kept for compatibility)
 *   capstan-splash quit [--wait MS]   SIGTERM the daemon, SIGKILL after MS (default 1500)
 *   capstan-splash status
 *   capstan-splash render --mode WxH [--pitch B] [--rotate R] [--progress P] [--variant V] [--pack F [--theme ID]] IN|- OUT
 *   capstan-splash pack-check FILE [--theme ID] [--quick]   validate a theme splash pack (exit 0 = would be used at boot)
 *   capstan-splash simulate --boot normal|early|late [--out DIR] [--hz N]
 *   capstan-splash record [--timings PATH] [--from PATH] [--rootfs-timings PATH] [--boot-id ID]
 * 2.6: a splash started by `late N` with no daemon running (root-fs start: no initramfs splash) paces from the
 * mean of the last 5 root-fs takeovers in TIMINGS_ROOTFS (about 90% at the expected handover), and `record`
 * appends that boot's takeover there. Before 2.6 such boots had no late 1 / late 2, so nothing was ever recorded.
 *
 * Frames: 720x1280 XRGB8888 raw (B,G,R,X little-endian), 3686400 bytes, upright portrait, or a splash pack.
 * 2.5: FRAME may itself be a pack (both initramfs and root fs pass the built-in Modern fallback pack, fallback-modern.pack).
 * Theme packs (2.4): `start ... --theme ID --pack FILE FRAME` shows the pack's frame and bar instead of FRAME
 * when FILE is a valid pack for ID (see load_pack); otherwise FRAME (fallback-modern.pack), as before.
 * Pack, little-endian: "CSPLPAK1", u16 bar x,y,w,h, u32 fill rgb, u32 track rgb, u8 tag[8], char id[32] (NUL-padded),
 * then u32 full[w*h], u32 empty[w*h], then the 3686400-byte frame. The file size must be exactly 64 + 8*w*h + 3686400.
 * Every failure path exits 0 from the boot hooks' point of view and never holds DRM master.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <dirent.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <sys/wait.h>
#include "drm/drm.h"
#include "drm/drm_mode.h"
#include "drm/drm_fourcc.h"
#include "bar_pixels_default.h"
#include "bar_pixels_midnight_gold.h"

/* Progress-line colours per splash variant (compiled in). Unknown / missing variant -> default. */
static const uint32_t *bar_full_pix = bar_full_pix_default;
static const uint32_t *bar_empty_pix = bar_empty_pix_default;
static const char *g_variant = "default";
/* Bar rectangle: the compiled-in one, or a theme pack's (2.4). */
static int g_bx = BAR_X, g_by = BAR_Y, g_bw = BAR_W, g_bh = BAR_H;

static void set_variant(const char *v)
{
	if (v && !strcmp(v, "midnight-gold")) {
		bar_full_pix = bar_full_pix_midnight_gold; bar_empty_pix = bar_empty_pix_midnight_gold; g_variant = "midnight-gold";
	} else {
		bar_full_pix = bar_full_pix_default; bar_empty_pix = bar_empty_pix_default; g_variant = "default";
	}
}

#define IMG_W 720
#define IMG_H 1280
#define IMG_BYTES ((size_t)IMG_W * IMG_H * 4)
#define MAXFRAMES 8
#define PIDFILE "/run/capstan-splash.pid"
#define STATEFILE "/run/capstan-splash.state"
#define TIMESFILE "/run/capstan-splash.times"
#define TIMINGS_NEWROOT "/newroot/var/lib/capstan/splash-timings"
#define TIMINGS_ROOT    "/var/lib/capstan/splash-timings"
/* 2.6: boots whose splash starts on the root fs (no initramfs splash, e.g. the 6.18 boot_a) have no late 1 / late 2
 * milestones; they keep their own rolling file of takeover times: "<takeover> <boot id>" per line. */
#define TIMINGS_ROOTFS  "/var/lib/capstan/splash-timings-rootfs"
#define BOOT_ID_PATH    "/proc/sys/kernel/random/boot_id"
#define BYPATH "/dev/dri/by-path/platform-display-subsystem-card"
#define VERSION_STR "capstan-splash 2.6"

/* Built-in defaults: mean of AM2 boots 011 and 012 (15 Nov 2026), seconds after first frame.
 * Taken from AM2FAT init.log /proc/uptime and the daemon's own CLOCK_MONOTONIC, not from
 * journalctl short-monotonic (initramfs kmsg is stamped when journald starts, ~56 s). */
#define DEF_LATE1    44.52
#define DEF_LATE2    53.26
#define DEF_TAKEOVER 60.16
#define PACE_RATIO   0.90
#define SPLASH_FPS   30
#define FRAME_NS     (1000000000L / SPLASH_FPS)
#define FILL_S       0.200
#define ASYMP_CAP    0.990
#define ASYMP_TAU    4.0
#define ROLLING_N    5

enum { PACE_90 = 0, PACE_FINISH, PACE_ASYMP, PACE_FILL };

enum { ROT_AUTO = -1, ROT_0 = 0, ROT_CW = 1, ROT_CCW = 2 };

static int kmsg_fd = -2;
static int quiet_stderr = 0;

static void logm(const char *fmt, ...)
{
	char buf[512];
	va_list ap;
	int n = snprintf(buf, sizeof buf, "capstan-splash[%d]: ", (int)getpid());
	va_start(ap, fmt);
	vsnprintf(buf + n, sizeof buf - n - 1, fmt, ap);
	va_end(ap);
	size_t l = strlen(buf);
	if (l && buf[l - 1] != '\n') { buf[l++] = '\n'; buf[l] = 0; }
	if (kmsg_fd == -2) kmsg_fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC | O_NOCTTY);
	if (kmsg_fd >= 0) { if (write(kmsg_fd, buf, l) < 0) {} }
	if (!quiet_stderr) { if (write(2, buf, l) < 0) {} }
}

static int xioctl(int fd, unsigned long req, void *arg)
{
	int r, tries = 0;
	do r = ioctl(fd, req, arg); while (r == -1 && (errno == EINTR || errno == EAGAIN) && ++tries < 50);
	return r;
}

static int use_sim_clock;
static double sim_t;

static double now_s(void)
{
	if (use_sim_clock) return sim_t;
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec + ts.tv_nsec / 1e9;
}

/* e^{-x} for x >= 0; no libm, so the static aarch64 binary stays libc-only. */
static double exp_neg(double x)
{
	if (x < 0) x = 0;
	if (x > 20) return 0;
	double s = 1, t = 1;
	for (int i = 1; i <= 16; i++) { t *= x / i; s += t; }
	return 1.0 / s;
}

static void msleep(int ms) { struct timespec t = { ms / 1000, (ms % 1000) * 1000000L }; nanosleep(&t, NULL); }

/* ---------- frames ---------- */
static uint32_t *load_frame(const char *path)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) { logm("frame %s: %s", path, strerror(errno)); return NULL; }
	struct stat st;
	if (fstat(fd, &st) || (size_t)st.st_size != IMG_BYTES) {
		logm("frame %s: size %lld, want %zu (720x1280 XRGB8888)", path, (long long)st.st_size, IMG_BYTES);
		close(fd); return NULL;
	}
	uint32_t *p = malloc(IMG_BYTES);
	if (!p) { close(fd); return NULL; }
	size_t got = 0;
	while (got < IMG_BYTES) {
		ssize_t r = read(fd, (char *)p + got, IMG_BYTES - got);
		if (r <= 0) { if (r < 0 && errno == EINTR) continue; logm("frame %s: short read", path); free(p); close(fd); return NULL; }
		got += r;
	}
	close(fd);
	return p;
}

/* ---------- theme packs (2.4) ---------- */
#define PACK_HDR 64
#define PACK_MAX_BAR (IMG_W * 16)
static uint32_t pack_full[PACK_MAX_BAR], pack_empty[PACK_MAX_BAR];
static char g_theme[32];

static uint16_t le16(const uint8_t *b) { return (uint16_t)(b[0] | b[1] << 8); }
static uint32_t le32(const uint8_t *b) { return (uint32_t)b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24; }

/* Theme ids: 1..31 of [a-z0-9-], not starting with '-'. */
static int valid_id(const char *s)
{
	size_t n = s ? strlen(s) : 0;
	if (n < 1 || n > 31 || s[0] == '-') return 0;
	for (size_t i = 0; i < n; i++)
		if (!((s[i] >= 'a' && s[i] <= 'z') || (s[i] >= '0' && s[i] <= '9') || s[i] == '-')) return 0;
	return 1;
}

/* Parse and check a pack header. Returns the bar w*h, or -1. id_out gets the NUL-terminated id. */
static long pack_header(const uint8_t *h, off_t size, char id_out[32])
{
	if (memcmp(h, "CSPLPAK1", 8)) return -1;
	unsigned x = le16(h + 8), y = le16(h + 10), w = le16(h + 12), hh = le16(h + 14);
	if (w < 1 || hh < 1 || hh > 16 || x + w > IMG_W || y + hh > IMG_H || (size_t)w * hh > PACK_MAX_BAR) return -1;
	if (h[32 + 31] != 0) return -1;
	memcpy(id_out, h + 32, 32);
	for (int i = (int)strlen(id_out); i < 32; i++) if (h[32 + i]) return -1;   /* NUL padding only */
	if (!valid_id(id_out)) return -1;
	if (size != (off_t)(PACK_HDR + (size_t)8 * w * hh + IMG_BYTES)) return -1;
	return (long)w * hh;
}

/* Load a theme pack: frame + bar geometry and pixels. want_id must match the pack's id. On success the bar globals
 * point at the pack and *img gets the frame; on any failure nothing global changes and NULL is returned. */
static uint32_t *load_pack(const char *path, const char *want_id, int quiet)
{
	uint8_t h[PACK_HDR]; char id[32]; struct stat st;
	if (!path || !valid_id(want_id)) return NULL;
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) { if (!quiet || errno != ENOENT) logm("pack %s: %s", path, strerror(errno)); return NULL; }
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || read(fd, h, sizeof h) != (ssize_t)sizeof h) { logm("pack %s: unreadable", path); close(fd); return NULL; }
	long n = pack_header(h, st.st_size, id);
	if (n < 0) { logm("pack %s: bad header or size %lld", path, (long long)st.st_size); close(fd); return NULL; }
	if (strcmp(id, want_id)) { logm("pack %s is for theme %s, not %s; not used", path, id, want_id); close(fd); return NULL; }
	size_t barb = (size_t)n * 4;
	static uint8_t bars[2 * PACK_MAX_BAR * 4];
	uint32_t *img = malloc(IMG_BYTES);
	if (!img) { close(fd); return NULL; }
	struct iovec iov[2] = { { bars, 2 * barb }, { img, IMG_BYTES } };   /* one read straight into the frame */
	size_t want = 2 * barb + IMG_BYTES, got = 0;
	while (got < want) {
		ssize_t r = readv(fd, iov, 2);
		if (r <= 0) { if (r < 0 && errno == EINTR) continue; logm("pack %s: short read", path); free(img); close(fd); return NULL; }
		got += r;
		for (int k = 0; k < 2 && r > 0; k++) {   /* advance the iovecs */
			size_t t = (size_t)r < iov[k].iov_len ? (size_t)r : iov[k].iov_len;
			iov[k].iov_base = (uint8_t *)iov[k].iov_base + t; iov[k].iov_len -= t; r -= t;
		}
	}
	close(fd);
	for (long i = 0; i < n; i++) { pack_full[i] = le32(bars + 4 * i); pack_empty[i] = le32(bars + barb + 4 * i); }
	g_bx = le16(h + 8); g_by = le16(h + 10); g_bw = le16(h + 12); g_bh = le16(h + 14);
	bar_full_pix = pack_full; bar_empty_pix = pack_empty;
	memcpy(g_theme, id, sizeof g_theme); g_variant = g_theme;
	return img;
}

/* 2.4: pick the pack to load. CACHE (a rootfs copy) is used only when its 64-byte header (which carries a content
 * tag) equals PRIMARY's; that keeps the boot-time read on the root fs while a theme change on PRIMARY shows at once. */
static uint32_t *load_pack_pref(const char *primary, const char *cache, const char *want_id)
{
	if (cache) {
		uint8_t a[PACK_HDR], b[PACK_HDR]; int same = 0;
		int fa = open(primary, O_RDONLY | O_CLOEXEC | O_NOFOLLOW), fb = open(cache, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
		if (fa >= 0 && fb >= 0 && read(fa, a, sizeof a) == (ssize_t)sizeof a && read(fb, b, sizeof b) == (ssize_t)sizeof b)
			same = !memcmp(a, b, sizeof a);
		if (fa >= 0) close(fa);
		if (fb >= 0) close(fb);
		if (same) { uint32_t *img = load_pack(cache, want_id, 1); if (img) { logm("theme %s: pack from %s", want_id, cache); return img; } }
	}
	uint32_t *img = load_pack(primary, want_id, 1);
	if (img) logm("theme %s: pack from %s", want_id, primary);
	return img;
}

/* 2.5: FRAME may be a raw 720x1280 frame or a pack (any id; e.g. the built-in Modern fallback pack). */
static uint32_t *load_frame_or_pack(const char *path)
{
	struct stat st; uint8_t h[PACK_HDR]; char id[32];
	if (stat(path, &st) == 0 && (size_t)st.st_size != IMG_BYTES) {
		int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
		int ok = fd >= 0 && read(fd, h, sizeof h) == (ssize_t)sizeof h && pack_header(h, st.st_size, id) >= 0;
		if (fd >= 0) close(fd);
		if (ok) return load_pack(path, id, 0);
	}
	return load_frame(path);
}

static int cmd_pack_check(int argc, char **argv)
{
	const char *path = NULL, *theme = NULL; int quick = 0;
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--theme") && i + 1 < argc) theme = argv[++i];
		else if (!strcmp(argv[i], "--quick")) quick = 1;   /* header, id and exact size only (no full read) */
		else if (!path) path = argv[i];
	}
	if (!path) { fprintf(stderr, "pack-check FILE [--theme ID] [--quick]\n"); return 2; }
	uint8_t h[PACK_HDR]; char id[32] = ""; struct stat st;
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0 || fstat(fd, &st) || read(fd, h, sizeof h) != (ssize_t)sizeof h) { printf("invalid: unreadable\n"); if (fd >= 0) close(fd); return 1; }
	close(fd);
	if (pack_header(h, st.st_size, id) < 0) { printf("invalid: bad header or size %lld\n", (long long)st.st_size); return 1; }
	const char *want = theme ? theme : id;
	if (quick) {
		if (!S_ISREG(st.st_mode) || strcmp(id, want)) { printf("invalid: not usable for theme %s\n", want); return 1; }
		printf("ok (quick) theme=%s size=%lld\n", id, (long long)st.st_size);
		return 0;
	}
	uint32_t *img = load_pack(path, want, 0);
	if (!img) { printf("invalid: not usable for theme %s\n", want); return 1; }
	free(img);
	printf("ok theme=%s bar=%d,%d %dx%d fill=#%06x track=#%06x size=%lld\n", g_theme, g_bx, g_by, g_bw, g_bh,
	       le32(h + 16) & 0xffffff, le32(h + 20) & 0xffffff, (long long)st.st_size);
	return 0;
}

/* Blit the upright 720x1280 image into a WxH XRGB8888 buffer with the given pitch, rotated and centred
 * (cropped / padded with the image's top-left colour if the mode is not exactly 720x1280 or 1280x720). */
static void blit(uint8_t *dst, uint32_t pitch, uint32_t mw, uint32_t mh, const uint32_t *src, int rot)
{
	if (rot == ROT_0 && mw == IMG_W && mh == IMG_H) {
		for (uint32_t y = 0; y < mh; y++) memcpy(dst + (size_t)y * pitch, src + (size_t)y * IMG_W, IMG_W * 4);
		return;
	}
	uint32_t bg = src[0];
	int vw = rot == ROT_0 ? IMG_W : IMG_H, vh = rot == ROT_0 ? IMG_H : IMG_W;
	int ox = ((int)mw - vw) / 2, oy = ((int)mh - vh) / 2;
	for (uint32_t y = 0; y < mh; y++) {
		uint32_t *row = (uint32_t *)(dst + (size_t)y * pitch);
		int vy = (int)y - oy;
		for (uint32_t x = 0; x < mw; x++) {
			int vx = (int)x - ox, ix, iy;
			if (vx < 0 || vy < 0 || vx >= vw || vy >= vh) { row[x] = bg; continue; }
			if (rot == ROT_CW) { ix = vy; iy = IMG_H - 1 - vx; }        /* image top ends up on the right edge */
			else if (rot == ROT_CCW) { ix = IMG_W - 1 - vy; iy = vx; }  /* image top ends up on the left edge */
			else { ix = vx; iy = vy; }
			row[x] = src[(size_t)iy * IMG_W + ix];
		}
	}
}

static int pick_rot(int want, uint32_t mw, uint32_t mh)
{
	if (want != ROT_AUTO) return want;
	return (mw > mh) ? ROT_CW : ROT_0;   /* panel is used upright portrait; a landscape mode means rotate */
}

static const char *rot_name(int r) { return r == ROT_CW ? "cw" : r == ROT_CCW ? "ccw" : r == ROT_0 ? "0" : "auto"; }

/* ---------- card discovery (sysfs only: never opens a non-KMS node such as galcore) ---------- */
static int find_card(char *out, size_t n, const char *forced, double wait_s)
{
	double end = now_s() + wait_s;
	for (;;) {
		if (forced) {
			if (access(forced, F_OK) == 0) { snprintf(out, n, "%s", forced); return 0; }
		} else {
			char rp[256];
			ssize_t l = readlink(BYPATH, rp, sizeof rp - 1);
			if (l > 0) { rp[l] = 0; const char *b = strrchr(rp, '/'); snprintf(out, n, "/dev/dri/%s", b ? b + 1 : rp);
				if (access(out, F_OK) == 0) return 0; }
			DIR *d = opendir("/sys/class/drm");
			int best = -1, bestdsi = 0;
			if (d) {
				struct dirent *e;
				while ((e = readdir(d))) {
					int c; char tail[64];
					if (sscanf(e->d_name, "card%d-%63s", &c, tail) == 2) {   /* connector dir => KMS device */
						int dsi = strncmp(tail, "DSI", 3) == 0;
						if (best < 0 || (dsi && !bestdsi)) { best = c; bestdsi = dsi; }
					}
				}
				closedir(d);
			}
			if (best >= 0) { snprintf(out, n, "/dev/dri/card%d", best); if (access(out, F_OK) == 0) return 0; }
		}
		if (now_s() >= end) return -1;
		msleep(50);
	}
}

/* ---------- KMS helpers ---------- */
struct res { uint32_t *crtcs, *conns, *encs; uint32_t ncrtc, nconn, nenc; uint32_t minw, maxw, minh, maxh; };

static int get_res(int fd, struct res *r)
{
	memset(r, 0, sizeof *r);
	for (int tries = 0; tries < 5; tries++) {
		struct drm_mode_card_res cr; memset(&cr, 0, sizeof cr);
		if (xioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &cr)) return -1;
		uint32_t nc = cr.count_crtcs, nn = cr.count_connectors, ne = cr.count_encoders;
		free(r->crtcs); free(r->conns); free(r->encs);
		r->crtcs = calloc(nc + 1, 4); r->conns = calloc(nn + 1, 4); r->encs = calloc(ne + 1, 4);
		struct drm_mode_card_res c2; memset(&c2, 0, sizeof c2);
		c2.count_crtcs = nc; c2.crtc_id_ptr = (uintptr_t)r->crtcs;
		c2.count_connectors = nn; c2.connector_id_ptr = (uintptr_t)r->conns;
		c2.count_encoders = ne; c2.encoder_id_ptr = (uintptr_t)r->encs;
		if (xioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &c2)) return -1;
		if (c2.count_crtcs > nc || c2.count_connectors > nn || c2.count_encoders > ne) continue;
		r->ncrtc = c2.count_crtcs; r->nconn = c2.count_connectors; r->nenc = c2.count_encoders;
		r->minw = c2.min_width; r->maxw = c2.max_width; r->minh = c2.min_height; r->maxh = c2.max_height;
		return 0;
	}
	errno = EAGAIN; return -1;
}

#define MAXMODES 32
#define MAXENC 8
struct conn { struct drm_mode_get_connector c; struct drm_mode_modeinfo modes[MAXMODES]; uint32_t encs[MAXENC]; };

/* force_probe=0: pass a mode buffer so the kernel only reports already-probed modes (no fill_modes). */
static int get_conn(int fd, uint32_t id, struct conn *k, int force_probe)
{
	memset(k, 0, sizeof *k);
	if (force_probe) {
		k->c.connector_id = id;
		if (xioctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &k->c)) return -1;   /* count_modes == 0 -> probe */
		memset(&k->c, 0, sizeof k->c);
	}
	k->c.connector_id = id;
	k->c.count_modes = MAXMODES; k->c.modes_ptr = (uintptr_t)k->modes;
	k->c.count_encoders = MAXENC; k->c.encoders_ptr = (uintptr_t)k->encs;
	if (xioctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &k->c)) return -1;
	if (k->c.count_modes > MAXMODES) k->c.count_modes = 0;      /* not copied; treat as none */
	if (k->c.count_encoders > MAXENC) k->c.count_encoders = 0;
	return 0;
}

static int get_crtc(int fd, uint32_t id, struct drm_mode_crtc *c)
{
	memset(c, 0, sizeof *c); c->crtc_id = id;
	return xioctl(fd, DRM_IOCTL_MODE_GETCRTC, c);
}

static const char *conn_type(uint32_t t)
{
	static const char *n[] = { "Unknown", "VGA", "DVII", "DVID", "DVIA", "Composite", "SVIDEO", "LVDS", "Component",
		"9PinDIN", "DP", "HDMIA", "HDMIB", "TV", "eDP", "VIRTUAL", "DSI", "DPI", "WRITEBACK" };
	return t < sizeof n / sizeof *n ? n[t] : "?";
}

static double mode_hz(const struct drm_mode_modeinfo *m)
{
	return (m->htotal && m->vtotal) ? m->clock * 1000.0 / ((double)m->htotal * m->vtotal) : 0;
}

struct pipe { char card[64]; uint32_t conn, enc, crtc; struct drm_mode_modeinfo mode; uint32_t cur_fb; int crtc_valid; uint32_t conn_type; };

static int choose_pipe(int fd, struct pipe *p, int allow_probe, int verbose)
{
	struct res r;
	if (get_res(fd, &r)) { logm("GETRESOURCES: %s", strerror(errno)); return -1; }
	if (verbose) printf("resources: %u crtcs, %u connectors, %u encoders, fb %ux%u..%ux%u\n",
		r.ncrtc, r.nconn, r.nenc, r.minw, r.minh, r.maxw, r.maxh);
	int found = 0, foundscore = -1;
	struct conn k;
	for (int pass = 0; pass < 2 && !found; pass++) {
		if (pass == 1 && !allow_probe) break;
		for (uint32_t i = 0; i < r.nconn; i++) {
			if (get_conn(fd, r.conns[i], &k, pass)) continue;
			if (verbose && pass == 0) {
				printf("connector %u: %s-%u status=%s modes=%u encoders=%u cur_encoder=%u size=%ux%umm\n", k.c.connector_id,
					conn_type(k.c.connector_type), k.c.connector_type_id,
					k.c.connection == 1 ? "connected" : k.c.connection == 2 ? "disconnected" : "unknown",
					k.c.count_modes, k.c.count_encoders, k.c.encoder_id, k.c.mm_width, k.c.mm_height);
				for (uint32_t m = 0; m < k.c.count_modes; m++)
					printf("  mode %ux%u@%.3f%s clock=%u htotal=%u vtotal=%u name=%.32s\n", k.modes[m].hdisplay,
						k.modes[m].vdisplay, mode_hz(&k.modes[m]),
						(k.modes[m].type & DRM_MODE_TYPE_PREFERRED) ? " preferred" : "", k.modes[m].clock,
						k.modes[m].htotal, k.modes[m].vtotal, k.modes[m].name);
			}
			if (k.c.connection != 1 || k.c.count_modes == 0) continue;
			int score = k.c.connector_type == DRM_MODE_CONNECTOR_DSI ? 2 : 1;
			if (score <= foundscore) continue;
			int mi = 0;
			for (uint32_t m = 0; m < k.c.count_modes; m++) if (k.modes[m].type & DRM_MODE_TYPE_PREFERRED) { mi = m; break; }
			/* encoder -> crtc */
			uint32_t crtc = 0, enc = 0;
			uint32_t cand[MAXENC + 1]; int nc = 0;
			if (k.c.encoder_id) cand[nc++] = k.c.encoder_id;
			for (uint32_t e = 0; e < k.c.count_encoders; e++) cand[nc++] = k.encs[e];
			for (int e = 0; e < nc && !crtc; e++) {
				struct drm_mode_get_encoder ge; memset(&ge, 0, sizeof ge); ge.encoder_id = cand[e];
				if (xioctl(fd, DRM_IOCTL_MODE_GETENCODER, &ge)) continue;
				if (ge.crtc_id) { crtc = ge.crtc_id; enc = ge.encoder_id; break; }
				for (uint32_t c = 0; c < r.ncrtc && c < 32; c++)
					if (ge.possible_crtcs & (1u << c)) { crtc = r.crtcs[c]; enc = ge.encoder_id; break; }
			}
			if (!crtc) continue;
			p->conn = k.c.connector_id; p->enc = enc; p->crtc = crtc; p->mode = k.modes[mi]; p->conn_type = k.c.connector_type;
			found = 1; foundscore = score;
		}
	}
	if (verbose) {
		for (uint32_t c = 0; c < r.ncrtc; c++) {
			struct drm_mode_crtc gc;
			if (get_crtc(fd, r.crtcs[c], &gc)) continue;
			printf("crtc %u: active_mode=%s %ux%u@%.3f fb=%u pos=%u,%u\n", gc.crtc_id, gc.mode_valid ? "yes" : "no",
				gc.mode.hdisplay, gc.mode.vdisplay, mode_hz(&gc.mode), gc.fb_id, gc.x, gc.y);
		}
	}
	free(r.crtcs); free(r.conns); free(r.encs);
	if (!found) return -1;
	struct drm_mode_crtc gc;
	if (get_crtc(fd, p->crtc, &gc) == 0) { p->cur_fb = gc.fb_id; p->crtc_valid = gc.mode_valid; }
	return 0;
}

struct dumb { uint32_t handle, pitch, fb; uint64_t size; uint8_t *map; uint32_t w, h; };

static int dumb_create(int fd, struct dumb *d, uint32_t w, uint32_t h)
{
	memset(d, 0, sizeof *d);
	struct drm_mode_create_dumb c; memset(&c, 0, sizeof c);
	c.width = w; c.height = h; c.bpp = 32;
	if (xioctl(fd, DRM_IOCTL_MODE_CREATE_DUMB, &c)) { logm("CREATE_DUMB %ux%u: %s", w, h, strerror(errno)); return -1; }
	d->handle = c.handle; d->pitch = c.pitch; d->size = c.size; d->w = w; d->h = h;
	struct drm_mode_fb_cmd2 f; memset(&f, 0, sizeof f);
	f.width = w; f.height = h; f.pixel_format = DRM_FORMAT_XRGB8888; f.handles[0] = d->handle; f.pitches[0] = d->pitch;
	if (xioctl(fd, DRM_IOCTL_MODE_ADDFB2, &f)) {
		struct drm_mode_fb_cmd o; memset(&o, 0, sizeof o);
		o.width = w; o.height = h; o.pitch = d->pitch; o.bpp = 32; o.depth = 24; o.handle = d->handle;
		if (xioctl(fd, DRM_IOCTL_MODE_ADDFB, &o)) { logm("ADDFB2/ADDFB: %s", strerror(errno)); goto fail; }
		d->fb = o.fb_id;
	} else d->fb = f.fb_id;
	struct drm_mode_map_dumb m; memset(&m, 0, sizeof m); m.handle = d->handle;
	if (xioctl(fd, DRM_IOCTL_MODE_MAP_DUMB, &m)) { logm("MAP_DUMB: %s", strerror(errno)); goto fail; }
	d->map = mmap(NULL, d->size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, m.offset);
	if (d->map == MAP_FAILED) { d->map = NULL; logm("mmap dumb: %s", strerror(errno)); goto fail; }
	return 0;
fail:
	if (d->fb) { uint32_t id = d->fb; xioctl(fd, DRM_IOCTL_MODE_RMFB, &id); d->fb = 0; }
	{ struct drm_mode_destroy_dumb dd = { .handle = d->handle }; xioctl(fd, DRM_IOCTL_MODE_DESTROY_DUMB, &dd); }
	return -1;
}

static void dumb_destroy(int fd, struct dumb *d)
{
	if (d->map) munmap(d->map, d->size);
	if (d->fb) { uint32_t id = d->fb; xioctl(fd, DRM_IOCTL_MODE_RMFB, &id); }
	if (d->handle) { struct drm_mode_destroy_dumb dd = { .handle = d->handle }; xioctl(fd, DRM_IOCTL_MODE_DESTROY_DUMB, &dd); }
	memset(d, 0, sizeof *d);
}

static uint64_t fnv(const uint8_t *p, uint32_t pitch, uint32_t w, uint32_t h)
{
	uint64_t x = 1469598103934665603ULL;
	for (uint32_t y = 0; y < h; y++) for (uint32_t i = 0; i < w * 4; i++) { x ^= p[(size_t)y * pitch + i]; x *= 1099511628211ULL; }
	return x;
}

/* ---------- daemon bookkeeping ---------- */
static pid_t daemon_pid(void)
{
	FILE *f = fopen(PIDFILE, "re");
	if (!f) return 0;
	long pid = 0;
	if (fscanf(f, "%ld", &pid) != 1) pid = 0;
	fclose(f);
	if (pid <= 1) return 0;
	char path[64], comm[32] = "";
	snprintf(path, sizeof path, "/proc/%ld/comm", pid);
	f = fopen(path, "re");
	if (!f) return 0;
	if (!fgets(comm, sizeof comm, f)) comm[0] = 0;
	fclose(f);
	comm[strcspn(comm, "\n")] = 0;
	return strcmp(comm, "capstan-splash") == 0 ? (pid_t)pid : 0;
}

static void write_file(const char *path, const char *s)
{
	char tmp[128]; snprintf(tmp, sizeof tmp, "%s.%d", path, (int)getpid());
	int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
	if (fd < 0) return;
	if (write(fd, s, strlen(s)) < 0) {}
	close(fd);
	if (rename(tmp, path)) unlink(tmp);
}

static struct pipe g_pipe; static struct dumb g_dumb; static int g_frame = -1, g_rot = ROT_0;
static int g_wrote_pid;
static int g_milestone;
static int g_rootfs;   /* 2.6: started by `late N` with no daemon (root-fs start) */
static int pace_mode = PACE_90;
static double exp_late1 = DEF_LATE1, exp_late2 = DEF_LATE2, exp_end = DEF_TAKEOVER;
static double est_late2 = DEF_LATE2, est_end = DEF_TAKEOVER;
static double t0_mono, t_late1 = -1, t_late2 = -1, t_end = -1;
static double p_now, p_anchor, t_anchor, pace_speed, p_aim, asymp_tau;
static const char *g_exit_why = "";
static int g_ours_on_crtc = 1;
static void write_state(const char *what)
{
	char s[640];
	snprintf(s, sizeof s, "pid=%d\nstate=%s\ncard=%s\nconnector=%u\ncrtc=%u\nmode=%ux%u@%.3f\nrotate=%s\nfb=%u\nframe=%d\nprogress=%.4f\nmilestone=%d\nmaster=dropped\n",
		(int)getpid(), what, g_pipe.card, g_pipe.conn, g_pipe.crtc, g_pipe.mode.hdisplay, g_pipe.mode.vdisplay,
		mode_hz(&g_pipe.mode), rot_name(g_rot), g_dumb.fb, g_frame, p_now, g_milestone);
	write_file(STATEFILE, s);
}


/* ---------- progress bar + pacing ---------- */

static int map_xy(int ix, int iy, int rot, uint32_t mw, uint32_t mh, int *dx, int *dy)
{
	int vw = rot == ROT_0 ? IMG_W : IMG_H, vh = rot == ROT_0 ? IMG_H : IMG_W;
	int ox = ((int)mw - vw) / 2, oy = ((int)mh - vh) / 2;
	int vx, vy;
	if (rot == ROT_CW) { vx = IMG_H - 1 - iy; vy = ix; }
	else if (rot == ROT_CCW) { vx = iy; vy = IMG_W - 1 - ix; }
	else { vx = ix; vy = iy; }
	*dx = vx + ox; *dy = vy + oy;
	return *dx >= 0 && *dy >= 0 && *dx < (int)mw && *dy < (int)mh;
}

/* Write only the 240x3 bar rectangle into the scanout (or a render buffer). p in [0,1]. */
static void bar_paint(uint8_t *dst, uint32_t pitch, uint32_t mw, uint32_t mh, int rot, double p)
{
	int fill, row, col, dx, dy;
	if (p < 0) p = 0;
	if (p > 1) p = 1;
	fill = (int)(p * g_bw + 0.5);
	if (fill < 0) fill = 0;
	if (fill > g_bw) fill = g_bw;
	for (row = 0; row < g_bh; row++) {
		for (col = 0; col < g_bw; col++) {
			uint32_t pix = (col < fill) ? bar_full_pix[row * g_bw + col]
			                            : bar_empty_pix[row * g_bw + col];
			if (!map_xy(g_bx + col, g_by + row, rot, mw, mh, &dx, &dy)) continue;
			*(uint32_t *)(dst + (size_t)dy * pitch + (size_t)dx * 4) = pix;
		}
	}
	__sync_synchronize();
}

static int load_timings(const char *path)
{
	char line[256];
	double s1[ROLLING_N], s2[ROLLING_N], s3[ROLLING_N];
	int n = 0;
	FILE *f = fopen(path, "re");
	if (!f) return 0;
	while (fgets(line, sizeof line, f)) {
		double a, b, c;
		char *p = line;
		while (*p == ' ' || *p == '\t') p++;
		if (*p == '#' || *p == '\n' || *p == 0) continue;
		if (sscanf(p, "%lf %lf %lf", &a, &b, &c) != 3) continue;
		if (!(a > 0.05 && b > a && c > b && c < 180)) continue;
		if (n == ROLLING_N) { memmove(s1, s1 + 1, (ROLLING_N - 1) * sizeof *s1); memmove(s2, s2 + 1, (ROLLING_N - 1) * sizeof *s2); memmove(s3, s3 + 1, (ROLLING_N - 1) * sizeof *s3); n--; }
		s1[n] = a; s2[n] = b; s3[n] = c; n++;
	}
	fclose(f);
	if (!n) return 0;
	double a = 0, b = 0, c = 0;
	for (int i = 0; i < n; i++) { a += s1[i]; b += s2[i]; c += s3[i]; }
	exp_late1 = a / n; exp_late2 = b / n; exp_end = c / n;
	/* If we have not had a milestone yet, also refresh the running estimate. */
	if (g_milestone == 0) { est_late2 = exp_late2; est_end = exp_end; }
	logm("loaded timings from %s (n=%d): late1=%.3f late2=%.3f end=%.3f", path, n, exp_late1, exp_late2, exp_end);
	return 1;
}

static void try_load_cached_timings(void)
{
	if (load_timings(TIMINGS_NEWROOT)) return;
	load_timings(TIMINGS_ROOT);
}

/* 2.6: mean of the last ROLLING_N usable takeovers ("<takeover> [boot id]" lines) in a root-fs timings file. */
static int load_rootfs_timings(const char *path, double *mean)
{
	char line[256];
	double v[ROLLING_N];
	int n = 0;
	FILE *f = fopen(path, "re");
	if (!f) return 0;
	while (fgets(line, sizeof line, f)) {
		double a;
		char *p = line;
		while (*p == ' ' || *p == '\t') p++;
		if (*p == '#' || *p == '\n' || *p == 0) continue;
		if (sscanf(p, "%lf", &a) != 1 || !(a > 0.3 && a < 180)) continue;
		if (n == ROLLING_N) { memmove(v, v + 1, (ROLLING_N - 1) * sizeof *v); n--; }
		v[n++] = a;
	}
	fclose(f);
	if (!n) return 0;
	double sum = 0;
	for (int i = 0; i < n; i++) sum += v[i];
	*mean = sum / n;
	return n;
}

/* 2.6: a root-fs start has no milestones to come, so pace straight to the expected handover. */
static void rootfs_pacing(const char *path)
{
	double m = 0;
	int n = load_rootfs_timings(path, &m);
	if (!n) {
		logm("root-fs start (no initramfs splash): no root-fs timings yet in %s; expected handover %.3fs", path, est_end);
		return;
	}
	exp_end = est_end = m;
	g_milestone = 2;
	p_aim = PACE_RATIO;
	logm("root-fs start (no initramfs splash): %d root-fs boot(s) in %s, expected handover %.3fs", n, path, m);
}

static void apply_ratio(double ratio, double t, int allow_shrink)
{
	double new_end;
	if (ratio < 0.4) ratio = 0.4;
	new_end = exp_end * ratio;
	if (!allow_shrink && new_end < est_end) return;
	est_late2 = exp_late2 * ratio;
	est_end = new_end;
	if (est_end < t + 0.4) est_end = t + 0.4;
}

/* C1 entry: match the current slope so the curve does not show a knee. */
static void enter_asymp(double t, double p)
{
	double s;
	pace_mode = PACE_ASYMP;
	t_anchor = t;
	p_anchor = p;
	if (p_anchor > ASYMP_CAP - 0.002) p_anchor = ASYMP_CAP - 0.002;
	if (p_anchor < 0) p_anchor = 0;
	s = pace_speed;
	if (s < 1e-6) s = 1e-6;
	asymp_tau = (ASYMP_CAP - p_anchor) / s;
	/* Keep a tiny floor only to avoid a zero tau; do not force a 1 s flatten
	 * (that would hook the early/normal landing). Late boots enter with a
	 * already-small slope, so their tau is naturally large. */
	if (asymp_tau < 0.05) asymp_tau = 0.05;
	if (asymp_tau > 120) asymp_tau = 120;
	pace_speed = (ASYMP_CAP - p_anchor) / asymp_tau;
}

static void set_speed(double t, double p, int allow_speedup)
{
	double rem = est_end - t, dist = p_aim - p, new_s;
	if (dist < 0) dist = 0;
	if (rem < 0.4 || p >= ASYMP_CAP - 0.002) {
		enter_asymp(t, p);
		return;
	}
	new_s = dist / rem;
	if (!allow_speedup && new_s > pace_speed) new_s = pace_speed;
	if (new_s < 0) new_s = 0;
	pace_speed = new_s;
	t_anchor = t;
	p_anchor = p;
	pace_mode = (g_milestone >= 2) ? PACE_FINISH : PACE_90;
}

/* If the next expected milestone is overdue, stretch the remaining-time
 * estimate by the observed lateness ratio and drop the slope smoothly.
 * Overdue updates never raise the speed and never shrink the estimate. */
static void on_overdue(double t, double p)
{
	if (pace_mode == PACE_FILL || pace_mode == PACE_ASYMP) return;
	if (g_milestone < 1 && t > exp_late1) {
		apply_ratio(t / exp_late1, t, 0);
		p_aim = PACE_RATIO;
		set_speed(t, p, 0);
	} else if (g_milestone == 1 && t > est_late2) {
		apply_ratio(t / exp_late2, t, 0);
		p_aim = PACE_RATIO;
		set_speed(t, p, 0);
	} else if (g_milestone >= 2 && t >= est_end) {
		enter_asymp(t, p);
	}
}

static double target_p(double t)
{
	if (t < 0) t = 0;
	if (pace_mode == PACE_FILL) {
		double u = (t - t_anchor) / FILL_S;
		if (u < 0) u = 0;
		if (u > 1) u = 1;
		return p_anchor + (1.0 - p_anchor) * u;
	}
	if (pace_mode == PACE_ASYMP) {
		double tau = (asymp_tau > 0.05) ? asymp_tau : 0.05;
		double e = exp_neg((t - t_anchor) / tau);
		double q = ASYMP_CAP - (ASYMP_CAP - p_anchor) * e;
		if (q > ASYMP_CAP) q = ASYMP_CAP;
		pace_speed = (ASYMP_CAP - p_anchor) / tau * e;
		return q;
	}
	/* PACE_90 / PACE_FINISH: linear at the last set speed, then maybe retune. */
	{
		double q = p_anchor + pace_speed * (t - t_anchor);
		if (q < 0) q = 0;
		if (q >= ASYMP_CAP || t >= est_end) {
			enter_asymp(t, q >= ASYMP_CAP ? ASYMP_CAP - 0.002 : q);
			return target_p(t);
		}
		on_overdue(t, q);
		return q;
	}
}

static void on_milestone(int m)
{
	double t = now_s() - t0_mono;
	int late;
	if (m < 1) return;
	if (m == 1) {
		t_late1 = t;
		try_load_cached_timings();
		apply_ratio(t / exp_late1, t, 1);
		g_milestone = 1;
		p_aim = PACE_RATIO;
		late = t > exp_late1 * 1.02;
		if (p_now < PACE_RATIO && est_end > t + 0.4)
			set_speed(t, p_now, late ? 0 : 1);
		else
			enter_asymp(t, p_now);
		logm("late 1 at +%.3fs (expected %.3fs); est handover %.3fs; p=%.3f speed=%.4f",
			t, exp_late1, est_end, p_now, pace_speed);
		return;
	}
	/* late 2: on time / early, overcompensate toward 100% at the new estimate.
	 * If this milestone itself is late, do not raise the slope — keep a gradual
	 * (C1) approach to the cap, as the mirror of the early-boot speed-up. */
	t_late2 = t;
	apply_ratio(t / exp_late2, t, 1);
	g_milestone = 2;
	p_aim = 1.0;
	late = t > exp_late2 * 1.02;
	if (late) {
		double rem, s, tau, tau_match;
		if (p_now >= ASYMP_CAP - 0.002) { enter_asymp(t, p_now); return; }
		rem = est_end - t;
		if (rem < 1) rem = 1;
		s = pace_speed;
		if (s < 1e-6) s = 1e-6;
		tau_match = (ASYMP_CAP - p_now) / s;
		tau = tau_match > rem ? tau_match : rem;
		if (tau > 2 * tau_match && tau_match > 0.5) tau = 2 * tau_match;
		pace_mode = PACE_ASYMP;
		t_anchor = t;
		p_anchor = p_now;
		if (p_anchor > ASYMP_CAP - 0.002) p_anchor = ASYMP_CAP - 0.002;
		if (p_anchor < 0) p_anchor = 0;
		asymp_tau = tau;
		pace_speed = (ASYMP_CAP - p_anchor) / asymp_tau;
		logm("late 2 at +%.3fs (expected %.3fs, late); tau=%.1fs p=%.3f est handover %.3fs",
			t, exp_late2, asymp_tau, p_now, est_end);
	} else if (p_now < 0.95 && est_end > t + 0.4) {
		set_speed(t, p_now, 1);
		logm("late 2 at +%.3fs (expected %.3fs); finish remaining %.3f in %.3fs",
			t, exp_late2, 1.0 - p_now, est_end - t);
	} else {
		enter_asymp(t, p_now);
		logm("late 2 at +%.3fs (expected %.3fs); already p=%.3f, approach asymptotically (est handover %.3fs)",
			t, exp_late2, p_now, est_end);
	}
}

static void start_quick_fill(void)
{
	double t = now_s() - t0_mono;
	p_anchor = p_now;
	t_anchor = t;
	pace_mode = PACE_FILL;
}

static double g_t_start;

static void write_times(void)
{
	char s[640];
	double tend = (t_end >= 0) ? t_end : (t0_mono > 0 ? now_s() - t0_mono : -1);
	int n = snprintf(s, sizeof s,
		"t0_from_start=%.3f\nlate1=%.3f\nlate2=%.3f\ntakeover=%.3f\nprogress=%.4f\nwhy=%s\nstart=%s\n",
		(t0_mono > 0 && g_t_start > 0) ? (t0_mono - g_t_start) : -1,
		t_late1, t_late2, tend, p_now, g_exit_why[0] ? g_exit_why : "unknown", g_rootfs ? "rootfs" : "initramfs");
	if (n > 0) write_file(TIMESFILE, s);
	/* The post-boot capstan-splash-timings.service (record) appends to the rolling file. */
}

static void unlink_run_files(void)
{
	if (g_wrote_pid) {
		unlink(PIDFILE);
		unlink(STATEFILE);
		g_wrote_pid = 0;
	}
}

/* ---------- commands ---------- */
static int cmd_probe(const char *card_arg, const char *frame, int alloc)
{
	char card[64];
	quiet_stderr = 1; kmsg_fd = -1;          /* probe talks on stdout only */
	if (find_card(card, sizeof card, card_arg, 0)) { printf("no KMS card found (sysfs card*-* connector dirs)\n"); return 2; }
	int fd = open(card, O_RDWR | O_CLOEXEC);
	if (fd < 0) { printf("open %s: %s\n", card, strerror(errno)); return 2; }
	/* Never hold master in probe mode: if the open auto-granted it (no other master), give it back at once. */
	int dr = ioctl(fd, DRM_IOCTL_DROP_MASTER, 0), de = errno;
	printf("%s\ncard: %s\nmaster: %s\n", VERSION_STR, card,
		dr == 0 ? "WAS auto-granted (no other master existed) -> dropped immediately" :
		de == EINVAL ? "not master (another client, e.g. Hyprland, holds it) - expected" :
		de == EACCES ? "unknown (no CAP_SYS_ADMIN to call DROP_MASTER)" : strerror(de));
	char name[64] = "", date[64] = "", desc[128] = "";
	struct drm_version v; memset(&v, 0, sizeof v);
	v.name = name; v.name_len = sizeof name - 1; v.date = date; v.date_len = sizeof date - 1; v.desc = desc; v.desc_len = sizeof desc - 1;
	if (xioctl(fd, DRM_IOCTL_VERSION, &v) == 0) printf("driver: %s %d.%d.%d (%s, %s)\n", name, v.version_major, v.version_minor, v.version_patchlevel, desc, date);
	struct drm_get_cap cap = { .capability = DRM_CAP_DUMB_BUFFER };
	if (xioctl(fd, DRM_IOCTL_GET_CAP, &cap) == 0) printf("cap dumb_buffer: %llu\n", (unsigned long long)cap.value);
	cap.capability = DRM_CAP_DUMB_PREFER_SHADOW; cap.value = 0;
	if (xioctl(fd, DRM_IOCTL_GET_CAP, &cap) == 0) printf("cap dumb_prefer_shadow: %llu\n", (unsigned long long)cap.value);
	struct pipe p; memset(&p, 0, sizeof p);
	int rc = choose_pipe(fd, &p, 0, 1);
	/* planes (per-file client cap, harmless) */
	struct drm_set_client_cap cc = { .capability = DRM_CLIENT_CAP_UNIVERSAL_PLANES, .value = 1 };
	if (xioctl(fd, DRM_IOCTL_SET_CLIENT_CAP, &cc) == 0) {
		uint32_t pl[16]; struct drm_mode_get_plane_res pr; memset(&pr, 0, sizeof pr);
		pr.count_planes = 16; pr.plane_id_ptr = (uintptr_t)pl;
		if (xioctl(fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &pr) == 0 && pr.count_planes <= 16) {
			for (uint32_t i = 0; i < pr.count_planes; i++) {
				uint32_t fm[64]; struct drm_mode_get_plane gp; memset(&gp, 0, sizeof gp);
				gp.plane_id = pl[i]; gp.count_format_types = 64; gp.format_type_ptr = (uintptr_t)fm;
				if (xioctl(fd, DRM_IOCTL_MODE_GETPLANE, &gp)) continue;
				printf("plane %u: crtc=%u fb=%u possible_crtcs=0x%x formats:", gp.plane_id, gp.crtc_id, gp.fb_id, gp.possible_crtcs);
				int xr24 = 0;
				for (uint32_t f = 0; f < gp.count_format_types && f < 64; f++) {
					printf(" %.4s", (char *)&fm[f]); if (fm[f] == DRM_FORMAT_XRGB8888) xr24 = 1; }
				printf("%s\n", xr24 ? "  [XR24 ok]" : "  [no XR24]");
			}
		}
		cc.value = 0; xioctl(fd, DRM_IOCTL_SET_CLIENT_CAP, &cc);
	}
	if (rc) { printf("RESULT: no usable connected connector/CRTC found\n"); close(fd); return 3; }
	int rot = pick_rot(ROT_AUTO, p.mode.hdisplay, p.mode.vdisplay);
	printf("would use: connector %u (%s) encoder %u crtc %u mode %ux%u@%.3f rotate=%s (current crtc fb=%u, mode %s)\n",
		p.conn, conn_type(p.conn_type), p.enc, p.crtc, p.mode.hdisplay, p.mode.vdisplay, mode_hz(&p.mode), rot_name(rot),
		p.cur_fb, p.crtc_valid ? "set" : "unset");
	if (alloc) {
		uint32_t *img = NULL;
		if (frame && !(img = load_frame(frame))) { printf("frame load failed\n"); close(fd); return 4; }
		struct dumb d;
		if (dumb_create(fd, &d, p.mode.hdisplay, p.mode.vdisplay)) { printf("RESULT: dumb buffer/ADDFB/mmap FAILED (%s)\n", strerror(errno)); free(img); close(fd); return 5; }
		printf("off-screen dumb: handle=%u pitch=%u size=%llu fb=%u (never attached to a CRTC)\n", d.handle, d.pitch, (unsigned long long)d.size, d.fb);
		if (img) {
			double t0 = now_s();
			blit(d.map, d.pitch, d.w, d.h, img, rot);
			double t1 = now_s();
			uint8_t *ref = malloc((size_t)d.pitch * d.h);
			if (ref) {
				memset(ref, 0, (size_t)d.pitch * d.h);
				blit(ref, d.pitch, d.w, d.h, img, rot);
				printf("blit %.1f ms, readback %s (fnv %016llx)\n", (t1 - t0) * 1000,
					fnv(d.map, d.pitch, d.w, d.h) == fnv(ref, d.pitch, d.w, d.h) ? "matches" : "MISMATCH",
					(unsigned long long)fnv(d.map, d.pitch, d.w, d.h));
				free(ref);
			}
		}
		dumb_destroy(fd, &d);
		printf("off-screen buffer freed\n");
		free(img);
	}
	struct drm_mode_crtc gc;
	if (get_crtc(fd, p.crtc, &gc) == 0) printf("crtc %u fb after probe: %u (%s)\n", p.crtc, gc.fb_id, gc.fb_id == p.cur_fb ? "unchanged" : "CHANGED by someone");
	close(fd);
	printf("RESULT: OK\n");
	return 0;
}

struct startopt { const char *card; double wait_card, timeout, ready_wait; int rot, foreground, nopid; const char *frames[MAXFRAMES]; int nframes;
                  const char *theme, *pack, *pack_cache; };

static int our_fb_on_crtc(int fd)
{
	struct drm_mode_crtc gc;
	if (fd < 0) return 0;
	if (get_crtc(fd, g_pipe.crtc, &gc) == 0 && gc.fb_id != 0 && gc.fb_id != g_dumb.fb) return 0;
	if (get_crtc(fd, g_pipe.crtc, &gc) == 0 && gc.fb_id == g_dumb.fb) return 1;
	/* If GETCRTC fails, be conservative: do not try to draw over a compositor. */
	return 0;
}

static int daemon_main(struct startopt *o, int readyfd)
{
	uint32_t *img[MAXFRAMES] = { 0 };
	int fd = -1, rc = 0;
	g_t_start = now_s();
	if (!o->nopid && daemon_pid()) { logm("already running (pid %d); not starting another", (int)daemon_pid()); goto out; }
	/* 2.4: a valid theme pack replaces frame 0 and the bar; otherwise the built-in frame and --variant colours. */
	if (o->pack && o->theme && strcmp(o->theme, "default")) img[0] = load_pack_pref(o->pack, o->pack_cache, o->theme);
	if (!img[0] && o->nframes) img[0] = load_frame_or_pack(o->frames[0]);   /* the built-in fallback (frame or pack) */
	for (int i = 1; i < o->nframes; i++) img[i] = load_frame(o->frames[i]);
	if (!img[0]) { logm("first frame unusable; no splash"); goto out; }
	/* Cheap cached copy, if any, for the initramfs stage. Missing file is fine. */
	try_load_cached_timings();
	est_late2 = exp_late2;
	est_end = exp_end;
	p_aim = PACE_RATIO;
	asymp_tau = ASYMP_TAU;
	if (g_rootfs) rootfs_pacing(TIMINGS_ROOTFS);
	if (find_card(g_pipe.card, sizeof g_pipe.card, o->card, o->wait_card)) { logm("no KMS card after %.0fs; no splash", o->wait_card); goto out; }
	fd = open(g_pipe.card, O_RDWR | O_CLOEXEC);
	if (fd < 0) { logm("open %s: %s", g_pipe.card, strerror(errno)); goto out; }
	if (choose_pipe(fd, &g_pipe, 1, 0)) { logm("no connected connector/CRTC on %s", g_pipe.card); goto out; }
	g_rot = pick_rot(o->rot, g_pipe.mode.hdisplay, g_pipe.mode.vdisplay);
	if (dumb_create(fd, &g_dumb, g_pipe.mode.hdisplay, g_pipe.mode.vdisplay)) goto out;
	blit(g_dumb.map, g_dumb.pitch, g_dumb.w, g_dumb.h, img[0], g_rot);
	bar_paint(g_dumb.map, g_dumb.pitch, g_dumb.w, g_dumb.h, g_rot, 0);
	g_frame = 0;
	if (now_s() - g_t_start > o->ready_wait + o->wait_card) { logm("too late for the modeset; giving up"); goto out; }
	struct drm_mode_crtc sc; memset(&sc, 0, sizeof sc);
	uint32_t conn = g_pipe.conn;
	sc.crtc_id = g_pipe.crtc; sc.fb_id = g_dumb.fb; sc.set_connectors_ptr = (uintptr_t)&conn; sc.count_connectors = 1;
	sc.mode = g_pipe.mode; sc.mode_valid = 1;
	if (xioctl(fd, DRM_IOCTL_MODE_SETCRTC, &sc)) {
		logm("SETCRTC: %s (%s); no splash", strerror(errno), errno == EACCES ? "someone else is DRM master" : "modeset failed");
		goto out;
	}
	/* Give master back immediately: the scanout keeps our buffer, the bar is a plain in-place write. */
	if (ioctl(fd, DRM_IOCTL_DROP_MASTER, 0)) {
		logm("DROP_MASTER failed: %s; closing the device so master is released", strerror(errno));
		goto out;
	}
	t0_mono = now_s();
	p_now = 0;
	p_anchor = 0;
	t_anchor = 0;
	pace_mode = PACE_90;
	pace_speed = PACE_RATIO / (est_end > 1 ? est_end : 1);
	if (!o->nopid) { char pb[32]; snprintf(pb, sizeof pb, "%d\n", (int)getpid()); write_file(PIDFILE, pb); g_wrote_pid = 1; write_state("showing"); }
	logm("showing frame 0 on %s crtc %u %ux%u@%.3f rotate=%s variant=%s, master dropped, %.0f ms after start (bar animated, expected handover %.1fs)",
		g_pipe.card, g_pipe.crtc, g_pipe.mode.hdisplay, g_pipe.mode.vdisplay, mode_hz(&g_pipe.mode), rot_name(g_rot), g_variant, (t0_mono - g_t_start) * 1000, est_end);
	if (readyfd >= 0) { if (write(readyfd, "R", 1) < 0) {} close(readyfd); readyfd = -1; }

	sigset_t ss; sigemptyset(&ss);
	sigaddset(&ss, SIGUSR1); sigaddset(&ss, SIGTERM); sigaddset(&ss, SIGINT); sigaddset(&ss, SIGHUP);
	double deadline = g_t_start + o->timeout;
	const char *why = "timeout";
	int filling = 0;
	double fill_until = 0;
	for (;;) {
		double now = now_s();
		double left = deadline - now;
		if (left <= 0 && !filling) break;
		struct timespec ts = { 0, FRAME_NS };
		siginfo_t si;
		int s = sigtimedwait(&ss, &si, &ts);
		now = now_s();
		if (s == SIGUSR1) {
			int want = (si.si_code == SI_QUEUE) ? si.si_value.sival_int : g_milestone + 1;
			if (want > g_milestone) on_milestone(want);
			if (!o->nopid) write_state("showing");
			/* keep going into the paint below */
		} else if (s == SIGTERM || s == SIGINT || s == SIGHUP) {
			g_ours_on_crtc = our_fb_on_crtc(fd);
			if (g_ours_on_crtc && p_now < 1.0 && !filling) {
				why = "quit requested";
				start_quick_fill();
				filling = 1;
				fill_until = now_s() + FILL_S + 0.05;
				logm("quit: our FB still on the CRTC, quick-fill 200 ms from p=%.3f", p_now);
			} else {
				why = g_ours_on_crtc ? "quit requested" : "quit requested (CRTC already lost)";
				break;
			}
		} else {
			/* timeout of sigtimedwait, or EAGAIN: check CRTC */
			struct drm_mode_crtc gc;
			if (get_crtc(fd, g_pipe.crtc, &gc) == 0 && gc.fb_id != g_dumb.fb) {
				why = "compositor took over the CRTC";
				g_ours_on_crtc = 0;
				break; /* cannot draw; just exit */
			}
		}
		now = now_s();
		if (filling && now >= fill_until) { p_now = 1.0; bar_paint(g_dumb.map, g_dumb.pitch, g_dumb.w, g_dumb.h, g_rot, p_now); if (!o->nopid) write_state("showing"); break; }
		{
			double t = now - t0_mono;
			double want = target_p(t);
			if (want < p_now) want = p_now;   /* never go backwards */
			if (want > 1.0) want = 1.0;
			if (pace_mode != PACE_FILL && want >= 1.0) want = ASYMP_CAP; /* never 100% before handover */
			if (want != p_now) {
				p_now = want;
				bar_paint(g_dumb.map, g_dumb.pitch, g_dumb.w, g_dumb.h, g_rot, p_now);
			}
		}
		if (filling && p_now >= 1.0 - 1e-6) break;
	}
	t_end = (t0_mono > 0) ? (now_s() - t0_mono) : -1;
	g_exit_why = why;
	logm("exiting: %s (%.1f s after start, %.1f s after frame 0, p=%.3f)", why, now_s() - g_t_start, t_end, p_now);
	write_times();
	unlink_run_files();
out:
	unlink_run_files();
	if (readyfd >= 0) close(readyfd);
	/* close() releases master (if ever held) and removes our fb; if it is still scanned out the CRTC goes dark. */
	if (fd >= 0) close(fd);
	for (int i = 0; i < MAXFRAMES; i++) free(img[i]);
	return rc;
}

static int cmd_start(struct startopt *o)
{
	sigset_t ss; sigemptyset(&ss);
	sigaddset(&ss, SIGUSR1); sigaddset(&ss, SIGTERM); sigaddset(&ss, SIGINT); sigaddset(&ss, SIGHUP);
	if (o->foreground) { sigprocmask(SIG_BLOCK, &ss, NULL); return daemon_main(o, -1); }
	int pfd[2];
	if (pipe2(pfd, O_CLOEXEC)) return 0;
	pid_t pid = fork();
	if (pid < 0) return 0;
	if (pid == 0) {
		close(pfd[0]);
		setsid();
		if (fork() > 0) _exit(0);              /* double fork: reparent to PID 1, which reaps us */
		sigprocmask(SIG_BLOCK, &ss, NULL);
		signal(SIGPIPE, SIG_IGN);
		if (chdir("/")) {}
		int nul = open("/dev/null", O_RDWR);
		if (nul >= 0) { dup2(nul, 0); dup2(nul, 1); dup2(nul, 2); if (nul > 2) close(nul); }
		quiet_stderr = 1;
		_exit(daemon_main(o, pfd[1]));
	}
	close(pfd[1]);
	waitpid(pid, NULL, 0);
	/* wait (bounded) until the grandchild is showing the frame and has dropped master, or gave up */
	double end = now_s() + o->wait_card + o->ready_wait;
	char c;
	for (;;) {
		double left = end - now_s();
		if (left <= 0) break;
		fd_set rf; FD_ZERO(&rf); FD_SET(pfd[0], &rf);
		struct timeval tv = { (long)left, (long)((left - (long)left) * 1e6) };
		int r = select(pfd[0] + 1, &rf, NULL, NULL, &tv);
		if (r < 0 && errno == EINTR) continue;
		if (r > 0) { if (read(pfd[0], &c, 1) == 1) { close(pfd[0]); return 0; } break; }   /* EOF = child gave up */
		break;
	}
	close(pfd[0]);
	return 0;
}

static int cmd_frame(int n)
{
	pid_t p = daemon_pid();
	if (!p) { fprintf(stderr, "capstan-splash: no splash daemon running\n"); return 3; }
	union sigval v; v.sival_int = n;
	if (sigqueue(p, SIGUSR1, v)) { fprintf(stderr, "capstan-splash: sigqueue: %s\n", strerror(errno)); return 1; }
	return 0;
}

static int cmd_quit(int wait_ms)
{
	pid_t p = daemon_pid();
	if (!p) return 0;
	kill(p, SIGTERM);
	double end = now_s() + wait_ms / 1000.0;
	while (now_s() < end) { if (kill(p, 0) && errno == ESRCH) return 0; msleep(20); }
	if (daemon_pid() == p) { kill(p, SIGKILL); unlink(PIDFILE); unlink(STATEFILE); }
	return 0;
}

static int cmd_render(int argc, char **argv)
{
	uint32_t w = 0, h = 0, pitch = 0; int rot = ROT_AUTO; const char *in = NULL, *out = NULL;
	int have_p = 0; double progress = 0; const char *pack = NULL, *theme = NULL, *cache = NULL;
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--mode") && i + 1 < argc) sscanf(argv[++i], "%ux%u", &w, &h);
		else if (!strcmp(argv[i], "--pitch") && i + 1 < argc) pitch = strtoul(argv[++i], NULL, 0);
		else if (!strcmp(argv[i], "--rotate") && i + 1 < argc) { const char *r = argv[++i]; rot = !strcmp(r, "cw") ? ROT_CW : !strcmp(r, "ccw") ? ROT_CCW : !strcmp(r, "0") ? ROT_0 : ROT_AUTO; }
		else if (!strcmp(argv[i], "--progress") && i + 1 < argc) { progress = atof(argv[++i]); have_p = 1; }
		else if (!strcmp(argv[i], "--variant") && i + 1 < argc) set_variant(argv[++i]);
		else if (!strcmp(argv[i], "--pack") && i + 1 < argc) pack = argv[++i];
		else if (!strcmp(argv[i], "--theme") && i + 1 < argc) theme = argv[++i];
		else if (!strcmp(argv[i], "--pack-cache") && i + 1 < argc) cache = argv[++i];
		else if (!in) in = argv[i]; else out = argv[i];
	}
	if (!w || !h || !in || !out) { fprintf(stderr, "render --mode WxH [--pitch B] [--rotate R] [--progress P] [--variant V] [--pack F [--theme ID]] IN|- OUT\n"); return 2; }
	if (!pitch) pitch = w * 4;
	uint32_t *img = NULL;
	if (pack) {
		if (!theme) {   /* render: take the pack's own id */
			uint8_t hd[PACK_HDR]; static char pid[32]; struct stat st; int pf = open(pack, O_RDONLY | O_CLOEXEC);
			if (pf >= 0 && !fstat(pf, &st) && read(pf, hd, sizeof hd) == (ssize_t)sizeof hd && pack_header(hd, st.st_size, pid) >= 0) theme = pid;
			if (pf >= 0) close(pf);
		}
		img = cache ? load_pack_pref(pack, cache, theme) : load_pack(pack, theme, 0);
		if (!img) fprintf(stderr, "render: pack %s not usable, using %s\n", pack, in);
	}
	if (!img && strcmp(in, "-")) img = load_frame_or_pack(in);
	if (!img) return 1;
	uint8_t *buf = calloc(pitch, h);
	rot = pick_rot(rot, w, h);
	blit(buf, pitch, w, h, img, rot);
	if (have_p) bar_paint(buf, pitch, w, h, rot, progress);
	FILE *f = fopen(out, "wb");
	if (!f) return 1;
	for (uint32_t y = 0; y < h; y++) fwrite(buf + (size_t)y * pitch, 1, w * 4, f);   /* packed output */
	fclose(f);
	printf("rendered %ux%u pitch %u rotate=%s splash=%s", w, h, pitch, rot_name(rot), g_variant);
	if (have_p) printf(" progress=%.3f", progress);
	printf(" -> %s\n", out);
	return 0;
}

/* Trim the rolling timings file to the last ROLLING_N data lines. */
static int trim_timings(const char *path, const char *hdr)
{
	char *lines[64];
	int n = 0, i, fd;
	FILE *f = fopen(path, "re");
	char buf[256];
	if (!f) return 0;
	while (fgets(buf, sizeof buf, f) && n < 64) {
		char *p = buf;
		while (*p == ' ' || *p == '\t') p++;
		if (*p == '#' || *p == '\n' || *p == 0) continue;
		lines[n] = strdup(buf);
		if (lines[n]) n++;
	}
	fclose(f);
	fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
	if (fd < 0) { for (i = 0; i < n; i++) free(lines[i]); return 0; }
	if (write(fd, hdr, strlen(hdr)) < 0) {}
	i = n > ROLLING_N ? n - ROLLING_N : 0;
	for (; i < n; i++) { if (write(fd, lines[i], strlen(lines[i])) < 0) {} free(lines[i]); }
	for (i = 0; i < (n > ROLLING_N ? n - ROLLING_N : 0); i++) free(lines[i]);
	close(fd);
	return 1;
}

/* The initramfs daemon survives switch_root with its *root* still on the
 * initramfs. After init does mount --move /run /newroot/run, the daemon's
 * /run is no longer the tmpfs that systemd and this command see. So its
 * exit-time unlink of pid/state and write of .times miss the real /run.
 * This helper (runs in the real root) waits for the daemon to exit, harvests
 * times from .times if present else from the daemon's own journal lines, then
 * unlinks leftover pid/state. */
static int times_usable(double l1, double l2, double end)
{
	return l1 > 0 && l2 > l1 && end > l2 && end < 180;
}

static void parse_times_file(const char *path, double *l1, double *l2, double *end, int *rootfs)
{
	FILE *f = fopen(path, "re");
	char line[256];
	if (!f) return;
	while (fgets(line, sizeof line, f)) {
		if (!strncmp(line, "late1=", 6)) *l1 = atof(line + 6);
		else if (!strncmp(line, "late2=", 6)) *l2 = atof(line + 6);
		else if (!strncmp(line, "takeover=", 9)) *end = atof(line + 9);
		else if (!strncmp(line, "start=rootfs", 12)) *rootfs = 1;
	}
	fclose(f);
}

/* Scan a log stream (journalctl -b, a file, or dmesg) for the daemon's own
 * "late 1 at +XXs" / "exiting: ... YY s after frame 0" lines. Last match wins. */
static void parse_times_log(FILE *f, double *l1, double *l2, double *end, int *rootfs)
{
	char line[512];
	if (!f) return;
	while (fgets(line, sizeof line, f)) {
		const char *p;
		double v;
		if ((p = strstr(line, "late 1 at +")) && sscanf(p, "late 1 at +%lf", &v) == 1) *l1 = v;
		if ((p = strstr(line, "late 2 at +")) && sscanf(p, "late 2 at +%lf", &v) == 1) *l2 = v;
		if (strstr(line, "root-fs start (no initramfs splash)")) *rootfs = 1;
		if ((p = strstr(line, "s after frame 0")) ) {
			/* "... (62.4 s after start, 57.3 s after frame 0, p=0.982)" */
			const char *q = p;
			while (q > line && (q[-1] == '.' || q[-1] == ' ' || (q[-1] >= '0' && q[-1] <= '9'))) q--;
			if (sscanf(q, "%lf s after frame 0", &v) == 1) *end = v;
		}
	}
}

static void parse_times_journal_cmd(const char *cmd, double *l1, double *l2, double *end, int *rootfs)
{
	FILE *f = popen(cmd, "r");
	if (!f) return;
	parse_times_log(f, l1, l2, end, rootfs);
	pclose(f);
}

static void wait_for_daemon_exit(double wait_s)
{
	pid_t p;
	double deadline;
	if (wait_s <= 0) return;
	p = daemon_pid();
	if (!p) return;
	deadline = now_s() + wait_s;
	while (now_s() < deadline) {
		if (kill(p, 0) && errno == ESRCH) return;
		if (daemon_pid() != p) return;
		msleep(100);
	}
}

static void cleanup_stale_run_files(void)
{
	/* Only when no splash daemon is alive: leftover pid/state are from the
	 * initramfs instance that could not unlink the real /run after switch_root. */
	if (daemon_pid()) return;
	unlink(PIDFILE);
	unlink(STATEFILE);
}

static void mkdirs_for(const char *path)
{
	char dir[256]; snprintf(dir, sizeof dir, "%s", path);
	char *slash = strrchr(dir, '/');
	if (slash) { *slash = 0; mkdir(dir, 0755); }
	/* parent of /var/lib/capstan may also need to exist */
	mkdir("/var/lib", 0755);
	mkdir("/var/lib/capstan", 0755);
}

/* Last data line of a rolling timings file, or "" */
static void last_data_line(const char *path, char *last, size_t n)
{
	FILE *rf = fopen(path, "re");
	char buf[256];
	last[0] = 0;
	if (!rf) return;
	while (fgets(buf, sizeof buf, rf)) {
		char *p = buf;
		while (*p == ' ' || *p == '\t') p++;
		if (*p == '#' || *p == '\n' || *p == 0) continue;
		snprintf(last, n, "%s", p);
	}
	fclose(rf);
}

static void read_boot_id(const char *path, char *id, size_t n)
{
	FILE *f = fopen(path, "re");
	id[0] = 0;
	if (!f) return;
	if (fgets(id, (int)n, f)) id[strcspn(id, " \t\r\n")] = 0;
	fclose(f);
}

/* 2.6: one root-fs boot: "<takeover> <boot id>"; a second record of the same boot is skipped. */
static int record_rootfs(const char *path, double takeover, const char *boot_id, const char *src)
{
	char line[160], last[256];
	const char *id = boot_id[0] ? boot_id : "-";
	int m = snprintf(line, sizeof line, "%.3f %s\n", takeover, id);
	mkdirs_for(path);
	last_data_line(path, last, sizeof last);
	if (boot_id[0] && last[0]) {
		char *sp = strchr(last, ' ');
		if (sp) {
			char *e = sp + 1;
			e[strcspn(e, " \t\r\n")] = 0;
			if (!strcmp(e, boot_id)) { printf("record: root-fs boot %s already recorded, skip\n", boot_id); return 0; }
		}
	}
	int fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
	if (fd < 0) { fprintf(stderr, "capstan-splash record: %s: %s\n", path, strerror(errno)); return 0; }
	if (m > 0) { if (write(fd, line, (size_t)m) < 0) {} }
	close(fd);
	trim_timings(path, "# capstan-splash-timings-rootfs v1  (takeover, seconds after first frame; boot id)\n");
	printf("recorded root-fs takeover %.3f (boot %s) -> %s (from %s)\n", takeover, id, path, src ? src : "unknown");
	return 0;
}

static int cmd_record(int argc, char **argv)
{
	const char *timings = TIMINGS_ROOT, *from = TIMESFILE, *journal = NULL, *rootfs_timings = TIMINGS_ROOTFS;
	const char *boot_id_arg = NULL;
	double late1 = -1, late2 = -1, takeover = -1, wait_s = 0;
	int rootfs = 0;
	const char *src = NULL;
	char boot_id[64];
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--timings") && i + 1 < argc) timings = argv[++i];
		else if (!strcmp(argv[i], "--from") && i + 1 < argc) from = argv[++i];
		else if (!strcmp(argv[i], "--journal") && i + 1 < argc) journal = argv[++i];
		else if (!strcmp(argv[i], "--wait") && i + 1 < argc) wait_s = atof(argv[++i]);
		else if (!strcmp(argv[i], "--rootfs-timings") && i + 1 < argc) rootfs_timings = argv[++i];
		else if (!strcmp(argv[i], "--boot-id") && i + 1 < argc) boot_id_arg = argv[++i];
	}
	wait_for_daemon_exit(wait_s);
	parse_times_file(from, &late1, &late2, &takeover, &rootfs);
	if (times_usable(late1, late2, takeover) || (rootfs && takeover > 0.3 && takeover < 180)) src = from;
	if (!src && journal) {
		FILE *f = fopen(journal, "re");
		if (f) { parse_times_log(f, &late1, &late2, &takeover, &rootfs); fclose(f); }
		if (times_usable(late1, late2, takeover) || rootfs) src = journal;
	}
	if (!src && !journal) {
		/* Current boot. kmsg from the initramfs daemon shows up as
		 * "capstan-splash[pid]: ..." in the journal; -t may not match. */
		parse_times_journal_cmd("journalctl -b -o cat --no-pager 2>/dev/null", &late1, &late2, &takeover, &rootfs);
		if (times_usable(late1, late2, takeover) || rootfs) src = "journal";
		else {
			parse_times_journal_cmd("dmesg 2>/dev/null", &late1, &late2, &takeover, &rootfs);
			if (times_usable(late1, late2, takeover) || rootfs) src = "dmesg";
		}
	}
	cleanup_stale_run_files();
	if (!times_usable(late1, late2, takeover)) {
		/* 2.6: a root-fs start never has late 1 / late 2; its takeover alone goes to the root-fs file. */
		if (rootfs && late1 < 0 && late2 < 0 && takeover > 0.3 && takeover < 180) {
			if (boot_id_arg) snprintf(boot_id, sizeof boot_id, "%s", boot_id_arg);
			else read_boot_id(BOOT_ID_PATH, boot_id, sizeof boot_id);
			return record_rootfs(rootfs_timings, takeover, boot_id, src);
		}
		fprintf(stderr, "capstan-splash record: no usable times (late1=%.3f late2=%.3f takeover=%.3f%s)\n",
			late1, late2, takeover, rootfs ? ", root-fs start" : "");
		return 0; /* never fail the boot */
	}
	mkdirs_for(timings);
	{
		char line[128], last[256];
		last_data_line(timings, last, sizeof last);
		int m = snprintf(line, sizeof line, "%.3f %.3f %.3f\n", late1, late2, takeover);
		if (m > 0 && last[0] && !strcmp(last, line)) {
			printf("record: last line already %.3f %.3f %.3f, skip\n", late1, late2, takeover);
			return 0;
		}
		int fd = open(timings, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
		if (fd < 0) { fprintf(stderr, "capstan-splash record: %s: %s\n", timings, strerror(errno)); return 0; }
		if (m > 0) { if (write(fd, line, (size_t)m) < 0) {} }
		close(fd);
	}
	trim_timings(timings, "# capstan-splash-timings v1  (late1 late2 takeover, seconds after first frame)\n");
	printf("recorded %.3f %.3f %.3f -> %s (from %s)\n", late1, late2, takeover, timings, src ? src : "unknown");
	return 0;
}

struct boot_script { const char *name; double late1, late2, end; int crtc_stolen; };

static int cmd_simulate(int argc, char **argv)
{
	const char *boot = "normal", *outdir = ".";
	double hz = 30, ev_l1 = -1, ev_l2 = -1, ev_end = -1;
	int crtc_stolen = 1;
	const char *rootfs_file = NULL;
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--boot") && i + 1 < argc) boot = argv[++i];
		else if (!strcmp(argv[i], "--rootfs-timings") && i + 1 < argc) rootfs_file = argv[++i];
		else if (!strcmp(argv[i], "--out") && i + 1 < argc) outdir = argv[++i];
		else if (!strcmp(argv[i], "--hz") && i + 1 < argc) hz = atof(argv[++i]);
		else if (!strcmp(argv[i], "--late1") && i + 1 < argc) ev_l1 = atof(argv[++i]);
		else if (!strcmp(argv[i], "--late2") && i + 1 < argc) ev_l2 = atof(argv[++i]);
		else if (!strcmp(argv[i], "--end") && i + 1 < argc) ev_end = atof(argv[++i]);
		else if (!strcmp(argv[i], "--keep-crtc")) crtc_stolen = 0;
	}
	if (hz < 1) hz = 1;
	if (!rootfs_file && (ev_l1 < 0 || ev_l2 < 0 || ev_end < 0)) {
		if (!strcmp(boot, "early")) { ev_l1 = 31.0; ev_l2 = 37.0; ev_end = 42.0; }
		else if (!strcmp(boot, "late")) { ev_l1 = 62.0; ev_l2 = 78.0; ev_end = 95.0; }
		else if (!strcmp(boot, "verylate") || !strcmp(boot, "very-late")) {
			boot = "verylate";
			ev_l1 = DEF_LATE1 * 2; ev_l2 = DEF_LATE2 * 2; ev_end = DEF_TAKEOVER * 2;
		}
		else { boot = "normal"; ev_l1 = DEF_LATE1; ev_l2 = DEF_LATE2; ev_end = DEF_TAKEOVER; }
	}
	use_sim_clock = 1;
	sim_t = 0;
	quiet_stderr = 1;
	kmsg_fd = -1;
	t0_mono = 0;
	g_t_start = 0;
	p_now = 0;
	p_anchor = 0;
	t_anchor = 0;
	p_aim = PACE_RATIO;
	asymp_tau = ASYMP_TAU;
	pace_mode = PACE_90;
	est_late2 = DEF_LATE2;
	est_end = DEF_TAKEOVER;
	pace_speed = PACE_RATIO / est_end;
	g_milestone = 0;
	t_late1 = t_late2 = t_end = -1;
	exp_late1 = DEF_LATE1; exp_late2 = DEF_LATE2; exp_end = DEF_TAKEOVER;
	est_late2 = DEF_LATE2; est_end = DEF_TAKEOVER;
	/* 2.6: --rootfs-timings FILE simulates a root-fs start (no milestones) paced from FILE; --end is the takeover. */
	if (rootfs_file) {
		g_rootfs = 1;
		rootfs_pacing(rootfs_file);
		pace_speed = PACE_RATIO / (est_end > 1 ? est_end : 1);
		ev_l1 = ev_l2 = 1e9;
		if (ev_end < 0) ev_end = est_end;
		if (!strcmp(boot, "normal")) boot = "rootfs";
	}
	{
		char path[256];
		snprintf(path, sizeof path, "%s/progress-%s.csv", outdir, boot);
		FILE *csv = fopen(path, "w");
		if (!csv) { perror(path); return 1; }
		fprintf(csv, "t,progress,mode,milestone\n");
		/* bar-anim: one 240x3 row-stack every 100 ms, saved as a raw + later PNG */
		int nsnap = (int)(ev_end / 0.1) + 3;
		uint8_t *strips = calloc((size_t)nsnap, BAR_W * BAR_H * 4);
		int nstrips = 0;
		double dt = 1.0 / hz;
		int did1 = 0, did2 = 0, filling = 0;
		double fill_until = 0;
		for (;;) {
			if (!did1 && sim_t + 1e-9 >= ev_l1) { on_milestone(1); did1 = 1; }
			if (!did2 && sim_t + 1e-9 >= ev_l2) { on_milestone(2); did2 = 1; }
			if (!filling && sim_t + 1e-9 >= ev_end) {
				if (crtc_stolen) {
					t_end = sim_t;
					g_exit_why = "compositor took over the CRTC";
					break;
				}
				start_quick_fill();
				filling = 1;
				fill_until = sim_t + FILL_S;
			}
			double want = target_p(sim_t);
			if (want < p_now) want = p_now;
			if (want > 1.0) want = 1.0;
			if (pace_mode != PACE_FILL && want >= 1.0) want = ASYMP_CAP;
			p_now = want;
			fprintf(csv, "%.4f,%.5f,%d,%d\n", sim_t, p_now, pace_mode, g_milestone);
			/* snapshot every 100 ms */
			if (nstrips < nsnap && (nstrips == 0 || sim_t + 1e-9 >= nstrips * 0.1)) {
				/* paint into a tiny BAR_W x BAR_H buffer at rot=0 */
				uint8_t tmp[BAR_H * ((BAR_X + BAR_W) * 4)]; /* not used */
				(void)tmp;
				uint8_t *dst = strips + (size_t)nstrips * BAR_W * BAR_H * 4;
				int fill = (int)(p_now * BAR_W + 0.5);
				if (fill < 0) fill = 0;
								if (fill > BAR_W) fill = BAR_W;
				for (int row = 0; row < BAR_H; row++)
					for (int col = 0; col < BAR_W; col++) {
						uint32_t pix = (col < fill) ? bar_full_pix[row * BAR_W + col]
						                            : bar_empty_pix[row * BAR_W + col];
						memcpy(dst + ((size_t)row * BAR_W + col) * 4, &pix, 4);
					}
				nstrips++;
			}
			if (filling && sim_t >= fill_until) { p_now = 1.0; t_end = sim_t; g_exit_why = "quit requested"; break; }
			if (sim_t > ev_end + 1.0) { t_end = sim_t; g_exit_why = "timeout"; break; }
			sim_t += dt;
		}
		fclose(csv);
		{
			char rpath[256];
			snprintf(rpath, sizeof rpath, "%s/bar-anim-%s.raw", outdir, boot);
			FILE *rf = fopen(rpath, "wb");
			if (rf) {
				fwrite(strips, BAR_W * BAR_H * 4, (size_t)nstrips, rf);
				fclose(rf);
			}
			snprintf(rpath, sizeof rpath, "%s/bar-anim-%s.meta", outdir, boot);
			rf = fopen(rpath, "w");
			if (rf) { fprintf(rf, "w=%d h=%d frames=%d bpp=4 interval=0.1 boot=%s end_p=%.4f why=%s late1=%.3f late2=%.3f end=%.3f\n",
				BAR_W, BAR_H, nstrips, boot, p_now, g_exit_why, ev_l1, ev_l2, ev_end); fclose(rf); }
		}
		free(strips);
		printf("simulate %s: late1=%.2f late2=%.2f end=%.2f p_end=%.4f why=%s -> %s/progress-%s.csv\n",
			boot, ev_l1, ev_l2, ev_end, p_now, g_exit_why, outdir, boot);
	}
	return 0;
}

static int parse_start(int argc, char **argv, struct startopt *o)
{
	memset(o, 0, sizeof *o);
	o->wait_card = 30; o->timeout = 180; o->ready_wait = 4; o->rot = ROT_AUTO;
	set_variant(NULL);
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "--card") && i + 1 < argc) o->card = argv[++i];
		else if (!strcmp(argv[i], "--wait-card") && i + 1 < argc) o->wait_card = atof(argv[++i]);
		else if (!strcmp(argv[i], "--timeout") && i + 1 < argc) o->timeout = atof(argv[++i]);
		else if (!strcmp(argv[i], "--ready-wait") && i + 1 < argc) o->ready_wait = atof(argv[++i]);
		else if (!strcmp(argv[i], "--rotate") && i + 1 < argc) { const char *r = argv[++i]; o->rot = !strcmp(r, "cw") ? ROT_CW : !strcmp(r, "ccw") ? ROT_CCW : !strcmp(r, "0") ? ROT_0 : ROT_AUTO; }
		else if (!strcmp(argv[i], "--variant") && i + 1 < argc) set_variant(argv[++i]);
		else if (!strcmp(argv[i], "--theme") && i + 1 < argc) o->theme = argv[++i];
		else if (!strcmp(argv[i], "--pack") && i + 1 < argc) o->pack = argv[++i];
		else if (!strcmp(argv[i], "--pack-cache") && i + 1 < argc) o->pack_cache = argv[++i];
		else if (!strcmp(argv[i], "--foreground")) o->foreground = 1;
		else if (!strcmp(argv[i], "--no-pidfile")) o->nopid = 1;   /* test only: second instance */
		else if (argv[i][0] == '-') { fprintf(stderr, "unknown option %s\n", argv[i]); return -1; }
		else if (o->nframes < MAXFRAMES) o->frames[o->nframes++] = argv[i];
	}
	if (o->timeout < 1) o->timeout = 1;
	if (o->timeout > 600) o->timeout = 600;
	if (o->wait_card > 60) o->wait_card = 60;
	return o->nframes ? 0 : -1;
}

static void usage(void)
{
	fprintf(stderr, VERSION_STR "\nusage: capstan-splash probe [--card DEV] [--frame FILE] [--no-alloc]\n"
		"       capstan-splash start [--card DEV] [--wait-card S] [--timeout S] [--rotate auto|0|cw|ccw] [--variant default|midnight-gold] [--theme ID --pack FILE [--pack-cache FILE]] [--foreground] FRAME\n"
		"       capstan-splash frame N | late N FILE [start opts] | quit [--wait MS] | status\n"
		"       capstan-splash render --mode WxH [--pitch B] [--rotate R] [--progress P] [--variant V] [--pack F [--theme ID]] IN|- OUT\n"
		"       capstan-splash pack-check FILE [--theme ID] [--quick]\n"
		"       capstan-splash simulate --boot normal|early|late|verylate [--out DIR] [--hz N]\n"
		"       capstan-splash record [--wait S] [--timings PATH] [--from PATH] [--journal PATH]\n");
}

int main(int argc, char **argv)
{
	if (argc < 2) { usage(); return 2; }
	const char *c = argv[1];
	if (!strcmp(c, "probe")) {
		const char *card = NULL, *frame = NULL; int alloc = 1;
		for (int i = 2; i < argc; i++) {
			if (!strcmp(argv[i], "--card") && i + 1 < argc) card = argv[++i];
			else if (!strcmp(argv[i], "--frame") && i + 1 < argc) frame = argv[++i];
			else if (!strcmp(argv[i], "--no-alloc")) alloc = 0;
		}
		return cmd_probe(card, frame, alloc);
	}
	if (!strcmp(c, "start")) { struct startopt o; if (parse_start(argc - 2, argv + 2, &o)) { usage(); return 0; } return cmd_start(&o); }
	if (!strcmp(c, "frame") && argc >= 3) { cmd_frame(atoi(argv[2])); return 0; }
	if (!strcmp(c, "late") && argc >= 4) {
		int n = atoi(argv[2]);
		if (daemon_pid()) { cmd_frame(n); return 0; }
		struct startopt o;
		if (parse_start(argc - 3, argv + 3, &o)) return 0;
		if (o.wait_card > 5) o.wait_card = 5;
		g_rootfs = 1;   /* 2.6: no initramfs daemon, so no late 1 / late 2 will come */
		cmd_start(&o);
		return 0;
	}
	if (!strcmp(c, "quit")) { int w = 1500; if (argc >= 4 && !strcmp(argv[2], "--wait")) w = atoi(argv[3]); return cmd_quit(w); }
	if (!strcmp(c, "status")) {
		pid_t p = daemon_pid();
		if (!p) { printf("not running\n"); return 0; }
		FILE *f = fopen(STATEFILE, "re"); char l[256];
		if (f) { while (fgets(l, sizeof l, f)) fputs(l, stdout); fclose(f); } else printf("pid=%d\n", (int)p);
		return 0;
	}
	if (!strcmp(c, "render")) return cmd_render(argc - 2, argv + 2);
	if (!strcmp(c, "pack-check")) return cmd_pack_check(argc - 2, argv + 2);
	if (!strcmp(c, "simulate")) return cmd_simulate(argc - 2, argv + 2);
	if (!strcmp(c, "record")) return cmd_record(argc - 2, argv + 2);
	if (!strcmp(c, "--version")) { puts(VERSION_STR); return 0; }
	usage();
	return 2;
}
