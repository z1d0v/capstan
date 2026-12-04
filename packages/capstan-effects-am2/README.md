# capstan-effects-am2: the player's own sound effects

Four capstan-dsp plugins that reproduce the NW-WM1AM2's own effects, so Capstan sounds like the stock player when
they are on. Three use the player's coefficient tables (`dcpl_tables.h`, `sony_eq_tables.h`; see NOTICE); DSEE
Ultimate runs the player's own library, which you extract from your own firmware (it is not part of Capstan).
All of them are off by default; with all effects off, music plays on the bit-perfect output.

## DC Phase Linearizer (`dcpl-am2`, capability `phase`)

What it does: a gentle bass-phase effect meant to sound like a DC-coupled analog amplifier. It is a tiny filter
made of three first-order sections, applied to every sample:

1. a **DC cut**, a first-order high-pass with its corner at a few Hz (the Low / Normal / High setting picks how
   low). This is what turns the deep-bass phase forward, the whole point of the effect;
2. a **low shelf** of +0.4 dB, its corner set by the A / B / C type (about 80 / 100 / 120 Hz);
3. **the same shelf again**, so +0.8 dB in total;
4. a clamp to just below full scale.

So it is not phase-only: it is a high-pass in the infrasonic range plus a bass lift of a few tenths of a dB, with
up to about 38° of phase lead at 20 Hz. Above about 1 kHz the signal passes untouched.

One detail is reproduced on purpose: the player runs left and right samples alternately (L0, R0, L1, R1, …)
through **one** filter with shared state. The filter therefore acts on the mid signal (L+R) at twice the corner
frequencies and leaves the side signal (L−R) almost untouched. `phase_mode=am2` (the default) does exactly this
and matches the player sample for sample.

Presets: `a-low`, `a-normal`, `a-high`, `b-low`, `b-normal`, `b-high`, `c-low`, `c-normal`, `c-high`. Tables
exist for 32, 44.1, 48, 88.2, 96, 176.4 and 192 kHz; other rates use the equivalent analytic design.

## 10-band EQ (`eq-am2`, capability `eq.am2`)

Ten bands at 31.25, 62.5, 125, 250, 500 Hz, 1, 2, 4, 8 and 16 kHz, ±10 dB in 0.5 dB steps, applied one after the
other. Each band is a band-pass section added back onto its input (output = input + band-pass), with the player's
coefficients for each rate and gain step. The Q widens with the gain (about 1.2 at small gains, 1.7 near ±10 dB;
the 16 kHz band has half that Q). Arithmetic follows the player: double precision with fused multiply-adds inside a
band, float between bands, a hard clip at ±1 at the end.

Rates: 44.1, 48, 88.2, 96, 176.4 and 192 kHz. At other rates capstan-dsp falls back to its own `eq-rbj`.

Not reproduced: the player also limits boosted bands depending on its volume setting. Capstan's headroom pre-gain
(minus the largest boost) prevents clipping instead.

## Dynamic Normalizer (`normalizer-am2`, capabilities `normalizer`, `normalizer.gentle`)

A slow automatic level control:

- it measures the **sample peak** of both channels in short blocks (8, 16 or 32 samples depending on the rate);
- a peak envelope rises with a 10 ms time constant and falls with an 8 s one, so it follows the recent maximum;
- above an upper threshold it compresses 2.5:1, below a lower threshold it expands gently downward, and between
  the two it leaves the level alone;
- then a fixed makeup gain, and saturation at full scale.

| setting | thresholds | makeup |
|---|---|---|
| `on` (mode 0) | −22 / −23 dBFS | +12 dB |
| `gentle` (mode 1) | −25 / −26 dBFS | +10 dB |

