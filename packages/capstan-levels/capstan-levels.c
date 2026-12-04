// SPDX-License-Identifier: MIT
/* capstan-levels: live 12-band spectrum feed for the Capstan player.
 *
 * Contract (capstan_ui/spectrum.py): unix stream socket $XDG_RUNTIME_DIR/capstan-levels.sock.
 * Connecting subscribes; one JSON line per frame
 *   {"t": float, "bands": [12 floats 0..1], "peak": [L, R]}
 * Client may send "hz N\n" (10..30; default 25). Paused/stopped: one all-zero frame, then silence.
 *
 * Waveform (0.8.0-2, SH-58; the Scope style): a client that sends "wave N\n" (N = 64..1024; bare "wave" = 512;
 * "wave 0" / "wave off" turns it off) gets one more key in its own frames, just before the closing brace:
 *   {"t": ..., "bands": [...], "peak": [L, R], "wave": [N values -1..1, 3 decimals, comma-separated]}
 * The wave is the same mono (L+R)/2 history the bands use (the MPD tap has mixer_type "none": pre-volume), its
 * most recent WAVE_SPAN samples (21 ms) reduced to N points by averaging each bucket (no plain skipping, so treble
 * does not alias). No trigger: the window always ends at the newest sample. The all-zero frame carries N zeros.
 * A bad size gets one line {"error": "wave: size must be 64..1024 (or 0 / off)"} and changes nothing. Opt-in is
 * per client and ends with the connection. Nothing is computed or formatted while no client has opted in, and
 * frames to clients that did not opt in are byte-for-byte what 0.8.0-1 sent.
 *
 * Source: an MPD "pipe" output named "levels" (44.1 kHz s16 stereo) whose command is `capstan-levels --tap`.
 * The tap drains MPD's pipe unconditionally and forwards each chunk as a datagram to
 * $XDG_RUNTIME_DIR/capstan-levels.tap, dropping it if the daemon is absent or slow, so the output can never
 * block MPD. It is a second, parallel MPD output; the real output (ALSA bitperfect / dsp / BlueALSA) is untouched. The daemon enables that output only
 * while a client is connected and disables it when the last one leaves, so there is no cost otherwise.
 * Socket-activated by systemd; exits after IDLE_EXIT_S with no clients.
 *
 * Panel off: the tap is held off. While /run/capstan/levels.hold exists (written by capstan-sys 0.6.0-6+ when the
 * panel goes off, removed when it comes back) or /run/capstan/screen (capstan-input) says "off", the daemon
 * disables the output, never enables or re-asserts it, and sends one all-zero frame; clients stay connected.
 * The hold is checked before every enable and again right after it, so a hold that appears in between is
 * honoured at once. When the panel is back on, the tap is enabled again for the connected clients.
 * An enabled tap counts as a second output, which kept capstan-sys off the low-power (M7) output.
 *
 * Wakeups (0.8.0-1): playing, the daemon wakes once per frame (the frame timer) and drains the tap socket then,
 * instead of once per tap datagram; silent (paused, held, between tracks) it sleeps in poll() until tap data, a
 * client, or a change in the hold / screen directory (inotify) wakes it, with no 1 s timer. The "is the tap still
 * enabled" re-assert (MPD may have restarted) backs off from 10 s to REASSERT_MAX_S while silent and is done at
 * once for a new client. The tap reads one pipe page (4 KiB, ~23 ms of audio) per wakeup. The 4096-point
 * spectrum uses a 2048-point complex FFT of the real signal (same bins).
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/inotify.h>
#include <sys/time.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define RATE 44100
#define N 4096
#define NB 12
#define MAXC 8
#define IDLE_EXIT_S 15
#define REASSERT_MIN_S 10.0
#define REASSERT_MAX_S 60.0
#define TAP_CHUNK 4096        /* one pipe page: the tap's read size and datagram size */
#define OUT_NAME "levels"
#define DB_FLOOR -66.0f
#define DB_TOP -12.0f
#define HOLD_PATH "/run/capstan/levels.hold"
#define SCREEN_PATH "/run/capstan/screen"
#define WAVE_SPAN (RATE * 21 / 1000)  /* 926 samples: the most recent 21 ms */
#define WAVE_MIN 64
#define WAVE_MAX 1024
#define WAVE_DEFAULT 512
#define CMD_MAX 64                    /* longest client command line kept */

