"""Host build & functional test for tools/diag/capstan-tap.c (bit-perfect ALSA tap)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DIAG_DIR = Path(__file__).resolve().parent
TAP_SRC = DIAG_DIR / "capstan-tap.c"

_FAKE_ALSA_C = r"""
#include <alsa/asoundlib.h>
#include <stdlib.h>

struct _snd_pcm { snd_pcm_stream_t stream; };
struct _snd_pcm_hw_params { snd_pcm_format_t fmt; unsigned rate; unsigned ch; };

int snd_pcm_open(snd_pcm_t **pcm, const char *name, snd_pcm_stream_t st, int mode) {
    (void)name; (void)mode;
    *pcm = calloc(1, sizeof(**pcm));
    (*pcm)->stream = st;
    return 0;
}
snd_pcm_stream_t snd_pcm_stream(snd_pcm_t *pcm) { return pcm->stream; }
int snd_pcm_hw_params(snd_pcm_t *pcm, snd_pcm_hw_params_t *p) { (void)pcm; (void)p; return 0; }
int snd_pcm_hw_params_get_format(const snd_pcm_hw_params_t *p, snd_pcm_format_t *f) { *f = p->fmt; return 0; }
int snd_pcm_hw_params_get_rate(const snd_pcm_hw_params_t *p, unsigned *r, int *d) { *r = p->rate; *d = 0; return 0; }
int snd_pcm_hw_params_get_channels(const snd_pcm_hw_params_t *p, unsigned *c) { *c = p->ch; return 0; }
const char *snd_pcm_format_name(snd_pcm_format_t f) {
    if (f == SND_PCM_FORMAT_S32_LE) return "S32_LE";
    if (f == SND_PCM_FORMAT_DSD_U32_LE) return "DSD_U32_LE";
    return "OTHER";
}
int snd_pcm_format_physical_width(snd_pcm_format_t f) { (void)f; return 32; }
snd_pcm_sframes_t snd_pcm_writei(snd_pcm_t *pcm, const void *buf, snd_pcm_uframes_t n) {
    (void)pcm; (void)buf; return (snd_pcm_sframes_t)n;
}
int snd_pcm_close(snd_pcm_t *pcm) { free(pcm); return 0; }
"""

_HARNESS_C = r"""
#include <alsa/asoundlib.h>
#include <stdint.h>

struct _snd_pcm_hw_params { snd_pcm_format_t fmt; unsigned rate; unsigned ch; };

int main(void) {
    snd_pcm_t *pcm = NULL;
    snd_pcm_open(&pcm, "hw:imxaudiocxd3778,0", SND_PCM_STREAM_PLAYBACK, 0);

    /* 16-bit audio zero-padded into S32_LE (bits 16..31 used => effective_bits == 16) */
    struct _snd_pcm_hw_params hp = { SND_PCM_FORMAT_S32_LE, 44100, 2 };
    snd_pcm_hw_params(pcm, &hp);
    int32_t samples[8] = {
        (int32_t)(0x1234 << 16), (int32_t)(-0x2000 << 16),
        (int32_t)(0x7fff << 16), (int32_t)(0x0001 << 16),
        0, 0, 0, 0
    };
    snd_pcm_writei(pcm, samples, 4);
    snd_pcm_close(pcm);
    return 0;
}
"""


class CapstanTapTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler not available")
    def test_tap_measures_effective_bits_and_hash(self):
        with tempfile.TemporaryDirectory(prefix="capstan-tap-") as td:
            d = Path(td)
            tap_so = d / "capstan-tap.so"
            fake_c = d / "fake_alsa.c"
            fake_so = d / "libfakealsa.so"
            harness_c = d / "harness.c"
            harness = d / "harness"
            fake_c.write_text(_FAKE_ALSA_C, encoding="utf-8")
            harness_c.write_text(_HARNESS_C, encoding="utf-8")

            r_so = subprocess.run(
                ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                 "-o", str(tap_so), str(TAP_SRC), "-ldl", "-lpthread"],
                capture_output=True, text=True,
            )
            if r_so.returncode != 0 and "alsa/asoundlib.h" in r_so.stderr:
                self.skipTest("alsa-lib headers not installed on host")
            self.assertEqual(r_so.returncode, 0, r_so.stderr)

            r_fake = subprocess.run(
                ["cc", "-O2", "-Wall", "-Wextra", "-shared", "-fPIC",
                 "-o", str(fake_so), str(fake_c)],
                capture_output=True, text=True,
            )
            self.assertEqual(r_fake.returncode, 0, r_fake.stderr)

            r_h = subprocess.run(
                ["cc", "-O2", "-Wall", "-Wextra", "-o", str(harness), str(harness_c),
                 "-L", str(d), "-lfakealsa", f"-Wl,-rpath,{d}"],
                capture_output=True, text=True,
            )
            self.assertEqual(r_h.returncode, 0, r_h.stderr)

            env = dict(os.environ, LD_PRELOAD=str(tap_so), CAPSTAN_TAP_DIR=str(d))
            r_run = subprocess.run([str(harness)], env=env, capture_output=True, text=True)
            self.assertEqual(r_run.returncode, 0, r_run.stderr)

            reports = list(d.glob("tap.*.json"))
            self.assertEqual(len(reports), 1)
            data = json.loads(reports[0].read_text(encoding="utf-8"))
            self.assertEqual(data["device"], "hw:imxaudiocxd3778,0")
            self.assertEqual(data["format"], "S32_LE")
            self.assertEqual(data["rate"], 44100)
            self.assertEqual(data["channels"], 2)
            self.assertEqual(data["frames"], 4)
            self.assertEqual(data["word_bits"], 32)
            self.assertEqual(data["effective_bits"], 16)
            self.assertEqual(data["fullscale"], 0)
            self.assertEqual(len(data["hash"]), 16)


if __name__ == "__main__":
    unittest.main()
