#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for capstan-theme metrics, asset picking and the shipped themes.

The shipped-theme tests read the staged themes in $CAPSTAN_THEMES_DIR (default build/themes; make them with
tools/dev/stage-themes.sh) and are skipped when there are none.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "packages/capstan-theme/capstan-theme"
THEMES = Path(os.environ.get("CAPSTAN_THEMES_DIR") or ROOT / "build/themes")


def load_cli():
    import importlib.machinery
    loader = importlib.machinery.SourceFileLoader("capstan_theme_cli", str(CLI))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.ct = load_cli()

    def test_fallback_is_wm1_panel(self):
        m = self.ct.compute_metrics(dict(self.ct.FALLBACK_PANEL))
        self.assertEqual(m["width"], 720)
        self.assertEqual(m["height"], 1280)
        self.assertEqual(m["physical_width_mm"], 65)
        self.assertEqual(m["physical_height_mm"], 117)
        self.assertEqual(m["orientation"], "portrait")
        self.assertAlmostEqual(m["dpi"], 278.74, places=1)
        self.assertAlmostEqual(m["scale"], 1.7421, places=3)
        self.assertEqual(m["base_dpi"], 160)

    def test_landscape_orientation(self):
        panel = dict(self.ct.FALLBACK_PANEL)
        panel["width"], panel["height"] = 1280, 720
        panel["physical_width_mm"], panel["physical_height_mm"] = 117, 65
        m = self.ct.compute_metrics(panel)
        self.assertEqual(m["orientation"], "landscape")
        self.assertEqual(m["width"], 1280)
        self.assertEqual(m["height"], 720)

    def test_fallback_is_sway_scale_2(self):
        m = self.ct.compute_metrics(dict(self.ct.FALLBACK_PANEL))
        self.assertEqual(m["compositor_scale"], 2.0)
        self.assertEqual((m["width_logical"], m["height_logical"]), (360, 640))
        self.assertAlmostEqual(m["scale_logical"], 0.871, places=3)

    def test_sway_overlay(self):
        fake = {"name": "DSI-1", "width": 720, "height": 1280, "source": "sway", "transform": 0,
                "compositor_scale": 2.0, "refresh_hz": 60.15}
        with mock.patch.object(self.ct, "collect_compositor", return_value=fake), mock.patch.object(
            self.ct, "collect_drm", return_value=None
        ):
            m = self.ct.compute_metrics()
        self.assertEqual((m["source"], m["compositor_scale"], m["width_logical"]), ("sway", 2.0, 360))

    def test_live_sway_outputs(self):
        # a fake sway IPC socket answering get_outputs with a recorded sway 1.12 reply (scale 2)
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "test_compositor", ROOT / "packages/capstan-session/tests/test_compositor.py")
        tc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tc)
        with tempfile.TemporaryDirectory() as t:
            fake = tc.FakeSway(os.path.join(t, "sway-ipc.1000.1.sock"))
            fake.start()
            try:
                helper = str(ROOT / "packages/capstan-session/capstan-compositor")
                env = {"XDG_RUNTIME_DIR": t, "CAPSTAN_COMPOSITOR_PY": helper}
                with mock.patch.dict(os.environ, env), mock.patch.object(self.ct, "collect_drm", return_value=None):
                    for k in ("SWAYSOCK", "HYPRLAND_INSTANCE_SIGNATURE", "CAPSTAN_COMPOSITOR"):
                        os.environ.pop(k, None)
                    panel = self.ct.collect_compositor()
                    m = self.ct.compute_metrics()
            finally:
                fake.close()
        self.assertEqual((panel["source"], panel["width"], panel["height"], panel["compositor_scale"]),
                         ("sway", 720, 1280, 2.0))
        self.assertEqual((m["source"], m["width_logical"], m["height_logical"]), ("sway", 360, 640))
        self.assertAlmostEqual(m["scale_logical"], 0.871, places=3)

    def test_sway_conf(self):
        m = self.ct.compute_metrics(dict(self.ct.FALLBACK_PANEL))
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "sway.conf"
            self.ct.generate_sway_conf({"accent": "#e8b730", "muted": "c5ae84", "background": "0b1c3a",
                                        "foreground": "f6dcac"}, {"cursor": {"size": 24}}, dest, m)
            text = dest.read_text()
        self.assertIn("seat * xcursor_theme Adwaita 21\n", text)  # 24 dp at 0.871 logical px per dp
        self.assertIn("client.focused          #e8b730 #0b1c3a #f6dcac #e8b730 #e8b730\n", text)

    def test_hyprctl_overlay(self):
        fake = {
            "name": "DSI-1",
            "width": 720,
            "height": 1280,
            "physical_width_mm": 65,
            "physical_height_mm": 117,
            "source": "hyprctl",
            "transform": 0,
            "compositor_scale": 1.6,
            "refresh_hz": 60.154,
        }
        with mock.patch.object(self.ct, "collect_compositor", return_value=fake), mock.patch.object(
            self.ct, "collect_drm", return_value=None
        ):
            m = self.ct.compute_metrics()
        self.assertEqual(m["source"], "hyprctl")
        self.assertEqual(m["compositor_scale"], 1.6)
        self.assertAlmostEqual(m["scale_logical"], m["scale"] / 1.6, places=3)
        self.assertIn("width", m)
        self.assertIn("height", m)
        self.assertIn("dpi", m)
        self.assertIn("scale", m)
        self.assertIn("orientation", m)

    def test_dp_to_px(self):
        self.assertEqual(self.ct.dp_to_px(48, 1.7421), 84)
        self.assertEqual(self.ct.dp_to_px(0, 1.7), 0)
        self.assertEqual(self.ct.dp_to_px(0.2, 1.0), 1)

    def test_edid_mm(self):
        edid = bytearray(128)
        edid[0:8] = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00])
        edid[21], edid[22] = 6, 12  # cm fallback
        # detailed timing at 54: width 65mm, height 117mm
        edid[54] = 1  # pixel clock low, non-zero so it's a DTD
        edid[64] = 65  # width mm low
        edid[65] = 117  # height mm low
        edid[66] = 0  # high nibbles
        self.assertEqual(self.ct.parse_edid_mm(bytes(edid)), (65, 117))