static const float edges_hz[NB + 1] = {35, 71, 126, 200, 354, 612, 866, 1414, 2828, 5657, 11314, 17900, 22050};

static float ring[N];          /* mono history */
static unsigned rpos;
static float win[N], tw_c[N / 2], tw_s[N / 2];
static int bin_lo[NB], bin_hi[NB];
static float lvl[NB];

static int clients[MAXC], nclients, chz[MAXC];
static int cwave[MAXC];                /* wave points the client asked for, 0 = none */
static char cline[MAXC][CMD_MAX];      /* partial command line per client */
static unsigned clen[MAXC];
static volatile sig_atomic_t quit;

static double now_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }

/* in-place radix-2 FFT of n points (n a power of two <= N); the twiddle tables are for N */
static void fft(float *re, float *im, unsigned n) {
    unsigned j = 0;
    for (unsigned i = 1; i < n; i++) {
        unsigned bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
    }
    for (unsigned len = 2; len <= n; len <<= 1) {
        unsigned half = len >> 1, step = N / len;
        for (unsigned i = 0; i < n; i += len)
            for (unsigned k = 0; k < half; k++) {
                float wr = tw_c[k * step], wi = -tw_s[k * step];
                float xr = re[i + k + half] * wr - im[i + k + half] * wi;
                float xi = re[i + k + half] * wi + im[i + k + half] * wr;
                re[i + k + half] = re[i + k] - xr; im[i + k + half] = im[i + k] - xi;
                re[i + k] += xr; im[i + k] += xi;
            }
    }
}

static void init_tables(void) {
    for (int i = 0; i < N; i++) win[i] = 0.5f - 0.5f * cosf(2.0f * (float)M_PI * i / N);
    for (int i = 0; i < N / 2; i++) { tw_c[i] = cosf(2.0f * (float)M_PI * i / N); tw_s[i] = sinf(2.0f * (float)M_PI * i / N); }
    for (int b = 0; b < NB; b++) {
        int lo = (int)ceilf(edges_hz[b] * N / RATE), hi = (int)floorf(edges_hz[b + 1] * N / RATE) - 1;
        if (b == NB - 1) hi = N / 2 - 1;
        if (hi < lo) hi = lo;
        bin_lo[b] = lo; bin_hi[b] = hi;
    }
}

/* |X[k]|^2 for k < N/2 of the windowed real ring: one N/2-point complex FFT of z[m] = x[2m] + i x[2m+1], then
 * X[k] = E[k] + W^k O[k] with E = (Z[k] + conj Z[N/2-k]) / 2, O = (Z[k] - conj Z[N/2-k]) / 2i, W = e^(-2 pi i / N). */
static void power_spectrum(float *pw) {
    static float zr[N / 2], zi[N / 2];
    for (int m = 0; m < N / 2; m++) {
        unsigned a = (rpos + 2 * m) % N, b = (rpos + 2 * m + 1) % N;
        zr[m] = ring[a] * win[2 * m]; zi[m] = ring[b] * win[2 * m + 1];
    }
    fft(zr, zi, N / 2);
    for (int k = 0; k < N / 2; k++) {
        int c = k ? N / 2 - k : 0;
        float ar = zr[k], ai = zi[k], br = zr[c], bi = -zi[c];          /* a = Z[k], b = conj Z[N/2-k] */
        float er = 0.5f * (ar + br), ei = 0.5f * (ai + bi);
        float or_ = 0.5f * (ai - bi), oi = -0.5f * (ar - br);           /* (a - b) / 2i */
        float wr = tw_c[k], wi = -tw_s[k];
        float xr = er + wr * or_ - wi * oi, xi = ei + wr * oi + wi * or_;
        pw[k] = xr * xr + xi * xi;
    }
}

