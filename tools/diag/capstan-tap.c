/* SPDX-License-Identifier: MIT
 *
 * capstan-tap.c — read-only LD_PRELOAD diagnostic probe for ALSA playback.
 *
 * Interposes libasound playback calls (snd_pcm_open, snd_pcm_hw_params,
 * snd_pcm_writei, snd_pcm_mmap_writei, snd_pcm_mmap_begin/commit,
 * snd_pcm_close) without modifying a single sample. Periodically writes a
 * JSON report to $CAPSTAN_TAP_DIR/tap.<pid>.json (default /run/capstan) with:
 *   - ALSA device, format, sample rate, channels, frames, buffers
 *   - effective_bits (lowest non-zero bit across the stream: 16 on a 16-bit
 *     track or 24 on a 24-bit track proves zero software volume/DSP/dither)
 *   - peak amplitude, fullscale sample count, and running FNV-1a 64-bit hash
 *   - for DSD_U32_LE/BE: byte-level hash and 0x69 silence-fill count
 *
 * Build:
 *   cc -O2 -Wall -Wextra -Werror -shared -fPIC -o capstan-tap.so capstan-tap.c -ldl -lpthread
 *
 * Usage:
 *   LD_PRELOAD=/path/to/capstan-tap.so CAPSTAN_TAP_DIR=/run/capstan <player>
 */
#define _GNU_SOURCE
#include <alsa/asoundlib.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static char g_device[128] = "";
static int g_fmt = -1;
static unsigned g_rate = 0;
static unsigned g_channels = 0;
static uint64_t g_or_mask = 0;
static uint64_t g_frames = 0;
static uint64_t g_buffers = 0;
static uint64_t g_fullscale = 0;
static uint64_t g_dsd_silence_bytes = 0;
static uint32_t g_peak = 0;
static uint64_t g_hash = 1469598103934665603ULL; /* FNV-1a 64-bit offset basis */
static const snd_pcm_channel_area_t *g_mmap_areas = NULL;
static time_t g_last_flush = 0;
static int g_writer_tid = 0;

static void *resolve_alsa(const char *sym)
{
    void *fn = dlsym(RTLD_NEXT, sym);
    if (fn)
        return fn;
    static void *handle = NULL;
    if (!handle)
        handle = dlopen("libasound.so.2", RTLD_NOW | RTLD_NOLOAD);
    if (!handle)
        handle = dlopen("libasound.so.2", RTLD_NOW | RTLD_LOCAL);
    return handle ? dlsym(handle, sym) : NULL;
}

