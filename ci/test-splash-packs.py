#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for theme splash packs: capstan-splash 2.4+ render / pack-check, capstan-splash-pack,
capstan-splash-hint, capstan-splash-late2 and capstan-splash-cache.  usage: test-splash-packs.py SPLASH_BIN"""
from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "packages" / "capstan-splash"
PACKER = PKG / "capstan-splash-pack"
BIN = os.environ.get("SPLASH_BIN") or (sys.argv[1] if len(sys.argv) > 1 else "")
W, H, IMG = 720, 1280, 720 * 1280 * 4
ART = {
    "modern": "capstan-theme-modern/theme/splash/splash-modern.png",
    "midnight-gold": "capstan-theme-midnight-gold/theme/splash/splash-midnight-gold.png",
    "tokyo-night": "capstan-theme-tokyo-night/files/splash/splash-tokyo-night.png",
    "atlas-liner": "capstan-theme-atlas-liner/theme/splash/splash-atlas-liner.png",
    "sage-bureau": "capstan-theme-sage-bureau/theme/splash/splash-sage-bureau.png",
    "washi": "capstan-theme-washi/theme/splash/splash-washi.png",
}
ACCENT = {"modern": (0xc3, 0x9f, 0x64), "midnight-gold": (0xe8, 0xb7, 0x30),
          "tokyo-night": (0x7a, 0xa2, 0xf7), "atlas-liner": (0xe0, 0x8a, 0x4f), "sage-bureau": (0x38, 0x63, 0x4f),
          "washi": (0xb3, 0x30, 0x2a)}


def run(*a, env=None, check=False):
    return subprocess.run([str(x) for x in a], capture_output=True, text=True, env=env, check=check)


def png_rgb(path: Path) -> bytes:
    """720x1280 PNG -> packed RGB bytes, via pycairo (or Pillow)."""
    try:
        import cairo
        s = cairo.ImageSurface.create_from_png(str(path))
        d = bytes(s.get_data())
        out = bytearray(W * H * 3)
        out[0::3], out[1::3], out[2::3] = d[2::4], d[1::4], d[0::4]
        return bytes(out)
    except ImportError:
        from PIL import Image
        return Image.open(path).convert("RGB").tobytes()


def raw_rgb(path: Path) -> bytes:
    d = path.read_bytes()
    out = bytearray(W * H * 3)
    out[0::3], out[1::3], out[2::3] = d[2::4], d[1::4], d[0::4]
    return bytes(out)


class Base(unittest.TestCase):
    packs: dict[str, Path] = {}

    @classmethod
    def setUpClass(cls):
        cls.tmpd = tempfile.TemporaryDirectory()
        cls.t = Path(cls.tmpd.name)
        for sid, rel in ART.items():
            out = cls.t / f"{sid}.pack"
            r = run(sys.executable, PACKER, sid, out, "--png", REPO / "packages" / rel)
            assert r.returncode == 0, r.stderr
            cls.packs[sid] = out

    @classmethod
    def tearDownClass(cls):
        cls.tmpd.cleanup()

    def render(self, *args) -> Path:
        out = self.t / "out.raw"
        r = run(BIN, "render", "--mode", "720x1280", *args, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out


class PackTests(Base):
    def test_every_shipped_splash_packs_and_checks(self):
        for sid, p in self.packs.items():
            r = run(BIN, "pack-check", p, "--theme", sid)
            self.assertEqual(r.returncode, 0, (sid, r.stdout))
            self.assertEqual(run(BIN, "pack-check", p, "--theme", sid, "--quick").returncode, 0, sid)
            self.assertIn(f"theme={sid} ", r.stdout)
            self.assertIn("fill=#{:02x}{:02x}{:02x}".format(*ACCENT[sid]), r.stdout)
            self.assertEqual(p.stat().st_size, 64 + 8 * 240 * 3 + IMG)

    def test_packer_is_reproducible(self):
        a = self.t / "again.pack"
        run(sys.executable, PACKER, "washi", a, "--png", REPO / "packages" / ART["washi"], check=True)
        self.assertEqual(a.read_bytes(), self.packs["washi"].read_bytes())

    def test_render_at_38_percent_matches_the_art(self):
        """The art has the line painted at 38 %: rendering the pack at 0.38 must give the art back, except for
        the art's rounded fill end and small track-rebuild rounding inside the line rectangle."""
        for sid, p in self.packs.items():
            y = struct.unpack_from("<H", p.read_bytes()[:64], 10)[0]
            got = raw_rgb(self.render("--progress", "0.38", "--pack", p, "-"))
            art = png_rgb(REPO / "packages" / ART[sid])
            big = 0
            for i in range(0, len(art), 3):
                d = max(abs(got[i + k] - art[i + k]) for k in range(3))
                if d:
                    px, py = (i // 3) % W, (i // 3) // W
                    self.assertTrue(240 <= px < 480 and y <= py < y + 3, (sid, px, py, d))
                    if d > 8:
                        big += 1
                        self.assertTrue(px in (240, 241) or 328 <= px <= 334, (sid, px, py, d))
            self.assertLessEqual(big, 12, sid)

    def test_full_and_empty_line(self):
        for sid, p in self.packs.items():
            y = struct.unpack_from("<H", p.read_bytes()[:64], 10)[0]
            full = raw_rgb(self.render("--progress", "1", "--pack", p, "-"))
            o = ((y + 1) * W) * 3
            for x in range(242, 478, 7):
                self.assertEqual(tuple(full[o + 3 * x:o + 3 * x + 3]), ACCENT[sid], (sid, x))
            empty = self.render("--progress", "0", "--pack", p, "-").read_bytes()
            self.assertEqual(empty, p.read_bytes()[64 + 8 * 720:], sid)   # frame already carries the empty track
            for x in range(242, 478, 7):
                self.assertNotEqual(tuple(raw_rgb(self.t / "out.raw")[o + 3 * x:o + 3 * x + 3]), ACCENT[sid])

    def test_bad_packs_are_refused_and_the_built_in_frame_is_used(self):
        good = self.packs["washi"].read_bytes()
        bad = {
            "short": good[:-1], "long": good + b"\0", "magic": b"X" + good[1:],
            "tall": good[:14] + struct.pack("<H", 17) + good[16:],
            "wide": good[:8] + struct.pack("<H", 481) + good[10:],
            "upper-id": good[:32] + b"Washi".ljust(32, b"\0") + good[64:],
            "id-garbage": good[:32] + b"washi\0x".ljust(32, b"\0") + good[64:],
            "empty": b"",
        }
        fb = self.packs["modern"]
        fb_raw = fb.read_bytes()[64 + 8 * 720:]
        for name, data in bad.items():
            f = self.t / f"bad-{name}.pack"
            f.write_bytes(data)
            self.assertNotEqual(run(BIN, "pack-check", f, "--theme", "washi").returncode, 0, name)
            # --quick checks the header, the id and the exact size (no pixel read)
            self.assertNotEqual(run(BIN, "pack-check", f, "--theme", "washi", "--quick").returncode, 0, name)
            out = self.render("--progress", "0", "--pack", f, "--theme", "washi", fb)
            self.assertEqual(out.read_bytes(), fb_raw, name)
        self.assertNotEqual(run(BIN, "pack-check", self.packs["washi"], "--theme", "modern").returncode, 0)
        out = self.render("--progress", "0", "--pack", self.packs["washi"], "--theme", "modern", fb)
        self.assertEqual(out.read_bytes(), fb_raw)
        link = self.t / "link.pack"
        link.symlink_to(self.packs["washi"])
        self.assertNotEqual(run(BIN, "pack-check", link, "--theme", "washi").returncode, 0)
        self.assertNotEqual(run(BIN, "pack-check", self.t / "missing.pack").returncode, 0)

    def test_root_fs_copy_is_used_only_when_its_header_matches(self):
        good = self.packs["sage-bureau"].read_bytes()
        cache = self.t / "cache.pack"
        marked = bytearray(good)
        marked[-4:] = b"\x11\x22\x33\xff"            # same header, recognisable last pixel
        cache.write_bytes(bytes(marked))
        out = self.render("--pack", self.packs["sage-bureau"], "--pack-cache", cache, "--theme", "sage-bureau", "-")
        self.assertEqual(out.read_bytes()[-4:], b"\x11\x22\x33\xff")
        other = bytearray(marked)
        other[24] ^= 1                               # different content tag
        cache.write_bytes(bytes(other))
        out = self.render("--pack", self.packs["sage-bureau"], "--pack-cache", cache, "--theme", "sage-bureau", "-")
        self.assertEqual(out.read_bytes()[-4:], good[-4:])
        cache.unlink()
        out = self.render("--pack", self.packs["sage-bureau"], "--pack-cache", cache, "--theme", "sage-bureau", "-")
        self.assertEqual(out.read_bytes()[-4:], good[-4:])

    def test_built_in_fallback_is_modern_dark(self):
        """0.7.0-3: the root fs falls back to Modern's dark splash (a pack passed as FRAME), not the logo."""
        own = PKG / "splash-modern.png"
        self.assertEqual(own.read_bytes(), (REPO / "packages" / ART["modern"]).read_bytes())
        self.assertEqual(hashlib.sha256(own.read_bytes()).hexdigest(),
                         "6df15fe1646008cfde9e30370777fda04d140459e002117285d6d3bbeaa3bdae")
        self.assertIn("fallback-modern.pack --png splash-modern.png", (PKG / "PKGBUILD").read_text())
        fb = self.t / "fallback-modern.pack"
        run(sys.executable, PACKER, "modern", fb, "--png", own, check=True)
        self.assertEqual(fb.read_bytes(), self.packs["modern"].read_bytes())
        out = self.render("--progress", "0", fb)                       # a pack as FRAME
        self.assertEqual(out.read_bytes(), fb.read_bytes()[64 + 8 * 720:])
        bad = self.t / "bad-theme.pack"
        bad.write_bytes(self.packs["washi"].read_bytes()[:-1])
        out = self.render("--progress", "0", "--pack", bad, "--theme", "washi", fb)   # broken theme pack -> Modern
        self.assertEqual(out.read_bytes(), fb.read_bytes()[64 + 8 * 720:])
        out = self.render("--progress", "1", "--pack", bad, "--theme", "washi", fb)
        y = struct.unpack_from("<H", fb.read_bytes()[:64], 10)[0]
        o = ((y + 1) * W + 300) * 4
        self.assertEqual(out.read_bytes()[o:o + 3], bytes((0x64, 0x9f, 0xc3)))   # Modern's line, BGR

    def test_packer_refuses_art_without_the_line(self):
        r = run(sys.executable, PACKER, "washi", self.t / "x.pack", "--png", REPO / "packages" / ART["tokyo-night"])
        self.assertEqual(r.returncode, 1)
        self.assertFalse((self.t / "x.pack").exists())
        self.assertEqual(run(sys.executable, PACKER, "nord", self.t / "x.pack").returncode, 2)


class ScriptTests(Base):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=self.t))
        self.fat = self.d / "fat"
        self.fat.mkdir()
        self.themes = self.d / "themes"
        for sid, rel in ART.items():
            theme = "modern" if sid.startswith("modern") else sid
            dst = self.themes / theme / "splash" / Path(rel).name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / "packages" / rel, dst)
        self.src = self.d / "hint"
        self.env = dict(os.environ, CAPSTAN_AM2FAT=str(self.fat), CAPSTAN_AM2FAT_NOCHECK="1",
                        CAPSTAN_THEMES_ROOT=str(self.themes), CAPSTAN_SPLASH_PACK=str(PACKER),
                        CAPSTAN_SPLASH_BIN=str(BIN), CAPSTAN_SPLASH_CACHE=str(self.d / "cache.pack"),
                        CAPSTAN_SPLASH_CACHE_IDLE="1", CAPSTAN_SPLASH_SHARE=str(PKG))

    def hint(self, word: str | None):
        if word is not None:
            self.src.write_text(word + "\ntheme x\n")
        r = run("sh", PKG / "capstan-splash-hint", self.src, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        f = self.fat / "capstan" / "splash"
        return f.read_text().strip() if f.exists() else None

    def test_hint_prepares_each_pack(self):
        for sid in ART:
            self.assertEqual(self.hint(sid), sid)
            r = run(BIN, "pack-check", self.fat / "capstan" / "splash.pack", "--theme", sid)
            self.assertEqual(r.returncode, 0, sid)
            self.assertEqual((self.fat / "capstan" / "splash.pack").read_bytes(), self.packs[sid].read_bytes(), sid)
        names = sorted(p.name for p in (self.fat / "capstan").iterdir())
        self.assertEqual(names, ["splash", "splash.pack", "splash.stamp"])

    def test_unknown_missing_and_symlinked_hints_mean_default(self):
        self.assertEqual(self.hint("washi"), "washi")
        for word in ("nord", "../../etc", "WASHI", ""):
            self.assertEqual(self.hint(word), "default", word)
        self.src.unlink()
        self.assertEqual(self.hint(None), "default")
        real = self.d / "real"
        real.write_text("washi\n")
        self.src.symlink_to(real)
        self.assertEqual(self.hint(None), "default")

    def test_missing_or_broken_art_means_default(self):
        (self.themes / "washi" / "splash" / "splash-washi.png").unlink()
        self.assertEqual(self.hint("washi"), "default")
        shutil.copy2(REPO / "packages" / ART["tokyo-night"], self.themes / "washi" / "splash" / "splash-washi.png")
        self.assertEqual(self.hint("washi"), "default")    # no crimson line in that art: refused

    def test_unchanged_art_is_not_rebuilt_changed_art_is(self):
        self.hint("atlas-liner")
        pack = self.fat / "capstan" / "splash.pack"
        ino = pack.stat().st_ino
        self.hint("atlas-liner")
        self.assertEqual(pack.stat().st_ino, ino)
        art = self.themes / "atlas-liner" / "splash" / "splash-atlas-liner.png"
        os.utime(art, (art.stat().st_atime, art.stat().st_mtime + 10))
        self.hint("atlas-liner")
        self.assertNotEqual(pack.stat().st_ino, ino)
        pack.write_bytes(b"garbage")                     # a damaged pack is rebuilt even with a matching stamp
        self.hint("atlas-liner")
        self.assertEqual(run(BIN, "pack-check", pack, "--theme", "atlas-liner").returncode, 0)

    def fake_bin(self) -> Path:
        f = self.d / "fake-splash"
        f.write_text('#!/bin/sh\necho "$@"\n')
        f.chmod(0o755)
        return f

    def test_late2_passes_theme_pack_and_the_modern_fallback(self):
        env = dict(self.env, CAPSTAN_SPLASH_BIN=str(self.fake_bin()))
        (self.fat / "capstan").mkdir(exist_ok=True)
        for word, theme in (("washi", "washi"), ("midnight-gold", "midnight-gold"), ("../x", "default"),
                            ("", "default"), ("-x", "default"), ("modern-bright", "modern-bright")):
            (self.fat / "capstan" / "splash").write_text(word + "\n")
            out = run("sh", PKG / "capstan-splash-late2", env=env).stdout.split()
            self.assertEqual(out[:3], ["late", "2", f"{PKG}/fallback-modern.pack"], word)
            self.assertEqual(out[out.index("--theme") + 1], theme, word)
            self.assertEqual(out[out.index("--pack") + 1], f"{self.fat}/capstan/splash.pack")
            self.assertEqual(out[out.index("--pack-cache") + 1], "/var/lib/capstan/splash.pack")
            self.assertNotIn("--variant", out)
        self.assertNotIn("background.xrgb8888", "".join(
            ln for ln in (PKG / "capstan-splash-late2").read_text().splitlines() if not ln.startswith("#")))

    def test_cache_copies_only_valid_changed_packs(self):
        cache = self.d / "cache.pack"
        self.hint("sage-bureau")
        r = run("sh", PKG / "capstan-splash-cache", env=self.env)
        self.assertEqual(cache.read_bytes(), (self.fat / "capstan" / "splash.pack").read_bytes(), r.stderr)
        ino = cache.stat().st_ino
        run("sh", PKG / "capstan-splash-cache", env=self.env)
        self.assertEqual(cache.stat().st_ino, ino)        # unchanged: not copied again
        self.hint("washi")
        run("sh", PKG / "capstan-splash-cache", env=self.env)
        self.assertEqual(cache.read_bytes(), self.packs["washi"].read_bytes())
        (self.fat / "capstan" / "splash").write_text("modern\n")   # hint and pack disagree: keep the copy
        run("sh", PKG / "capstan-splash-cache", env=self.env)
        self.assertEqual(cache.read_bytes(), self.packs["washi"].read_bytes())
        self.assertEqual([p.name for p in self.d.iterdir() if p.name.startswith(".splash")], [])


if __name__ == "__main__":
    if not BIN:
        sys.exit("usage: test-splash-packs.py SPLASH_BIN")
    unittest.main(argv=sys.argv[:1], verbosity=1)