static void analyze(float dt) {
    static float pw[N / 2];
    power_spectrum(pw);
    for (int b = 0; b < NB; b++) {
        float m = 0;
        for (int k = bin_lo[b]; k <= bin_hi[b]; k++) if (pw[k] > m) m = pw[k];
        /* full-scale sine: |X| = N/4 with a Hann window */
        float db = 10.0f * log10f(m / ((N / 4.0f) * (N / 4.0f)) + 1e-12f);
        float v = (db - DB_FLOOR) / (DB_TOP - DB_FLOOR);
        v = v < 0 ? 0 : v > 1 ? 1 : v;
        float fall = lvl[b] - dt * 3.3f;   /* ~300 ms full-scale decay */
        lvl[b] = v > fall ? v : fall;
    }
}

static void drop_client(int i) {
    close(clients[i]); nclients--;
    clients[i] = clients[nclients]; chz[i] = chz[nclients]; cwave[i] = cwave[nclients];
    memcpy(cline[i], cline[nclients], CMD_MAX); clen[i] = clen[nclients];
    cwave[nclients] = 0; clen[nclients] = 0;          /* the freed slot carries nothing to the next client */
}

static void add_client(int c) { clients[nclients] = c; chz[nclients] = 25; cwave[nclients] = 0; clen[nclients] = 0; nclients++; }

/* The most recent WAVE_SPAN samples of the ring, reduced to n points: each point is the mean of its bucket
 * [floor(i*S/n), floor((i+1)*S/n)) (at least one sample when n > S). Writes n floats clamped to -1..1. */
static void wave_points(float *out, int n) {
    unsigned base = (rpos + N - WAVE_SPAN) % N;
    int lo = 0;
    for (int i = 0; i < n; i++) {
        int hi = (int)((long)(i + 1) * WAVE_SPAN / n);
        if (hi <= lo) hi = lo + 1;
        if (hi > WAVE_SPAN) hi = WAVE_SPAN;
        int a = lo < WAVE_SPAN ? lo : WAVE_SPAN - 1;
        float s = 0;
        for (int k = a; k < hi; k++) s += ring[(base + k) % N];
        float v = s / (float)(hi - a);
        out[i] = v < -1 ? -1 : v > 1 ? 1 : v;
        lo = (int)((long)(i + 1) * WAVE_SPAN / n);
    }
}

/* ", \"wave\": [v,v,...]}\n" for n points; v as %.3f would print it, except that -0.000 is written 0.000. */
static size_t wave_json(char *buf, const float *w, int n) {
    static const char head[] = ", \"wave\": [";
    char *p = buf; memcpy(p, head, sizeof head - 1); p += sizeof head - 1;
    for (int i = 0; i < n; i++) {
        if (i) *p++ = ',';
        long m = lrintf(w[i] * 1000.0f);
        if (m < 0) { *p++ = '-'; m = -m; }
        *p++ = (char)('0' + m / 1000); *p++ = '.';
        *p++ = (char)('0' + m / 100 % 10); *p++ = (char)('0' + m / 10 % 10); *p++ = (char)('0' + m % 10);
    }
    memcpy(p, "]}\n", 3); p += 3;
    return (size_t)(p - buf);
}

/* One client command line ("hz N", "wave N"); a bad wave size gets an error line and changes nothing. */
static void client_cmd(int i, const char *ln) {
    int h;
    if (!strncmp(ln, "hz ", 3)) { if ((h = atoi(ln + 3)) > 0) chz[i] = h < 10 ? 10 : h > 30 ? 30 : h; return; }
    if (strncmp(ln, "wave", 4) || (ln[4] && ln[4] != ' ' && ln[4] != '\t' && ln[4] != '\r')) return;
    const char *a = ln + 4; while (*a == ' ' || *a == '\t') a++;
    char *end; long v;
    if (!*a || *a == '\r') v = WAVE_DEFAULT;
    else if (!strncasecmp(a, "off", 3) && (!a[3] || a[3] == '\r' || a[3] == ' ')) v = 0;
    else {
        v = strtol(a, &end, 10);
        while (*end == ' ' || *end == '\t' || *end == '\r') end++;
        if (end == a || *end || (v != 0 && (v < WAVE_MIN || v > WAVE_MAX))) v = -1;
    }
    if (v < 0) {
        static const char e[] = "{\"error\": \"wave: size must be 64..1024 (or 0 / off)\"}\n";
        send(clients[i], e, sizeof e - 1, MSG_NOSIGNAL | MSG_DONTWAIT);
        return;
    }
    cwave[i] = (int)v;
}

