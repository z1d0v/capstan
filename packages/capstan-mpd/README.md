# capstan-mpd: slim MPD for Capstan

MPD 0.24.19 built from the Arch Linux PKGBUILD (tag 0.24.19-1) for local playback only:
ALSA output (plus a pipe output for the DSP path), bit-perfect PCM and native DSD, no ffmpeg, no network or
streaming inputs.
`provides=mpd`, `conflicts=mpd`.

- Source: musicpd.org `mpd-0.24.19.tar.xz`, GPG-verified (Max Kellermann, 0392335A78083894A4301C43236E8A58C6DB4512).
- fmt 12.0.0 is linked statically through the meson wrap, so there is no runtime dependency on fmt.
- Built features: systemd, syslog, inotify, ipv6, tcp, local socket, dsd, database (simple), cue,
  flac, sndfile, mpg123, faad, vorbis, opus (dsdiff/dsf/pcm built in), id3tag, alsa (+null),
  libsamplerate, icu, iconv, pcre, sqlite (stickers), zlib, expat (xspf/asx/rss playlists), pipe output.
- Off: ffmpeg, mad, wavpack, tracker/MIDI/game formats, curl/nfs/smb/mms/cdio/upnp/qobuz/webdav,
  zeroconf, dbus/udisks, neighbor, pipewire/pulse/jack/openal/ao/oss/sndio/shout/httpd/snapcast/recorder/fifo,
  all encoders, soxr, docs.
- Formats: FLAC, DSF, DFF (DSD, native or DoP via ALSA), WAV/AIFF/W64/CAF (sndfile), MP3 (mpg123), Ogg Vorbis, Opus,
  raw ADTS .aac (faad). **Not supported:** ALAC and AAC in .m4a/.mp4 (MPD only demuxes MP4 through ffmpeg),
  WavPack, APE, WMA.

## The DSD patch (pkgrel 2)

`0001-alsa-prefer-DSD_U32-over-DSD_U8.patch` makes the ALSA output try `DSD_U32_LE` first for native DSD
(DSD64 → 88200 Hz frames, DSD128 → 176400 Hz). Stock MPD tries `DSD_U8` first. The Walkman's bit-perfect PCM
(`hw:imxaudiocxd3778,0`) accepts DSD_U8 at 352800 Hz, but the CXD3778GF derives the DSD rate from the ALSA
frame rate (88200 = DSD64, 176400 = DSD128, 352800 = DSD256). So stock MPD would clock DSD64 as DSD256 and push
DSD128 to 384000 Hz. PCM playback is unaffected. The patch is a candidate for upstream.

## ReplayGain sidecar (pkgrel 3)

`0002-decoder-capstan-replaygain-sidecar.patch` plus `capstan-replaygain.hxx` (copied to
`src/decoder/CapstanReplayGain.hxx`): when ReplayGain is enabled and a local file has no APE ReplayGain, the
decoder thread reads the file's row from `.capstan-replaygain` in the same directory and submits it. Decoder
plugins submit tag ReplayGain later, so tags still win. Nothing happens with ReplayGain off, for streams, or if
the file is missing or invalid (one debug-level log line for a bad header). Format: docs/AUDIO.md §11.
The parser has a host test: `tests/test_capstan_replaygain.cxx` (run by `ci/test.sh`).

## Pipe output format (pkgrel 3)

`0003-output-pipe-pass-audio-format.patch`: the pipe output (now built, for the DSP path) runs its command with
`CAPSTAN_PIPE_RATE`, `CAPSTAN_PIPE_FORMAT` and `CAPSTAN_PIPE_CHANNELS` set, so `capstan-dsp` opens the DAC at
the stream's rate. MPD restarts the command whenever the format changes.

## Pipe output track events (pkgrel 4)

`0004-output-pipe-track-events.patch`: the pipe output also hands its command the read end of a control pipe
(`CAPSTAN_PIPE_CTL_FD`). MPD writes `tag <bytes>` where a song's first chunk starts and `cancel <bytes>` on a
seek, `<bytes>` being the audio bytes written before the event, so `capstan-dsp` knows at which frame a track
starts. Without it `capstan-dsp` asks MPD about once a second instead.

## Build

In an aarch64 Arch Linux ARM chroot (see `ci/build-packages.sh`): `makepkg`.
The service runs as the user's MPD (`systemctl --user`), configured by the UI; `mpd.conf` here is the system default.