def write_png(path: Path, w: int, h: int):
    # Minimal 1-bit greyscale-ish IHDR-only is hard; write a real tiny RGB PNG via struct+zlib
    import zlib
    raw = b"".join(b"\x00" + (b"\x80\x80\x80" * w) for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )


class AssetAndDefaultTests(unittest.TestCase):
    def setUp(self):
        self.ct = load_cli()
        self.tmp = Path(tempfile.mkdtemp(prefix="capstan-theme-test-"))
        self.sys = self.tmp / "themes"
        (self.sys / "tokyo-night" / "backgrounds").mkdir(parents=True)
        (self.sys / "tokyo-night" / "icons").mkdir()
        (self.sys / "midnight-gold" / "backgrounds").mkdir(parents=True)
        (self.sys / "midnight-gold" / "assets").mkdir()
        (self.sys / "tokyo-night" / "theme.toml").write_text(
            '[theme]\nid = "tokyo-night"\n[wallpaper]\nfile = "backgrounds/01-panel"\n'
        )
        (self.sys / "tokyo-night" / "colors.toml").write_text('background = "#1a1b26"\naccent = "#7aa2f7"\n')
        (self.sys / "midnight-gold" / "theme.toml").write_text(
            '[theme]\nid = "midnight-gold"\ninherits = "tokyo-night"\n'
            '[wallpaper]\nfile = "backgrounds/01-panel"\n'
            '[assets]\nornament = "assets/ornament.svg"\n'
        )
        (self.sys / "midnight-gold" / "colors.toml").write_text('background = "#0b1c3a"\naccent = "#e8b730"\n')
        (self.sys / "DEFAULT").write_text("midnight-gold\n")
        # assets
        (self.sys / "midnight-gold" / "assets" / "ornament.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"></svg>\n'
        )
        (self.sys / "tokyo-night" / "backgrounds" / "01-panel.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 1280"></svg>\n'
        )
        (self.sys / "tokyo-night" / "backgrounds" / "01-panel-landscape.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"></svg>\n'
        )
        write_png(self.sys / "tokyo-night" / "backgrounds" / "01-panel-portrait-720x1280.png", 720, 1280)
        write_png(self.sys / "tokyo-night" / "backgrounds" / "01-panel-landscape-1280x720.png", 1280, 720)
        write_png(self.sys / "tokyo-night" / "backgrounds" / "01-panel-portrait-1080x1920.png", 1080, 1920)
        (self.sys / "tokyo-night" / "icons" / "play.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"></svg>\n'
        )
        write_png(self.sys / "tokyo-night" / "icons" / "play.png", 96, 96)
        self.ct.SYS_THEMES = self.sys
        # isolate HOME
        self.home = self.tmp / "home"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        os.environ["CAPSTAN_THEMES_DIR"] = str(self.sys)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_marker_wins_over_the_builtin_default(self):
        # The fixture's DEFAULT marker says midnight-gold; the CLI's own default is modern (0.8.0).
        self.assertEqual(self.ct.DEFAULT_THEME, "modern")
        self.assertEqual(self.ct.default_theme_id(), "midnight-gold")
        self.assertEqual(self.ct.BASE_THEME, "modern")

    def test_builtin_default_without_a_marker_is_modern(self):
        (self.sys / "DEFAULT").unlink()
        self.assertEqual(self.ct.default_theme_id(), "modern")

    def test_prefers_svg(self):
        metrics = self.ct.compute_metrics(dict(self.ct.FALLBACK_PANEL))
        found = self.ct.resolve_from_dir(self.sys / "tokyo-night", "wallpaper", metrics)
        self.assertIsNotNone(found)
        self.assertTrue(found.name.endswith(".svg"))
        self.assertIn(found.name, {"01-panel.svg", "01-panel-portrait.svg"})

    def test_best_fit_raster_when_no_svg(self):
        # remove SVGs so rasters compete
        for p in (self.sys / "tokyo-night" / "backgrounds").glob("*.svg"):
            p.unlink()
        metrics = self.ct.compute_metrics(dict(self.ct.FALLBACK_PANEL))
        found = self.ct.resolve_from_dir(self.sys / "tokyo-night", "wallpaper", metrics)
        self.assertEqual(found.name, "01-panel-portrait-720x1280.png")

    def test_landscape_picks_landscape_svg(self):
        panel = dict(self.ct.FALLBACK_PANEL)
        panel["width"], panel["height"] = 1280, 720
        panel["physical_width_mm"], panel["physical_height_mm"] = 117, 65
        metrics = self.ct.compute_metrics(panel)
        found = self.ct.resolve_from_dir(self.sys / "tokyo-night", "wallpaper", metrics)
        self.assertEqual(found.name, "01-panel-landscape.svg")

    def test_theme_specific_asset_does_not_leak_from_default(self):
        # tokyo-night is active: a midnight-gold-only asset must not resolve
        # via the global default.
        os.environ["HOME"] = str(self.home)
        # point current at tokyo-night
        cur = self.home / ".config/capstan/theme"
        cur.mkdir(parents=True)
        (cur / "current").symlink_to(self.sys / "tokyo-night")
        (cur / "current.name").write_text("tokyo-night\n")
        found = self.ct.resolve_asset("ornament")
        self.assertIsNone(found)

    def test_icon_prefers_svg(self):
        found = self.ct.resolve_from_dir(self.sys / "tokyo-night", "play")
        self.assertEqual(found.name, "play.svg")