The gain changes once per block, without look-ahead, and continuously across tracks. `normalizer_soft=1` swaps the
hard saturation for a soft knee above −3 dBFS (Capstan's option, off by default); the chain's limiter catches
peaks either way. Rates: 44.1 to 192 kHz.

## Vinyl (`vinyl-am2`, slot `color`, capability `vinyl`)

What it does: the player's Vinyl Processor idea, a turntable colour: a 12 ms delayed, low-mid shaped copy of the
music mixed about 30 dB down (turntable vibration), resonances of the tone arm, a periodic stylus tick and surface
noise. The plugin does not contain Sony's code or data. It reads the player's own settings file,
`/var/lib/capstan/vendor/vinyl/vinylcoeff.csv` (copied from the user's vendor partition by
`capstan-firmware-extract`, sha256-checked; without it the plugin declines and `capstan-sys dsp vinyl` is refused), and
builds every filter from the file's named parameters with the RBJ cookbook formulas, using the player's
filter-type codes. The file has 20 types; capstan-sys offers 1-4, 6, 7, 9-12 and 14-19 (0 turns every block off,
5, 8 and 13 mute the music) and uses type 1 by default.

The mix is Capstan's own reading of the parameters: dry × original-input gain, plus the vibration bank on the
delayed signal, plus band-pass resonators at the arm frequencies, plus a click train for each active stylus
generator (a 0.5 ms raised-cosine tick at the generator's rate, the right channel offset by its phase and inverted
when flagged) through the scratch bank, plus a 31-bit LFSR noise through the surface-noise bank, then the cartridge
bank (bypass in every type of the 1.09.00 file) and the final gain. Every level and filter comes from the file;
the generators' exact waveforms and the player's mixing order are not reproduced. Levels are all at −29 dB and
below, so it adds no measurable loudness except type 14 (+0.2 dB, arm resonance at 3 kHz). Any rate.

## DSEE Ultimate (`dsee-am2`, capability `dsee`)

What it does: the player's DSEE Ultimate, which restores detail that lossy compression removed and upscales CD
quality and lower to a higher sample rate. The plugin is a capstan-dsp **source** plugin: it runs first in the
chain and outputs 4× the stream rate (176.4 or 192 kHz), so the DAC runs at that rate while it is on. It does not
contain Sony's code; it loads the player's own library and model, unmodified, from
`/var/lib/capstan/vendor/dsee/`, and only if their sha256 matches the known files:

| file | from the firmware |
|---|---|
| `libIzmEffectProcessor.so` | system partition, `/system/lib64/` |
| `DseeAi_ICX1293.bin`, `DseeAi_ICX1293.dcfg` | vendor partition, `/vendor/etc/` |

If any file is missing or different, the plugin reports itself unavailable, the `dsee` capability is not listed and
`capstan-sys dsp dsee on` exits 4. The library is a plain arm64 shared object; the plugin maps it with a small loader
of its own (no Android runtime, nothing else from Android), and gives it bionic-compatible math functions
(`dsee/libm/`) so it computes exactly what it computes on the player.

Which tracks it processes, as on the player:

- 44.1 and 48 kHz stereo only, any bit depth. Hi-res (88.2 kHz and up), 32 kHz and below, mono and multichannel,
  and DSD are played untouched (DSD never reaches capstan-dsp: it stays on the bit-perfect output).
- Lossy files (MP3, AAC, WMA, Vorbis, ATRAC) get the restoration model for their codec and bitrate. Other or
  unknown codecs (e.g. Opus) are treated as MP3 at 192 kbps.
- Lossless files (FLAC, WAV, AIFF, ALAC, APE, WavPack, …) are only upscaled: they are processed at 2× or 4× output,
  never at 1×.

Codec and bitrate come from MPD (the file suffix and MPD's `bitrate`, averaged over the first 1.5 s for VBR
files). The plugin has the same latency for every track (about 36 ms at 4×), so moving from a lossy track to a
lossless one, or between two codecs, is seamless when the rate stays the same: the old and the new processing
overlap for 20 ms and crossfade. A track the plugin does not process makes the DAC go back to the stream's own
rate, bit-perfect. After a seek the plugin starts again from silence (about 36 ms).

Settings (`chain.conf`): `dsee=on|off` (default `off`) and `dsee_out=4|2|1` (output multiple, default `4`). A change
takes effect at the next track, or right away with a 20 ms crossfade when the output rate does not change. While
the plugin processes, capstan-dsp's -1 dBFS limiter runs on its output, also with no other effect on.

### CPU

Where the time goes (profiled 16 Nov 2026 with `tests/dsee-prof.c` and an end-to-end run of capstan-dsp with the
plugin and the limiter, on the box under qemu-aarch64; shares, not device numbers):

| 6 s of 44.1 kHz stereo | share of one emulated core |
|---|---|
| bit-perfect, no effect (the host's pipe and S32 output only) | 1.8 % |
| DSEE lossless, 4× out: the library's own processing (`EffectExecuteDPFDSX`) | 24 % |
| same, end to end (library + plugin + limiter at 176.4 kHz + S32 output) | 29–30 % |
| same, lossless 2× out: the library alone | 18 % |
| DSEE MP3 320 kbps, 4× out: library alone / end to end | 42 % / 49 % |

So about 80 % of the DSEE path is the vendor library, and the restoration models for lossy files cost about 1.8× the
lossless upscaler. The math functions the library imports from `dsee/libm/` (per second at 44.1 kHz: about 5500
`powf` and 11000 `log10f` for lossless; 10000 `powf`, 15000 `log10f` and 11000 `log10` for MP3) are about 1 % of its
time, and its `memcpy`/`memset` traffic (3–7 MB/s) is small: nothing on our side of the call can speed the library
up. Our side is the limiter (about 3 % here, after its O(1) window minimum) and the float to S32 output (inlined
since capstan-dsp 0.1.0-3; it was a libm call per sample). `dsee_out=2` cuts the library's time by about a quarter
(88.2 / 96 kHz out). The worst single 1024-frame call took 12.6 ms of its 23.2 ms real-time budget for lossless and
21 ms for MP3; one AAC 256 kbps run at 48 kHz had a 28 ms call against 21.3 ms (all emulated, so only a hint).
capstan-dsp's ALSA buffer (4 periods of 1024 stream frames, about 93 ms at 44.1 kHz) absorbs a single slow call as
long as the average stays well under one core; on the player, measure with `tests/dsee-prof.c` before relying on it.

`tests/dsee-prof.c` builds on aarch64 against the plugin's objects and prints, per run: library time as a share of
real time, mean and worst time per call against the call's real-time budget, and how often each imported function
is called; see the comment at its top.

### Getting the files

From an update image of your own player, with Capstan's extractor (it keeps only files whose sha256 it knows):

    tools/vendor/capstan-firmware-extract <firmware image or partition dump> <outdir>

then copy `<outdir>/var/lib/capstan/vendor/dsee/` to the same path on the player. Or by hand: mount the system and
vendor partitions read-only and copy the three files listed above into `/var/lib/capstan/vendor/dsee/`.
`CAPSTAN_DSEE_DIR` points the plugin at another folder (the hashes still have to match).

## Tests

`tests/test_vinyl.py` (synthetic settings files only): the file check, dry-only bit-exactness, the delayed copy at
every rate, surface-noise level and decorrelation, the stylus ticks, block-size independence and the host's color slot.

`tests/test_effects_am2.py` builds the plugins on the build host and checks:

- `dcpl-am2` against the player's own output: 189 cases (7 rates × 9 types × impulse, sweep and noise), compared
  by sha256 over 4096 frames, in two block sizes. Bit-exact.
- `normalizer-am2` against reference outputs for both modes, with and without the soft knee: 48 cases, bit-exact.
- `eq-am2`: flat settings leave the signal untouched, and every band's gain at its centre frequency matches its
  setting (±0.25 dB, ±0.8 dB for the two lowest bands at the high rates).
- with capstan-dsp: the capability strings, and `eq-am2` winning over `eq-rbj` at 48 kHz but not at 32 kHz.

`tests/test_dsee.py`:

- the track rules (`dsee/dsee_gate.c`), natively;
- the loader, the plugin and the source-stage protocol (rates, constant latency, drain, end of stream, seek,
  track and codec changes, toggles, the unavailable case) with a stand-in library (`tests/fake-dsee-vendor.c`), on
  aarch64 or with `CAPSTAN_AARCH64_CC` and `CAPSTAN_AARCH64_RUN` (e.g. `qemu-aarch64 -L <aarch64 root>`);
- with the real files (`CAPSTAN_DSEE_TEST_VENDOR=<folder with the three files>`): 13 reference outputs
  (`tests/dsee-refs.sha256`, MP3/AAC/WMA/Vorbis/unknown at several bitrates, lossless, 1×/2×/4×) bit for bit, in
  two block sizes, after a seek, with two instances side by side, and through the plugin.

The input vectors are in `tests/vectors/` (raw interleaved float32).

Build with `-ffp-contract=off` and never with `-ffast-math`: bit-exactness depends on it.
`capstan-dsp-plugin.h` here is a copy of capstan-dsp's; `ci/test.sh` checks they are identical.