/* Bytes received from client i: run each complete line; a partial "hz N" also counts at once (0.8.0-1 read
 * "hz " anywhere in a read, newline or not). An over-long line is dropped. */
static void client_input(int i, const char *b, size_t r) {
    for (size_t k = 0; k < r; k++) {
        if (b[k] == '\n') { cline[i][clen[i] < CMD_MAX ? clen[i] : CMD_MAX - 1] = 0; if (clen[i] < CMD_MAX) client_cmd(i, cline[i]); clen[i] = 0; }
        else if (clen[i] < CMD_MAX - 1) cline[i][clen[i]++] = b[k];
        else clen[i] = CMD_MAX;                       /* too long: drop it up to the next newline */
    }
    if (clen[i] > 3 && clen[i] < CMD_MAX && !strncmp(cline[i], "hz ", 3)) { cline[i][clen[i]] = 0; client_cmd(i, cline[i]); }
}

static void broadcast(const char *s, size_t n) {
    for (int i = 0; i < nclients; i++)
        if (send(clients[i], s, n, MSG_NOSIGNAL | MSG_DONTWAIT) < 0 && errno != EAGAIN && errno != EWOULDBLOCK) { drop_client(i--); }
}

static void send_frame(float pl, float pr) {
    char buf[512]; int n = snprintf(buf, sizeof buf, "{\"t\": %.3f, \"bands\": [", now_s());
    for (int b = 0; b < NB; b++) n += snprintf(buf + n, sizeof buf - n, "%s%.3f", b ? ", " : "", lvl[b]);
    n += snprintf(buf + n, sizeof buf - n, "], \"peak\": [%.3f, %.3f]}\n", pl, pr);
    int any = 0; for (int i = 0; i < nclients; i++) any |= cwave[i];
    if (!any) { broadcast(buf, n); return; }           /* nobody wants the wave: 0.8.0-1's path, nothing extra */
    /* the base frame without its "}\n", then the wave; one wave line per distinct size asked for */
    static char wbuf[MAXC][512 + 16 + WAVE_MAX * 7];
    static float w[WAVE_MAX];
    int wn[MAXC], nw = 0; size_t wl[MAXC];
    for (int i = 0; i < nclients; i++) {
        const char *s = buf; size_t len = n;
        if (cwave[i]) {
            int j; for (j = 0; j < nw && wn[j] != cwave[i]; j++);
            if (j == nw) {
                wave_points(w, cwave[i]);
                memcpy(wbuf[j], buf, n - 2);
                wl[j] = n - 2 + wave_json(wbuf[j] + n - 2, w, cwave[i]); wn[j] = cwave[i]; nw++;
            }
            s = wbuf[j]; len = wl[j];
        }
        if (send(clients[i], s, len, MSG_NOSIGNAL | MSG_DONTWAIT) < 0 && errno != EAGAIN && errno != EWOULDBLOCK) drop_client(i--);
    }
}

/* --- MPD control: enable/disable the "levels" fifo output over loopback TCP --- */
static int mpd_cmd_output(int enable) {
    const char *host = getenv("CAPSTAN_MPD_HOST"), *ps = getenv("CAPSTAN_MPD_PORT");
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(ps ? atoi(ps) : 6600)};
    inet_pton(AF_INET, host ? host : "127.0.0.1", &a.sin_addr);
    int s = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (s < 0) return -1;
    struct timeval tv = {1, 0};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv); setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
    if (connect(s, (void *)&a, sizeof a) < 0) { close(s); return -1; }
    char buf[4096]; ssize_t r = recv(s, buf, sizeof buf - 1, 0);
    if (r <= 0) { close(s); return -1; }
    send(s, "outputs\n", 8, 0);
    size_t len = 0;
    while (len < sizeof buf - 1 && (r = recv(s, buf + len, sizeof buf - 1 - len, 0)) > 0) {
        len += r; buf[len] = 0;
        if (strstr(buf, "\nOK\n") || !strncmp(buf, "OK\n", 3) || strstr(buf, "ACK")) break;
    }
    buf[len] = 0;
    int id = -1, cur = -1; char *save, *line = strtok_r(buf, "\n", &save);
    while (line) {
        if (!strncmp(line, "outputid: ", 10)) cur = atoi(line + 10);
        else if (!strcmp(line, "outputname: " OUT_NAME)) id = cur;
        line = strtok_r(NULL, "\n", &save);
    }
    int rc = -1;
    if (id >= 0) {
        char c[64]; int n = snprintf(c, sizeof c, "%soutput %d\n", enable ? "enable" : "disable", id);
        send(s, c, n, 0); r = recv(s, buf, sizeof buf - 1, 0); rc = (r > 0 && !strncmp(buf, "OK", 2)) ? 0 : -1;
    }
    send(s, "close\n", 6, 0); close(s);
    return rc;
}