class ShippedThemeTests(unittest.TestCase):
    """Assertions against the themes as installed (staged by tools/dev/stage-themes.sh)."""

    def setUp(self):
        if not (THEMES / "DEFAULT").is_file():
            self.skipTest(f"no staged themes in {THEMES} (run tools/dev/stage-themes.sh)")
        self.ct = load_cli()
        self.root = THEMES

    def test_default_is_modern(self):
        # Default theme is modern (Capstan 0.8.0).
        self.assertEqual((self.root / "DEFAULT").read_text().strip(), "modern")
        self.assertEqual(self.ct.DEFAULT_THEME, "modern")
        self.assertTrue((self.root / "modern" / "theme.toml").is_file())

    def test_no_tps_l2_leftover(self):
        leftover = self.root / "tps-l2"
        self.assertFalse(leftover.exists() or leftover.is_symlink())

    def test_shipped_ids_and_names(self):
        expected = {
            "midnight-gold": "Midnight Gold",
            "tokyo-night": "Tokyo Night",
            "atlas-liner": "Atlas liner",
            "sage-bureau": "Sage bureau",
            "washi": "Washi",
        }
        for slug, title in expected.items():
            manifest = (self.root / slug / "theme.toml").read_text()
            self.assertIn(f'id = "{slug}"', manifest)
            self.assertIn(f'name = "{title}"', manifest)
            self.assertFalse(
                "cassette player" in manifest.lower() or "tps-l2" in manifest.lower()
            )


    def test_shipped_picker_preview(self):
        from PIL import Image

        for slug in ("midnight-gold", "tokyo-night", "atlas-liner", "sage-bureau", "washi"):
            path = self.root / slug / "preview.png"
            self.assertTrue(path.is_file(), slug)
            with Image.open(path) as im:
                self.assertEqual(im.size, (360, 640), slug)


