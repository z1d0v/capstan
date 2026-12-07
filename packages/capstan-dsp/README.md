# capstan-dsp: the DSP host

`capstan-dsp` sits behind MPD's second output, `dsp`. MPD pipes it interleaved stereo S32 (or float) and tells it
the stream's rate and format through `CAPSTAN_PIPE_RATE` / `CAPSTAN_PIPE_FORMAT` (capstan-mpd's 0003 patch). It runs
the enabled effects and writes S32_LE to the same ALSA device the bit-perfect output uses
(`hw:imxaudiocxd3778,0`), at the stream's own rate with no resampling. MPD restarts the command whenever the
format changes, so a rate change reopens the device at the new rate.

One exception: a pipe rate above the DAC's maximum (the CXD3778GF stops at 384 kHz). MPD's pipe output has no
`allowed_formats`, so DSD converted by MPD's dsd2pcm arrives at DSD rate / 8: 705.6 kHz for DSD128, 1411.2 kHz
for DSD256. The host halves it with halfband FIR stages (linear phase, Kaiser window, −120 dB stop band,
double precision, flat to 155 kHz within 0.01 dB) until it fits. That happens before anything else, so the source
stage, the EQ coefficients, the DSD gain and the limiter all run at 352.8 kHz and the device opens at 352.8 kHz.
The filter delay is removed (output aligned with the input, length / 2 or / 4). Only when the pipe rate is above
384 kHz, the host probes the device (non-blocking open) and takes the fewest halvings that land at or below
min(`rate_max`, 384 kHz) on a rate `snd_pcm_hw_params_test_rate` accepts. `rate_max` alone is not enough: the
machine driver's rate list also holds 2822400 (for DSD formats), so for S32_LE it reports 2822400 while 705600 is
refused. The device is then opened at once; if `hw_params` still says EINVAL, the host halves again and retries. A
busy or missing device leaves the 384 kHz cap. `CAPSTAN_DSP_MAX_RATE` sets the cap; with `--stdout` (tests)
`CAPSTAN_DSP_STDOUT_RATES` stands in for the device's rate list and `CAPSTAN_DSP_STDOUT_REFUSE` for rates whose
`hw_params` fail. Rates the DAC takes (DSD64 at 352.8 kHz, all PCM) are never
decimated, so PCM stays bit-perfect. `status.json` adds `pipe_rate` (what MPD sends; `rate` is after decimation).

The default output is still `bitperfect`; `capstan-sys dsp ...` switches to `dsp` while an effect is on, and
also for a DSD track in PCM-conversion mode when `[dsd] pcm_gain_db` is on (see docs/AUDIO.md). Native DSD
stays on `bitperfect`. PCM with no effect on stays bit-perfect.

## Chain

Always in this order:

0. **Source stage** (optional): a plugin that sees the decoded stream first, knows which track is playing and
   may change the rate (DSEE Ultimate in capstan-effects-am2 outputs 4x the stream rate). The slots below
   then run at its output rate and the device is opened at that rate.
1. **Headroom pre-gain**: minus the largest EQ boost, so a boosted band can't clip.
   It also carries the fixed `trim_db` level trim set by capstan-sys (e.g. −0.2 dB for Vinyl type 14; 0 = none;
   a non-zero trim runs the chain on its own).
2. **EQ**: 10 bands.
3. **PEQ**: up to 16 arbitrary parametric biquads (`peq-rbj`, AutoEQ/EqualizerAPO compatible, with negative `peq_preamp_db` headroom).
4. **Phase**: the DC Phase Linearizer (capstan-effects-am2).
5. **Color**: the Vinyl stage (capstan-effects-am2, `vinyl-am2`).
6. **Normalizer**: the Dynamic Normalizer (capstan-effects-am2).
7. **Crossfeed**: Bauer/BS2B headphone crossfeed (`crossfeed-bs2b`, mono-invariant).
8. **Limiter**: -1 dBFS ceiling, no soft clip. Present whenever any effect is on. The source stage counts: while it is
   working on a track (DSEE alone, no slot on) its output still goes through the limiter, and the limiter's
   1 ms look-ahead is handed out when it stops. A track the source stage leaves alone stays bit-perfect.
   The same limiter runs after `dsd_gain_db` (0–6 dB, 0 = off), a linear gain applied only while the current
   track is DSD (MPD `Format` or a `.dsf`/`.dff`/`.dsdiff` path). PCM is not boosted.

With no effect on and no DSD gain, nothing is touched: S32 input leaves bit for bit. Float input is converted to S32.

## Plugins

Effects are shared objects in `/usr/lib/capstan-dsp/`, loaded with `dlopen` through the small versioned C ABI in
`capstan-dsp-plugin.h` (ABI 1, entry symbol `capstan_dsp_plugin_v1`). Each plugin names its slot (`eq`, `phase`,
`color`, `normalizer`, `limiter`; `color` needs this host 0.1.0-7 or later), a priority and capability strings. For each slot the host takes the highest-priority
plugin that accepts the rate and settings; if none does, the slot stays empty and the rest of the chain runs.

This package ships two public plugins:

- **eq-rbj** (`eq`, priority 10): Capstan's own EQ. RBJ-cookbook peaking biquads at the octave centres
  31.25 Hz .. 16 kHz, one octave wide (Q = 1.414), ±10 dB in 0.5 dB steps, in series, double precision.
- **limiter** (`limiter`): a look-ahead peak limiter. 1 ms look-ahead so the gain is already down when a peak
  arrives, 100 ms release, then a hard clamp at the ceiling so nothing above -1 dBFS leaves the chain.
  It delays the signal by 1 ms.

