#!/bin/bash
# SPDX-License-Identifier: MIT
# Scripted check of capstan-mpd's ReplayGain sidecar. Needs mpd (with the Capstan patches), flac and python3 on PATH;
# no audio device: a pipe output captures the PCM. MPD refuses to start under qemu-user (it sees qemu's extra
# threads), so run it natively: on the player, or with a host build of the patched source (docs/AUDIO.md §11).
#   1. untagged sine FLAC, replaygain off          -> output bit-identical to the decoded FLAC
#   2. same file, sidecar -6.02 dB, mode track     -> output at half amplitude
#   3. tagged copy (-12.04 dB) plus a sidecar row  -> the tag wins (quarter amplitude)
#   4. sidecar with an unknown version             -> ignored (unity gain)
set -euo pipefail
T=$(mktemp -d)
trap 'kill "$mpd_pid" 2>/dev/null || true; rm -rf "$T"' EXIT
mkdir -p "$T/music/album"
port=$((20000 + RANDOM % 20000))

python3 - "$T/sine.wav" <<'PY'
import math, struct, sys, wave
w = wave.open(sys.argv[1], "wb")
w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100)
amp = 0.5 * 32767
w.writeframes(b"".join(struct.pack("<hh", int(amp * math.sin(2 * math.pi * 1000 * n / 44100)),
                                   int(amp * math.sin(2 * math.pi * 1000 * n / 44100))) for n in range(88200)))
w.close()
PY
flac -s --no-padding -o "$T/music/album/sine.flac" "$T/sine.wav"
cp "$T/music/album/sine.flac" "$T/music/album/tagged.flac"
metaflac --set-tag=REPLAYGAIN_TRACK_GAIN="-12.04 dB" --set-tag=REPLAYGAIN_TRACK_PEAK=0.500000 \
  "$T/music/album/tagged.flac"
flac -s -d --force-raw-format --endian=little --sign=signed -o "$T/ref.raw" "$T/music/album/sine.flac"
printf '#capstan-rg 1\nsine.flac\t-6.02\t0.500000\t\t\ntagged.flac\t-6.02\t0.500000\t\t\n' \
  > "$T/music/album/.capstan-replaygain.tmp"
mv "$T/music/album/.capstan-replaygain.tmp" "$T/music/album/.capstan-replaygain"

cat > "$T/mpd.conf" <<CONF
music_directory "$T/music"
db_file "$T/db"
bind_to_address "127.0.0.1"
port "$port"
log_file "$T/mpd.log"
log_level "verbose"
audio_output {
	type "pipe"
	name "capture"
	command "cat > $T/out.raw"
	format "44100:16:2"
	mixer_type "none"
}
CONF
mpd --no-daemon "$T/mpd.conf" &
mpd_pid=$!

python3 - "$T" "$port" <<'PY'
import array, math, socket, sys, time
T, port = sys.argv[1], int(sys.argv[2])

def connect():
    for _ in range(100):
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=5)
            f = s.makefile("rwb")
            assert f.readline().startswith(b"OK MPD")
            return f
        except OSError:
            time.sleep(0.2)
    raise SystemExit("MPD did not start")

f = connect()

def cmd(line):
    f.write(line.encode() + b"\n"); f.flush()
    out = {}
    while True:
        r = f.readline().decode().rstrip("\n")
        if r == "OK":
            return out
        if r.startswith("ACK"):
            raise SystemExit(f"{line}: {r}")
        k, _, v = r.partition(": ")
        out[k] = v

cmd("update")
while "updating_db" in cmd("status"):
    time.sleep(0.2)

def play(uri, mode):
    open(f"{T}/out.raw", "wb").close()
    cmd("clear"); cmd(f"replay_gain_mode {mode}"); cmd(f'add "{uri}"'); cmd("play 0")
    time.sleep(0.5)
    while cmd("status").get("state") == "play":
        time.sleep(0.2)
    time.sleep(0.5)
    a = array.array("h"); a.frombytes(open(f"{T}/out.raw", "rb").read()); return a

def rms(a):
    return math.sqrt(sum(x * x for x in a) / len(a))

ref = array.array("h"); ref.frombytes(open(f"{T}/ref.raw", "rb").read())
fails = 0
def check(name, ok, detail):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ": " + detail)
    fails += not ok

out = play("album/sine.flac", "off")
check("mode off is bit-identical", out == ref, f"{len(out)} samples, reference {len(ref)}")
out = play("album/sine.flac", "track")
r = rms(out) / rms(ref)
check("sidecar gain applied", abs(20 * math.log10(r) + 6.02) < 0.1, f"{20 * math.log10(r):.2f} dB")
out = play("album/tagged.flac", "track")
r = rms(out) / rms(ref)
check("tags win over the sidecar", abs(20 * math.log10(r) + 12.04) < 0.1, f"{20 * math.log10(r):.2f} dB")
open(f"{T}/music/album/.capstan-replaygain", "w").write("#capstan-rg 2\nsine.flac\t-6.02\t0.5\t\t\n")
out = play("album/sine.flac", "track")
check("unknown version ignored", out == ref, "unity gain" if out == ref else "gain changed")
sys.exit(1 if fails else 0)
PY
