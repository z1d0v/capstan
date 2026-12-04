"""On-screen keyboard colours follow the active theme.

capstan-osk (Hacker's capstan-wvkbd) is never edited: capstan_ui.osk writes
its colours to $XDG_CACHE_HOME/capstan/osk and points capstan-osk there.
No real wvkbd, compositor or device is involved; the end-to-end test runs
Hacker's capstan-osk script (read only) against a recording fake binary.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "preview" / "keyboard-20261123"))

from capstan_ui import osk  # noqa: E402
from capstan_ui.style import contrast_ratio  # noqa: E402

try:
    import themes_root as R  # noqa: E402  (dev/preview/keyboard-20261123, dev tree only)
except ImportError:
    R = None
from testsupport.paths import recipes_dir  # noqa: E402

WRAPPER = recipes_dir() / "pkgs/capstan-wvkbd/capstan-osk"


def h(x: str):
    x = x.lstrip("#")
    return tuple(int(x[i:i + 2], 16) / 255 for i in (0, 2, 4))


def cr(a: str, b: str) -> float:
    return contrast_ratio(h(a), h(b))


def have_themes() -> bool:
    return R is not None and all((R.SRC / t).is_dir() for t in R.THEMES)


@unittest.skipUnless(have_themes(), "theme sources not on this box")
class PaletteTests(unittest.TestCase):
    def test_every_theme_and_mode_reads(self):
        for t, m in R.VARIANTS:
            with self.subTest(theme=t, mode=m):
                tok = R.tokens(t, m)
                p = osk.palette(tok)
                self.assertEqual(p["press"], osk.hexc(tok["accent"]))    # pressed = the theme accent
                self.assertEqual(p["accent"], p["press"])
                self.assertEqual(p["text"], osk.hexc(tok["text"]))
                self.assertGreaterEqual(cr(p["text"], p["key"]), 4.5)
                self.assertGreaterEqual(cr(p["special_text"], p["special"]), 4.5)
                self.assertGreaterEqual(cr(p["text_press"], p["press"]), 4.5)
                self.assertGreaterEqual(cr(p["key"], p["board"]), 1.25)
                self.assertGreaterEqual(cr(p["special"], p["board"]), 1.1)
                self.assertNotEqual(p["special"], p["key"])
                self.assertEqual(p["font"], tok["font"])

    def test_dark_themes_use_the_page_background_as_board(self):
        for t in R.THEMES:
            with self.subTest(theme=t):
                tok = R.tokens(t, "dark")
                p = osk.palette(tok)
                self.assertEqual(p["mode"], "dark")
                self.assertEqual(p["board"], osk.hexc(tok["bg"]))

    def test_modern_bright_is_light_and_differs_from_dark(self):
        dark = osk.palette(R.tokens("modern", "dark"))
        bright = osk.palette(R.tokens("modern", "bright"))
        self.assertEqual(bright["mode"], "light")
        self.assertNotEqual(dark["board"], bright["board"])
        self.assertGreater(sum(h(bright["board"])), sum(h(dark["board"])))
        self.assertGreater(sum(h(bright["board"])), sum(h(bright["special"])))   # greyer special keys
        self.assertEqual(bright["text_press"], "#111113")                        # dark ink on gold

    def test_no_theme_falls_back_to_midnight_gold(self):
        mg = osk.palette(R.tokens("midnight-gold", "dark"))
        for t, m in R.VARIANTS:
            if t != "midnight-gold" and t != "tokyo-night":
                with self.subTest(theme=t, mode=m):
                    self.assertNotEqual(osk.palette(R.tokens(t, m))["board"], mg["board"])

    def test_colors_json_legacy_keys(self):
        p = osk.palette(R.tokens("modern", "bright"))
        cj = osk.colors_json(p)
        self.assertEqual(cj["darker_background"], p["board"])
        self.assertEqual(cj["lighter_background"], p["key"])
        self.assertEqual(cj["background"], p["special"])
        self.assertEqual(cj["accent"], p["press"])
        self.assertEqual(cj["foreground"], p["text"])
        self.assertEqual(cj["chrome"], p["special_text"])
        self.assertEqual(cj["selection"], p["swipe"])
        self.assertEqual(cj["osk_text_press"], p["text_press"])


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.d = Path(self.td.name)
        self._old = {k: os.environ.get(k) for k in
                     ("XDG_CACHE_HOME", "CAPSTAN_OSK", "CAPSTAN_OSK_BIN", "CAPSTAN_OSK_BIN_REAL")}
        os.environ["XDG_CACHE_HOME"] = str(self.d / "cache")
        os.environ.pop("CAPSTAN_OSK_BIN", None)
        os.environ.pop("CAPSTAN_OSK_BIN_REAL", None)
        osk._shown = False

    def tearDown(self):
        osk.wait()
        osk._shown = False
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def fake_osk(self) -> Path:
        """capstan-osk stand-in: logs verbs; stop clears 'running' after a
        short delay, status exits 1 when stopped."""
        log, run = self.d / "osk.log", self.d / "running"
        envlog = self.d / "env.log"
        script = self.d / "capstan-osk"
        script.write_text(
            "#!/bin/sh\n"
            f"echo \"$1\" >> '{log}'\n"
            f"echo \"$1 $CAPSTAN_THEME_DIR $CAPSTAN_OSK_BIN\" >> '{envlog}'\n"
            "case \"$1\" in\n"
            f"  show) touch '{run}' ;;\n"
            f"  stop) (sleep 0.15; rm -f '{run}') & ;;\n"
            f"  status) [ -e '{run}' ] || exit 1 ;;\n"
            "esac\nexit 0\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        os.environ["CAPSTAN_OSK"] = str(script)
        self.log, self.run, self.envlog = log, run, envlog
        return script

    def calls(self) -> list[str]:
        return self.log.read_text().split() if self.log.exists() else []


PAL_A = {"bg": (0.0, 0.0, 0.0), "surface": (0.09, 0.09, 0.1), "text": (0.95, 0.95, 0.95),
         "text_dim": (0.56, 0.56, 0.58), "accent": (0.76, 0.62, 0.39), "frame": (0.2, 0.2, 0.2),
         "font": "Inter"}
PAL_B = dict(PAL_A, bg=(0.96, 0.96, 0.94), surface=(1.0, 1.0, 1.0), text=(0.07, 0.07, 0.07),
             text_dim=(0.43, 0.43, 0.45), accent=(0.79, 0.64, 0.15))


class ConfigTests(_Tmp):
    def test_files_and_signature(self):
        d, changed = osk.write_config(osk.palette(PAL_A))
        self.assertFalse(changed)                          # first write: nothing stale
        self.assertTrue(d.startswith(str(self.d / "cache")))
        cj = json.loads(Path(d, "colors.json").read_text())
        self.assertEqual(cj["darker_background"], "#000000")
        self.assertIn('ui = "Inter"', Path(d, "theme.toml").read_text())
        shim = Path(osk.shim_path(d))
        self.assertEqual(shim.name, "wvkbd-mobintl")      # capstan-osk's pgrep -x name
        self.assertTrue(os.access(shim, os.X_OK))
        self.assertIn("--text-press", shim.read_text())
        self.assertEqual(osk.write_config(osk.palette(PAL_A)), (d, False))
        self.assertEqual(osk.write_config(osk.palette(PAL_B)), (d, True))
        self.assertEqual(json.loads(Path(d, "colors.json").read_text())["mode"], "light")

    def test_only_under_the_cache_dir(self):
        osk.write_config(osk.palette(PAL_A))
        files = sorted(str(p.relative_to(self.d)) for p in self.d.rglob("*") if p.is_file())
        self.assertEqual(files, ["cache/capstan/osk/bin/wvkbd-mobintl", "cache/capstan/osk/colors.json",
                                 "cache/capstan/osk/signature", "cache/capstan/osk/theme.toml"])

    def test_cli_print(self):
        p = subprocess.run([sys.executable, "-m", "capstan_ui.osk", "--print"], capture_output=True,
                           text=True, env=dict(os.environ, CAPSTAN_OSK=""), timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("osk_text_press", json.loads(p.stdout))
        self.assertFalse(Path(osk.cache_dir()).exists())   # --print writes no keyboard files


class RestartTests(_Tmp):
    def test_unchanged_palette_just_shows(self):
        self.fake_osk()
        osk.write_config(osk.palette(PAL_A))
        self.assertTrue(osk._run("show", osk.palette(PAL_A)))
        osk.wait()
        self.assertEqual(self.calls(), ["show"])
        line = self.envlog.read_text().split()
        self.assertEqual(line[1], osk.cache_dir())         # CAPSTAN_THEME_DIR -> our colours

    def test_changed_palette_stops_waits_then_shows(self):
        self.fake_osk()
        osk.write_config(osk.palette(PAL_A))
        self.run.touch()                                   # wvkbd running (hidden) in old colours
        t0 = time.monotonic()
        osk._run("show", osk.palette(PAL_B))
        osk.wait()
        c = self.calls()
        self.assertEqual(c[0], "stop")
        self.assertEqual(c[-1], "show")
        self.assertTrue(set(c[1:-1]) <= {"status"} and len(c) >= 3, c)
        self.assertLess(time.monotonic() - t0, osk.RESTART_WAIT_S + 1.0)

    def test_hide_never_rewrites_colours(self):
        self.fake_osk()
        osk.write_config(osk.palette(PAL_A))
        before = Path(osk.cache_dir(), "signature").read_text()
        osk._shown = True
        self.assertTrue(osk.hide())
        osk.wait()
        self.assertEqual(self.calls(), ["hide"])
        self.assertEqual(Path(osk.cache_dir(), "signature").read_text(), before)

    def test_retheme_hook_stops_a_hidden_stale_keyboard(self):
        self.fake_osk()
        osk.write_config(osk.palette(PAL_A))
        from unittest import mock
        osk._used = True
        self.addCleanup(setattr, osk, "_used", False)
        with mock.patch.object(osk, "tokens_now", lambda: dict(PAL_B)):
            osk._retheme()
            osk.wait()
        c = self.calls()
        self.assertEqual(c[0], "stop")
        self.assertNotIn("show", c)                        # not showing: next show relaunches

    def test_retheme_in_a_process_that_never_showed_does_nothing(self):
        # settings' theme-thumbnail child retheme()s to other themes
        self.fake_osk()
        osk.write_config(osk.palette(PAL_A))
        from unittest import mock
        with mock.patch.object(osk, "tokens_now", lambda: dict(PAL_B)):
            osk._retheme()
            osk.wait()
        self.assertEqual(self.calls(), [])
        self.assertEqual(json.loads(Path(osk.cache_dir(), "colors.json").read_text())["mode"], "dark")

    def test_hook_cli_stops_on_change_without_waiting(self):
        self.fake_osk()
        osk.write_config(osk.palette(PAL_A))
        from unittest import mock
        with mock.patch.object(osk, "tokens_now", lambda: dict(PAL_B)):
            self.assertEqual(osk.main(["modern"]), 0)
        self.assertEqual(self.calls(), ["stop"])
        with mock.patch.object(osk, "tokens_now", lambda: dict(PAL_B)):
            self.assertEqual(osk.main(["modern"]), 0)
        self.assertEqual(self.calls(), ["stop"])           # unchanged: nothing to do

    def test_retheme_hook_without_osk_does_nothing(self):
        os.environ["CAPSTAN_OSK"] = ""
        osk._retheme()
        osk.wait()
        self.assertFalse((self.d / "cache").exists())


@unittest.skipUnless(WRAPPER.is_file() and shutil.which("setsid") and shutil.which("pgrep"),
                     "capstan-wvkbd recipe not on this box")
class WrapperEndToEndTests(_Tmp):
    """Hacker's capstan-osk (unchanged, run from the recipe) with our dir
    and shim: the fake wvkbd sees the theme colours, last option wins."""

    def test_capstan_osk_launches_with_theme_colours(self):
        argv_log = self.d / "argv.log"
        real = self.d / "realbin" / "wvkbd-mobintl"
        real.parent.mkdir()
        real.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{argv_log}'\n", encoding="utf-8")
        real.chmod(0o755)
        os.environ["CAPSTAN_OSK_BIN_REAL"] = str(real)
        pal = osk.palette(PAL_B)
        d, _ = osk.write_config(pal)
        env = osk.osk_env(d)
        self.assertEqual(env["CAPSTAN_OSK_BIN"], osk.shim_path(d))
        env["HOME"] = str(self.d)
        subprocess.run(["sh", str(WRAPPER), "show"], env=env, timeout=10, check=False)
        for _ in range(100):
            if argv_log.exists() and argv_log.read_text():
                break
            time.sleep(0.02)
        args = argv_log.read_text().split("\n")

        def last(flag):
            idx = [i for i, a in enumerate(args) if a == flag]
            return args[idx[-1] + 1]

        self.assertEqual(last("--bg"), pal["board"][1:])
        self.assertEqual(last("--fg"), pal["key"][1:])
        self.assertEqual(last("--fg-sp"), pal["special"][1:])
        self.assertEqual(last("--press"), pal["press"][1:])
        self.assertEqual(last("--press-sp"), pal["press"][1:])
        self.assertEqual(last("--text"), pal["text"][1:])
        self.assertEqual(last("--text-sp"), pal["special_text"][1:])
        self.assertEqual(last("--text-press"), pal["text_press"][1:])     # the shim's fix
        self.assertEqual(last("--text-press-sp"), pal["text_press"][1:])
        self.assertEqual(last("-fn"), "Inter 11")
        self.assertNotIn("--no-feedback", args)


class EqOffRuleDocTests(unittest.TestCase):
    def test_libctl_off_resets_to_flat(self):
        src = (ROOT / "capstan-widgets" / "capstan_player_ui" / "libctl.py").read_text()
        self.assertIn('eq.select("flat")', src)


if __name__ == "__main__":
    unittest.main()