#define RESOLVE_OR_FAIL(ret, name, args)        \
    static ret (*real_##name) args = NULL;      \
    if (!real_##name)                           \
        real_##name = resolve_alsa(#name);      \
    if (!real_##name)                           \
        return -1

static void tap_reset_locked(void)
{
    g_or_mask = 0;
    g_frames = 0;
    g_buffers = 0;
    g_fullscale = 0;
    g_dsd_silence_bytes = 0;
    g_peak = 0;
    g_hash = 1469598103934665603ULL;
}

static int pcm_word_bits(int fmt)
{
    switch (fmt) {
    case SND_PCM_FORMAT_S16_LE:
        return 16;
    case SND_PCM_FORMAT_S24_LE:
    case SND_PCM_FORMAT_S24_3LE:
        return 24;
    case SND_PCM_FORMAT_S32_LE:
        return 32;
    default:
        return 0;
    }
}

static void tap_flush_locked(int force)
{
    time_t now = time(NULL);
    if (!force && now == g_last_flush)
        return;
    g_last_flush = now;

    const char *(*fmt_name_fn)(snd_pcm_format_t) = resolve_alsa("snd_pcm_format_name");
    const char *fmt_name = (g_fmt >= 0 && fmt_name_fn) ? fmt_name_fn((snd_pcm_format_t)g_fmt) : "UNKNOWN";
    int w = pcm_word_bits(g_fmt);
    int eff_bits = 0;
    if (w > 0 && g_or_mask != 0) {
        int tz = __builtin_ctzll(g_or_mask);
        eff_bits = (tz < w) ? (w - tz) : 0;
    }
    double peak = w > 0 ? (double)g_peak / (double)(1ULL << (w - 1)) : 0.0;

    const char *dir = getenv("CAPSTAN_TAP_DIR");
    if (!dir || !dir[0])
        dir = "/run/capstan";

    char path[256];
    char tmp[280];
    snprintf(path, sizeof(path), "%s/tap.%d.json", dir, (int)getpid());
    snprintf(tmp, sizeof(tmp), "%s.tmp", path);

    FILE *f = fopen(tmp, "w");
    if (!f)
        return;
    fprintf(f,
            "{\"pid\":%d,\"writer_tid\":%d,\"device\":\"%s\",\"format\":\"%s\","
            "\"rate\":%u,\"channels\":%u,\"buffers\":%llu,\"frames\":%llu,"
            "\"word_bits\":%d,\"effective_bits\":%d,\"peak\":%.6f,"
            "\"fullscale\":%llu,\"dsd_silence_bytes\":%llu,\"hash\":\"%016llx\"}\n",
            (int)getpid(), g_writer_tid, g_device, fmt_name ? fmt_name : "UNKNOWN",
            g_rate, g_channels,
            (unsigned long long)g_buffers, (unsigned long long)g_frames,
            w, eff_bits, peak,
            (unsigned long long)g_fullscale,
            (unsigned long long)g_dsd_silence_bytes,
            (unsigned long long)g_hash);
    fclose(f);
    rename(tmp, path);
}

static void tap_scan_locked(const uint8_t *buf, size_t frames)
{
    size_t n = frames * (size_t)g_channels;
    g_frames += frames;
    g_buffers++;
    g_writer_tid = (int)syscall(SYS_gettid);
    uint64_t h = g_hash;

    switch (g_fmt) {
    case SND_PCM_FORMAT_S16_LE:
        for (size_t i = 0; i < n; i++) {
            int16_t v;
            memcpy(&v, buf + 2 * i, 2);
            uint16_t u = (uint16_t)v;
            g_or_mask |= u;
            uint32_t a = v < 0 ? (uint32_t)(-(int32_t)v) : (uint32_t)v;
            if (a > g_peak)
                g_peak = a;
            if (v == INT16_MAX || v == INT16_MIN)
                g_fullscale++;
            h = (h ^ u) * 1099511628211ULL;
        }
        break;
    case SND_PCM_FORMAT_S24_LE:
        for (size_t i = 0; i < n; i++) {
            int32_t v;
            memcpy(&v, buf + 4 * i, 4);
            v = (int32_t)((uint32_t)v << 8) >> 8;
            uint32_t u = (uint32_t)v & 0xffffffU;
            g_or_mask |= u;
            uint32_t a = v < 0 ? (uint32_t)(-v) : (uint32_t)v;
            if (a > g_peak)
                g_peak = a;
            if (v == 0x7fffff || v == -0x800000)
                g_fullscale++;
            h = (h ^ u) * 1099511628211ULL;
        }
        break;
    case SND_PCM_FORMAT_S24_3LE:
        for (size_t i = 0; i < n; i++) {
            const uint8_t *s = buf + 3 * i;
            uint32_t raw = (uint32_t)s[0] | ((uint32_t)s[1] << 8) | ((uint32_t)s[2] << 16);
            int32_t v = (int32_t)(raw << 8) >> 8;
            g_or_mask |= raw;
            uint32_t a = v < 0 ? (uint32_t)(-v) : (uint32_t)v;
            if (a > g_peak)
                g_peak = a;
            if (v == 0x7fffff || v == -0x800000)
                g_fullscale++;
            h = (h ^ raw) * 1099511628211ULL;
        }
        break;
    case SND_PCM_FORMAT_S32_LE:
        for (size_t i = 0; i < n; i++) {
            int32_t v;
            memcpy(&v, buf + 4 * i, 4);
            uint32_t u = (uint32_t)v;
            g_or_mask |= u;
            uint32_t a = v < 0 ? (uint32_t)(-(int64_t)v) : (uint32_t)v;
            if (a > g_peak)
                g_peak = a;
            if (v == INT32_MAX || v == INT32_MIN)
                g_fullscale++;
            h = (h ^ u) * 1099511628211ULL;
        }
        break;
    default: {
        int (*phys_w_fn)(snd_pcm_format_t) = resolve_alsa("snd_pcm_format_physical_width");
        int pw = (g_fmt >= 0 && phys_w_fn) ? phys_w_fn((snd_pcm_format_t)g_fmt) : 32;
        size_t bytes = n * (size_t)(pw > 0 ? pw / 8 : 4);
        for (size_t i = 0; i < bytes; i++) {
            if (buf[i] == 0x69)
                g_dsd_silence_bytes++;
            h = (h ^ buf[i]) * 1099511628211ULL;
        }
        break;
    }
    }

    g_hash = h;
    tap_flush_locked(0);
}

int snd_pcm_open(snd_pcm_t **pcm, const char *name, snd_pcm_stream_t stream, int mode)
{
    RESOLVE_OR_FAIL(int, snd_pcm_open, (snd_pcm_t **, const char *, snd_pcm_stream_t, int));
    int r = real_snd_pcm_open(pcm, name, stream, mode);
    if (r == 0 && stream == SND_PCM_STREAM_PLAYBACK && name) {
        pthread_mutex_lock(&g_mu);
        snprintf(g_device, sizeof(g_device), "%s", name);
        pthread_mutex_unlock(&g_mu);
    }
    return r;
}

int snd_pcm_hw_params(snd_pcm_t *pcm, snd_pcm_hw_params_t *params)
{
    RESOLVE_OR_FAIL(int, snd_pcm_hw_params, (snd_pcm_t *, snd_pcm_hw_params_t *));
    int r = real_snd_pcm_hw_params(pcm, params);
    static snd_pcm_stream_t (*stream_fn)(snd_pcm_t *) = NULL;
    if (!stream_fn)
        stream_fn = resolve_alsa("snd_pcm_stream");
    if (r == 0 && stream_fn && stream_fn(pcm) == SND_PCM_STREAM_PLAYBACK) {
        snd_pcm_format_t fmt = SND_PCM_FORMAT_UNKNOWN;
        unsigned rate = 0, ch = 0;
        int dir = 0;
        int (*gf)(const snd_pcm_hw_params_t *, snd_pcm_format_t *) = resolve_alsa("snd_pcm_hw_params_get_format");
        int (*gr)(const snd_pcm_hw_params_t *, unsigned *, int *) = resolve_alsa("snd_pcm_hw_params_get_rate");
        int (*gc)(const snd_pcm_hw_params_t *, unsigned *) = resolve_alsa("snd_pcm_hw_params_get_channels");
        if (gf)
            gf(params, &fmt);
        if (gr)
            gr(params, &rate, &dir);
        if (gc)
            gc(params, &ch);
        pthread_mutex_lock(&g_mu);
        g_fmt = (int)fmt;
        g_rate = rate;
        g_channels = ch;
        tap_reset_locked();
        tap_flush_locked(1);
        pthread_mutex_unlock(&g_mu);
    }
    return r;
}

snd_pcm_sframes_t snd_pcm_writei(snd_pcm_t *pcm, const void *buffer, snd_pcm_uframes_t size)
{
    RESOLVE_OR_FAIL(snd_pcm_sframes_t, snd_pcm_writei, (snd_pcm_t *, const void *, snd_pcm_uframes_t));
    snd_pcm_sframes_t r = real_snd_pcm_writei(pcm, buffer, size);
    if (r > 0 && g_channels > 0) {
        pthread_mutex_lock(&g_mu);
        tap_scan_locked((const uint8_t *)buffer, (size_t)r);
        pthread_mutex_unlock(&g_mu);
    }
    return r;
}

snd_pcm_sframes_t snd_pcm_mmap_writei(snd_pcm_t *pcm, const void *buffer, snd_pcm_uframes_t size)
{
    RESOLVE_OR_FAIL(snd_pcm_sframes_t, snd_pcm_mmap_writei, (snd_pcm_t *, const void *, snd_pcm_uframes_t));
    snd_pcm_sframes_t r = real_snd_pcm_mmap_writei(pcm, buffer, size);
    if (r > 0 && g_channels > 0) {
        pthread_mutex_lock(&g_mu);
        tap_scan_locked((const uint8_t *)buffer, (size_t)r);
        pthread_mutex_unlock(&g_mu);
    }
    return r;
}

int snd_pcm_mmap_begin(snd_pcm_t *pcm, const snd_pcm_channel_area_t **areas,
                       snd_pcm_uframes_t *offset, snd_pcm_uframes_t *frames)
{
    RESOLVE_OR_FAIL(int, snd_pcm_mmap_begin,
                    (snd_pcm_t *, const snd_pcm_channel_area_t **, snd_pcm_uframes_t *, snd_pcm_uframes_t *));
    int r = real_snd_pcm_mmap_begin(pcm, areas, offset, frames);
    if (r >= 0 && areas)
        g_mmap_areas = *areas;
    return r;
}

snd_pcm_sframes_t snd_pcm_mmap_commit(snd_pcm_t *pcm, snd_pcm_uframes_t offset, snd_pcm_uframes_t frames)
{
    RESOLVE_OR_FAIL(snd_pcm_sframes_t, snd_pcm_mmap_commit,
                    (snd_pcm_t *, snd_pcm_uframes_t, snd_pcm_uframes_t));
    if (g_mmap_areas && g_channels > 0 && frames > 0) {
        static int (*pw_fn)(snd_pcm_format_t) = NULL;
        if (!pw_fn)
            pw_fn = resolve_alsa("snd_pcm_format_physical_width");
        int w = pw_fn ? pw_fn((snd_pcm_format_t)g_fmt) : 0;
        if (w > 0 && g_mmap_areas[0].first == 0 && g_mmap_areas[0].step == (unsigned)(w * g_channels)) {
            const uint8_t *ptr = (const uint8_t *)g_mmap_areas[0].addr + offset * g_mmap_areas[0].step / 8;
            pthread_mutex_lock(&g_mu);
            tap_scan_locked(ptr, (size_t)frames);
            pthread_mutex_unlock(&g_mu);
        }
    }
    return real_snd_pcm_mmap_commit(pcm, offset, frames);
}

int snd_pcm_close(snd_pcm_t *pcm)
{
    RESOLVE_OR_FAIL(int, snd_pcm_close, (snd_pcm_t *));
    pthread_mutex_lock(&g_mu);
    if (g_frames > 0) {
        tap_flush_locked(1);
        g_frames = 0;
    }
    pthread_mutex_unlock(&g_mu);
    return real_snd_pcm_close(pcm);
}