/* --- panel-off hold (see the header): env overrides are for tests --- */
static int held(void) {
    const char *hp = getenv("CAPSTAN_LEVELS_HOLD"), *sp = getenv("CAPSTAN_SCREEN_STATE");
    if (access(hp ? hp : HOLD_PATH, F_OK) == 0) return 1;
    int fd = open(sp ? sp : SCREEN_PATH, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;                      /* no screen file: not held (the hold file still is) */
    char b[16]; ssize_t r = read(fd, b, sizeof b - 1); close(fd);
    if (r <= 0) return 0;
    b[r] = 0;
    char *w = b; while (*w == ' ' || *w == '\t' || *w == '\n' || *w == '\r') w++;
    size_t n = strcspn(w, " \t\r\n");
    return n == 3 && strncasecmp(w, "off", 3) == 0;
}

static void on_sig(int s) { (void)s; quit = 1; }

static int tap_main(const char *tappath) {
    /* stdin = MPD pipe output (raw s16le 44.1k stereo). MPD does not pace a pipe output, so it would hand us
     * seconds of audio in bursts. Pace like a real output: shrink the pipe and sleep to the audio clock, so the
     * spectrum tracks playback to within ~50 ms. Never wait on the daemon: forward with MSG_DONTWAIT, drop on error. */
    signal(SIGPIPE, SIG_IGN);
#ifdef F_SETPIPE_SZ
    fcntl(0, F_SETPIPE_SZ, TAP_CHUNK);
#endif
    struct sockaddr_un a = {.sun_family = AF_UNIX};
    snprintf(a.sun_path, sizeof a.sun_path, "%s", tappath);
    int s = -1; double last = 0, due = 0; char buf[TAP_CHUNK]; ssize_t r;
    while ((r = read(0, buf, sizeof buf)) != 0) {
        if (r < 0) { if (errno == EINTR) continue; break; }
        double now = now_s();
        if (due < now - 0.15 || due > now + 1.0) due = now;       /* (re)start: first read, after pause, or after a stall */
        if (s < 0 && now - last > 1.0) {
            last = now; s = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
            if (s >= 0 && connect(s, (void *)&a, sizeof a) < 0) { close(s); s = -1; }
        }
        if (s >= 0 && send(s, buf, r, MSG_DONTWAIT | MSG_NOSIGNAL) < 0 && errno != EAGAIN && errno != EWOULDBLOCK) { close(s); s = -1; }
        due += (double)r / (RATE * 4.0);
        double wait = due - now_s() - 0.02;                       /* stay ~20 ms ahead */
        if (wait > 0) { struct timespec ts = {(time_t)wait, (long)((wait - (time_t)wait) * 1e9)}; nanosleep(&ts, NULL); }
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "--disable-output")) return mpd_cmd_output(0) ? 1 : 0;
    const char *rt = getenv("XDG_RUNTIME_DIR");
    char sockpath[256], fifopath[256];
    if (argc > 1 && !strcmp(argv[1], "--tap")) {
        snprintf(fifopath, sizeof fifopath, "%s/capstan-levels.tap", rt ? rt : "/run/user/1000");
        return tap_main(fifopath);
    }
    snprintf(sockpath, sizeof sockpath, "%s/capstan-levels.sock", rt ? rt : "/run/user/1000");
    snprintf(fifopath, sizeof fifopath, "%s/capstan-levels.tap", rt ? rt : "/run/user/1000");
    init_tables();
    signal(SIGPIPE, SIG_IGN); signal(SIGTERM, on_sig); signal(SIGINT, on_sig);

    int ls = -1; const char *lp = getenv("LISTEN_PID"), *lf = getenv("LISTEN_FDS");
    if (lp && lf && atoi(lp) == getpid() && atoi(lf) >= 1) ls = 3;
    else {
        struct sockaddr_un a = {.sun_family = AF_UNIX}; strncpy(a.sun_path, sockpath, sizeof a.sun_path - 1);
        ls = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0); unlink(sockpath);
        if (bind(ls, (void *)&a, sizeof a) < 0 || listen(ls, 4) < 0) { perror("capstan-levels: socket"); return 1; }
        chmod(sockpath, 0600);
    }
    fcntl(ls, F_SETFL, fcntl(ls, F_GETFL) | O_NONBLOCK);

    int ff = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    {
        struct sockaddr_un a = {.sun_family = AF_UNIX}; snprintf(a.sun_path, sizeof a.sun_path, "%s", fifopath);
        unlink(fifopath);
        int rb = 1 << 18; setsockopt(ff, SOL_SOCKET, SO_RCVBUF, &rb, sizeof rb);
        if (bind(ff, (void *)&a, sizeof a) < 0) { perror("capstan-levels: tap socket"); return 1; }
        chmod(fifopath, 0600);
    }
    int ino = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);     /* hold / screen changes wake a silent daemon */
    if (ino >= 0) {
        const char *hp = getenv("CAPSTAN_LEVELS_HOLD"), *sp = getenv("CAPSTAN_SCREEN_STATE");
        const char *paths[2] = {hp ? hp : HOLD_PATH, sp ? sp : SCREEN_PATH};
        int watched = 0;
        for (int i = 0; i < 2; i++) {
            char d[256]; snprintf(d, sizeof d, "%s", paths[i]);
            char *sl = strrchr(d, '/'); if (sl) { if (sl == d) sl[1] = 0; else *sl = 0; } else snprintf(d, sizeof d, ".");
            if (inotify_add_watch(ino, d, IN_CREATE | IN_DELETE | IN_MOVED_TO | IN_MOVED_FROM | IN_CLOSE_WRITE) >= 0)
                watched++;
        }
        if (!watched) { close(ino); ino = -1; }
    }
    double reassert_min = REASSERT_MIN_S;                     /* CAPSTAN_LEVELS_REASSERT_S: tests only */
    { const char *e = getenv("CAPSTAN_LEVELS_REASSERT_S"); if (e && atof(e) > 0) reassert_min = atof(e); }
    double idle_exit = IDLE_EXIT_S;                           /* CAPSTAN_LEVELS_IDLE_EXIT_S: tests only */
    { const char *e = getenv("CAPSTAN_LEVELS_IDLE_EXIT_S"); if (e && atof(e) > 0) idle_exit = atof(e); }
    int zero_sent = 1, out_on = 0, was_held = 0, need_assert = 0, had_clients = 0;
    double last_data = 0, last_tick = 0, last_try = 0, last_assert = 0, idle_since = now_s(), reassert_s = reassert_min;
    unsigned fresh = 0; float pl = 0, pr = 0;
    while (!quit) {
        struct pollfd p[3 + MAXC]; int np = 0;
        int active = nclients && !zero_sent;                 /* frames flowing: the frame timer paces the wakeups */
        p[np++] = (struct pollfd){ls, POLLIN, 0};
        p[np++] = (struct pollfd){nclients && !active ? ff : -1, POLLIN, 0};
        p[np++] = (struct pollfd){nclients ? ino : -1, POLLIN, 0};
        for (int i = 0; i < nclients; i++) p[np++] = (struct pollfd){clients[i], POLLIN, 0};
        int hz = 10; for (int i = 0; i < nclients; i++) if (chz[i] > hz) hz = chz[i];
        double now = now_s(), to = -1;
        if (active) to = ((last_try > last_tick ? last_try : last_tick) + 1.0 / hz - now) * 1000;   /* next frame */
        else if (nclients) {
            if (ino < 0) to = 1000;                                          /* no inotify: look at the hold each second */
            if (!was_held) {                                                 /* silent: (re)assert the tap, backing off */
                double due = (last_assert + reassert_s - now) * 1000 + 5;
                if (to < 0 || due < to) to = due;
            }
        } else to = (idle_since + idle_exit - now) * 1000 + 50;
        if (to >= 0 && to < 1) to = active ? 1 : 0;
        poll(p, np, (int)to);
        now = now_s();

        if (p[0].revents & POLLIN) {
            int c = accept4(ls, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
            if (c >= 0) {
                if (nclients < MAXC) { add_client(c); need_assert = 1; } else close(c);
            }
        }
        if (ino >= 0 && (p[2].revents & POLLIN)) { char e[1024]; while (read(ino, e, sizeof e) > 0); }
        for (int k = 3; k < np; k++) {
            if (!(p[k].revents & (POLLIN | POLLHUP | POLLERR))) continue;
            int i; for (i = 0; i < nclients && clients[i] != p[k].fd; i++);
            if (i == nclients) continue;
            char b[128]; ssize_t r = recv(clients[i], b, sizeof b - 1, 0);
            if (r == 0 || (r < 0 && errno != EAGAIN)) { drop_client(i); continue; }
            if (r > 0) client_input(i, b, (size_t)r);
        }

        if (nclients == 0) {
            if (had_clients) { idle_since = now; had_clients = 0; }   /* the idle exit counts from the last client */
            if (out_on) { mpd_cmd_output(0); out_on = 0; }
            { char d[TAP_CHUNK]; while (recv(ff, d, sizeof d, MSG_DONTWAIT) > 0); }
            memset(lvl, 0, sizeof lvl); zero_sent = 1; need_assert = 0;
            if (now - idle_since >= idle_exit) break;
            continue;
        }
        idle_since = now; had_clients = 1;
        if (held()) {                                 /* panel off: tap off, no re-assert, quiet clients */
            if (out_on || !was_held) { mpd_cmd_output(0); out_on = 0; }
            was_held = 1; need_assert = 0;
            { char d[TAP_CHUNK]; while (recv(ff, d, sizeof d, MSG_DONTWAIT) > 0); }
            if (!zero_sent) { memset(lvl, 0, sizeof lvl); memset(ring, 0, sizeof ring); pl = pr = 0; fresh = 0;
                              send_frame(0, 0); zero_sent = 1; }
            continue;
        }
        was_held = 0;
        if (!out_on || need_assert || (zero_sent && now - last_assert >= reassert_s - 0.01)) {
            /* (re)assert the tap: MPD may have restarted (its outputs come back disabled) */
            if (out_on && zero_sent && !need_assert) reassert_s = reassert_s * 2 > REASSERT_MAX_S ? REASSERT_MAX_S : reassert_s * 2;
            if (mpd_cmd_output(1) == 0) out_on = 1;
            last_assert = now; need_assert = 0;
            if (out_on && held()) { mpd_cmd_output(0); out_on = 0; was_held = 1; continue; }   /* hold raced us */
        }

        {
            int16_t buf[TAP_CHUNK / 2]; ssize_t r;
            while ((r = recv(ff, buf, sizeof buf, MSG_DONTWAIT)) > 0) {
                size_t fr = r / 4;
                for (size_t i = 0; i < fr; i++) {
                    float l = buf[2 * i] / 32768.0f, rr = buf[2 * i + 1] / 32768.0f;
                    ring[rpos] = 0.5f * (l + rr); rpos = (rpos + 1) % N;
                    if (fabsf(l) > pl) pl = fabsf(l);
                    if (fabsf(rr) > pr) pr = fabsf(rr);
                }
                fresh += fr; last_data = now; reassert_s = reassert_min;
            }
        }
        if (fresh && now - last_tick >= 1.0 / hz - 0.002) {
            analyze(last_tick && now - last_tick < 0.25 ? (float)(now - last_tick) : 0.04f);
            send_frame(pl > 1 ? 1 : pl, pr > 1 ? 1 : pr);
            pl = pr = 0; fresh = 0; last_tick = now; zero_sent = 0;
        } else if (!zero_sent && now - last_data > 0.12) {
            memset(lvl, 0, sizeof lvl); memset(ring, 0, sizeof ring); pl = pr = 0; fresh = 0;
            send_frame(0, 0); zero_sent = 1;
        } else if (!fresh) last_try = now;           /* a frame was due but no audio yet: next look in 1/hz */
    }
    if (out_on) mpd_cmd_output(0);
    return 0;
}