class ThemeCliJsonTests(unittest.TestCase):
    def setUp(self):
        self.ct = load_cli()
        self.tmp = Path(tempfile.mkdtemp(prefix="capstan-theme-cli-"))
        self.sys = self.tmp / "themes"
        self.home = self.tmp / "home"
        self.home.mkdir()
        for slug, title in (("tokyo-night", "Tokyo Night"), ("midnight-gold", "Midnight Gold")):
            d = self.sys / slug
            (d / "backgrounds").mkdir(parents=True)
            (d / "theme.toml").write_text(
                f'[theme]\nid = "{slug}"\nname = "{title}"\n'
                f'description = "{title} description"\nauthor = "Capstan"\n'
                f'version = "1"\nlicense = "CC0 1.0"\n'
            )
            (d / "colors.toml").write_text('background = "#000000"\naccent = "#ffffff"\n')
            write_png(d / "preview.png", 360, 640)
        (self.sys / "DEFAULT").write_text("midnight-gold\n")
        self.ct.SYS_THEMES = self.sys
        os.environ["HOME"] = str(self.home)
        os.environ["CAPSTAN_THEMES_DIR"] = str(self.sys)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _set_current(self, slug: str):
        cur = self.home / ".config/capstan/theme"
        cur.mkdir(parents=True, exist_ok=True)
        link = cur / "current"
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(self.sys / slug)
        (cur / "current.name").write_text(slug + "\n")

    def _run(self, argv):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.ct.main(argv)
        self.assertEqual(rc, 0, buf.getvalue())
        return buf.getvalue()

    def test_list_json_schema(self):
        self._set_current("midnight-gold")
        records = json.loads(self._run(["list", "--json"]))
        self.assertIsInstance(records, list)
        self.assertEqual([r["id"] for r in records], ["midnight-gold", "tokyo-night"])
        current = [r for r in records if r["current"]]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["id"], "midnight-gold")
        for rec in records:
            self.assertEqual(set(rec), set(self.ct.LIST_JSON_KEYS))
            self.assertTrue(rec["path"].startswith(str(self.sys)))
            self.assertTrue(rec["preview"].endswith("/preview.png"))
            self.assertTrue(Path(rec["preview"]).is_absolute())
            self.assertTrue(Path(rec["preview"]).is_file())
            self.assertEqual(rec["author"], "Capstan")
            self.assertEqual(rec["license"], "CC0 1.0")
            self.assertEqual(rec["version"], "1")

    def test_current_json_and_plain(self):
        self._set_current("tokyo-night")
        self.assertEqual(self._run(["current"]).strip(), "tokyo-night")
        rec = json.loads(self._run(["current", "--json"]))
        self.assertEqual(rec["id"], "tokyo-night")
        self.assertEqual(rec["name"], "Tokyo Night")
        self.assertTrue(rec["current"])
        self.assertEqual(set(rec), set(self.ct.LIST_JSON_KEYS))

    def test_set_writes_stamp_and_rejects_unknown(self):
        args = self.ct.argparse.Namespace(name="midnight-gold", quiet=True)
        rc = self.ct.cmd_set(args)
        self.assertEqual(rc, 0)
        state = self.home / ".config/capstan/theme"
        self.assertEqual((state / "current.name").read_text().strip(), "midnight-gold")
        self.assertTrue((state / "current").is_symlink())
        stamp = (state / "reload").read_text().strip()
        theme_id, ts = stamp.split()
        self.assertEqual(theme_id, "midnight-gold")
        self.assertTrue(ts.isdigit())
        with self.assertRaises(SystemExit) as cm:
            self.ct.cmd_set(self.ct.argparse.Namespace(name="does-not-exist", quiet=True))
        self.assertNotEqual(cm.exception.code, 0)

    def test_rapid_successive_sets_last_write_wins(self):
        """A later `set` must win even if the earlier apply finishes last."""
        import subprocess

        rundir = self.tmp / "run"
        rundir.mkdir()
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["CAPSTAN_THEMES_DIR"] = str(self.sys)
        env["XDG_RUNTIME_DIR"] = str(rundir)
        env["CAPSTAN_THEME_SET_DELAY"] = "0.3"
        # First set starts assemble after claiming tokyo-night; the second
        # claims midnight-gold while the first is still delayed.
        first = subprocess.Popen(
            [sys.executable, str(CLI), "set", "-q", "tokyo-night"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            # Wait until the first process has claimed, then start the second.
            wanted = rundir / "capstan-theme.wanted"
            for _ in range(50):
                if wanted.is_file() and "tokyo-night" in wanted.read_text():
                    break
                time.sleep(0.02)
            else:
                first.kill()
                self.fail(f"first set never claimed: {first.stderr.read() if first.stderr else ''}")
            second = subprocess.Popen(
                [sys.executable, str(CLI), "set", "-q", "midnight-gold"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except Exception:
            first.kill()
            raise
        out1, err1 = first.communicate(timeout=10)
        out2, err2 = second.communicate(timeout=10)
        self.assertEqual(first.returncode, 0, err1)
        self.assertEqual(second.returncode, 0, err2)
        self.assertEqual(out1.strip(), "tokyo-night")
        self.assertEqual(out2.strip(), "midnight-gold")
        state = self.home / ".config/capstan/theme"
        self.assertEqual((state / "current.name").read_text().strip(), "midnight-gold")
        self.assertEqual(self.ct.current_id(), "midnight-gold")
        stamp = (state / "reload").read_text().strip()
        self.assertTrue(stamp.startswith("midnight-gold "), stamp)
        rec = json.loads(self._run(["current", "--json"]))
        self.assertEqual(rec["id"], "midnight-gold")


if __name__ == "__main__":
    unittest.main()