`capstan-effects-am2` adds `dcpl-am2` (phase), `eq-am2` (EQ, priority 20, so it wins where it supports the rate)
and `normalizer-am2`.

A **source plugin** exports `capstan_dsp_source_v1` instead (same header, "Source stage" section). The host
uses the highest-priority one that is available and accepts the stream. It tells it where each track starts and
what it is (MPD's `audio`, `bitrate` and file suffix), where a seek happened, and when the chain config changed.
Track and seek positions come from capstan-mpd's 0004 patch: a control pipe (`CAPSTAN_PIPE_CTL_FD`) with byte
offsets, so a change lands on the exact frame; at each track the host asks MPD (status + currentsong) on its
socket (`CAPSTAN_MPD_SOCKET`, `MPD_HOST` if a path, the capstan-player socket, `~/.config/mpd/socket`, then
`127.0.0.1:6600`). MPD's bitrate for VBR files is asked again 0.5 s and 1.5 s into a track and averaged. Without
the control pipe the host polls MPD about once a second. When the source stage's output rate changes, the host
drains it, then reopens the device at the new rate; the ALSA period keeps the same length in time.

While running, the host writes `$XDG_RUNTIME_DIR/capstan-dsp/status.json` (or `CAPSTAN_DSP_STATUS`):
`{"pid", "rate", "out_rate", "chain", "track_events", "source": {"name", "state": {...}} or null}`, and
removes it at exit. `capstan-sys dsp status` reads it.

### Callers other than MPD

External callers (other than MPD) can start the host themselves for a track, one process per track.
MPD's current song is then not what is playing (it is paused, or another file), so the caller describes its track:

| variable | meaning |
|---|---|
| `CAPSTAN_DSP_TRACK` | the track's format in MPD's `audio` form: `44100:16:2`, `48000:f:2` (float, i.e. lossy) |
| `CAPSTAN_DSP_TRACK_SUFFIX` | the codec as a file extension: `flac`, `alac`, `m4a` (AAC), `mp3`, `ogg`, `opus`, `wav` |
| `CAPSTAN_DSP_TRACK_KBPS` | the bitrate in kbps for lossy tracks, empty or `0` if unknown |
| `CAPSTAN_DSP_SET` | `key=value` pairs split by `;`, set over the chain config (their keys win), e.g. `dsee=on` |

With `CAPSTAN_DSP_TRACK` set the host never asks MPD: the source stage gets this one description (no polling, no
bitrate refresh) and the DSD gain follows it too, so a local DSD song can't boost a stream. `CAPSTAN_DSP_SET` is
read again with the chain config on `SIGHUP`. External callers can use it to override individual settings without touching the local
playback's DSEE switch doesn't decide for streams.

`capstan-dsp --list-plugins` prints the installed plugins and the capability strings as JSON;
`capstan-sys dsp status` passes the capabilities on so the UI only shows rows that can work.

## Settings

`/var/lib/capstan/dsp/chain.conf`, `key=value` lines written by `capstan-sys` (never edit it by hand while the
daemon runs). `SIGHUP` makes the host re-read it between blocks.

| key | values |
|---|---|
| `eq` | `on` / `off` |
| `eq_bands` | ten gains in dB, comma-separated, ±10 in 0.5 dB steps |
| `phase` | `off`, `a-low` … `c-high` |
| `phase_mode` | `am2` (default) |
| `vinyl` | `off` or a Vinyl type number (the `color` slot) |
| `trim_db` | a fixed level trim (set by capstan-sys from the effects that are on), −12..+6 dB, default `0` (untouched) |
| `normalizer` | `off`, `on`, `gentle` |
| `normalizer_soft` | `0` (default) / `1` |
| `limiter_ceiling_db` | default `-1` |
| `dsd_gain_db` | `0` (off) to `6`; written by `capstan-sys dsp dsd-gain`. Applied only to DSD tracks |

## Tests

`tests/test_capstan_dsp.py` builds the host and plugins on the build host and runs them with `--stdout`:
bit-exact passthrough (with and without plugins), odd-length input, EQ gain plus headroom, the limiter ceiling,
DSD-only gain (+3 dB under the ceiling, full-scale held at -1 dBFS, off and PCM-without-flag bit-perfect),
the missing-limiter fallback, float input, plugin listing, and the decimator (DSD128 and DSD256 rates to 352.8 kHz:
flat passband, time-aligned, images under −100 dB, float and odd lengths, DSD gain and limiter after it,
352.8/384 kHz input untouched, the AM2's rate list with its misleading 2822400 rate_max, candidates outside the
list, and the EINVAL halve-and-retry). `tests/test_source_stage.py` runs the source stage
with a stand-in plugin (`tests/fake-source.c`) and a fake MPD: a track change on the exact frame with the rate
change and bit-perfect return, seeks, DSD/float format parsing, the bitrate refresh, polling without the control
pipe, the status file and listing, a caller's own track (`CAPSTAN_DSP_TRACK*`: MPD never asked, no DSD gain from MPD's
song) and `CAPSTAN_DSP_SET` over the chain config, and the limiter behind the source stage alone (loud source capped at
-1 dBFS, below the ceiling only delayed, the tail before an untouched track, untouched tracks bit-perfect). `tests/source-run.c` runs a single source plugin over raw float32 with a
script of track/seek/settings events and is used by capstan-effects-am2's tests. `tests/plugin-run.c` runs a single plugin over raw
float32 and is used by capstan-effects-am2's tests.
