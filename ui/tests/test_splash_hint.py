"""Boot splash hint (~/.config/capstan/splash): splash id per theme (every shipped theme, Modern bright), atomic and
change-only writes, confined to a user home under /home, never raises, and the
shell keeps it in step with theme changes."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sib in ("capstan-ui", "capstan-shell", "capstan-widgets", "capstan-player", "capstan-settings"):
    sys.path.insert(0, str(ROOT / sib))

from capstan_ui import splashhint as SH  # noqa: E402


class _Home(unittest.TestCase):
    """A fake /home/<user> inside a temp dir; ALLOWED_HOME_ROOTS points at its /home."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.homes = base / "home"
        self.home = self.homes / "user"
        self.home.mkdir(parents=True)
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.home)}),
                  mock.patch.object(SH, "ALLOWED_HOME_ROOTS", (str(self.homes),))):
            p.start()
            self.addCleanup(p.stop)
        self.hint = self.home / ".config" / "capstan" / "splash"


class VariantTests(unittest.TestCase):
    SHIPPED = ("modern", "midnight-gold", "tokyo-night", "atlas-liner", "sage-bureau", "washi")

    def test_every_shipped_theme_gets_its_own_splash_anything_else_the_default(self):
        for tid in self.SHIPPED:
            self.assertEqual(SH.variant_for(tid), tid, tid)
        self.assertEqual(SH.variant_for("Midnight-Gold "), "midnight-gold")
        for tid in ("nord", "default", "modern-bright", "", None, "x/../y", "washi\nmodern"):
            self.assertEqual(SH.variant_for(tid), "default", tid)

    def test_modern_is_dark_only_splash(self):
        self.assertEqual(SH.variant_for("modern", "bright"), "modern")
        self.assertEqual(SH.variant_for("modern", "Bright "), "modern")
        self.assertEqual(SH.variant_for("modern", "dark"), "modern")
        self.assertEqual(SH.variant_for("modern", None), "modern")
        self.assertEqual(SH.variant_for("washi", "bright"), "washi")
        self.assertEqual(SH.variant_for("nord", "bright"), "default")

    def test_ids_match_the_boot_side_list(self):
        # capstan-splash-pack lists the built-in ids; capstan-splash-hint accepts
        # any valid [a-z0-9-] id (1..31 chars, matching capstan-splash.c) whose
        # theme dir ships splash/splash-<id>.png or splash/splash.png.
        pkg = ROOT.parent / "packages" / "capstan-splash"
        hint = (pkg / "capstan-splash-hint").read_text()
        self.assertIn('[ "${#L}" -le 31 ]', hint)
        self.assertIn('splash/splash-$V.png', hint)
        import importlib.machinery, importlib.util
        loader = importlib.machinery.SourceFileLoader("capstan_splash_pack", str(pkg / "capstan-splash-pack"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        self.assertEqual(set(mod.SPLASHES) | {"default"}, set(SH.splash_ids()))

    def test_content_format(self):
        self.assertEqual(SH.content_for("midnight-gold"), "midnight-gold\ntheme midnight-gold\n")
        self.assertEqual(SH.content_for("modern"), "modern\ntheme modern\n")
        self.assertEqual(SH.content_for("modern", "bright"), "modern\ntheme modern\n")
        self.assertEqual(SH.content_for("nord"), "default\ntheme nord\n")
        self.assertEqual(SH.content_for("bad id\nmidnight-gold"), "default\n")   # no injected second line
        self.assertEqual(SH.content_for(None), "default\n")


class WriteTests(_Home):
    def test_writes_and_round_trips(self):
        self.assertTrue(SH.write("midnight-gold"))
        self.assertEqual(self.hint.read_text(), "midnight-gold\ntheme midnight-gold\n")
        self.assertEqual(SH.read_variant(), "midnight-gold")
        self.assertEqual(self.hint.stat().st_mode & 0o777, 0o644)
        self.assertTrue(SH.write("tokyo-night"))
        self.assertEqual(SH.read_variant(), "tokyo-night")
        self.assertTrue(SH.write("modern"))
        self.assertEqual(SH.read_variant(), "modern")
        self.assertTrue(SH.write("nord"))
        self.assertEqual(SH.read_variant(), "default")
        self.assertEqual(sorted(p.name for p in self.hint.parent.iterdir()), ["splash"])   # no temp left

    def test_atomic_replace_and_unchanged_content_is_not_rewritten(self):
        SH.write("modern")
        ino = self.hint.stat().st_ino
        with mock.patch.object(SH.os, "replace", side_effect=AssertionError("rewrote unchanged hint")):
            self.assertTrue(SH.write("modern"))
        calls = []
        real = os.replace
        with mock.patch.object(SH.os, "replace", side_effect=lambda a, b: (calls.append((Path(a).name, Path(b).name)), real(a, b))):
            self.assertTrue(SH.write("midnight-gold"))
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0].startswith(".splash.") and calls[0][1] == "splash")
        self.assertNotEqual(self.hint.stat().st_ino, ino)   # renamed into place, not edited in place

    def test_failed_write_leaves_old_hint_and_no_temp(self):
        SH.write("midnight-gold")
        with mock.patch.object(SH.os, "fsync", side_effect=OSError("disk full")):
            self.assertFalse(SH.write("modern"))
        self.assertEqual(SH.read_variant(), "midnight-gold")
        self.assertEqual(sorted(p.name for p in self.hint.parent.iterdir()), ["splash"])

    def test_bad_or_missing_hint_reads_as_default(self):
        self.assertEqual(SH.read_variant(), "default")
        self.hint.parent.mkdir(parents=True)
        for raw in (b"", b"nord\n", b"modern-dark\n", b"\xff\xfe", b"../../etc\n"):
            self.hint.write_bytes(raw)
            self.assertEqual(SH.read_variant(), "default", raw)

    def test_never_follows_a_symlinked_hint_or_config_outside_home(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        self.hint.parent.mkdir(parents=True)
        self.hint.symlink_to(outside / "target")
        self.assertFalse(SH.write("midnight-gold"))
        self.assertFalse((outside / "target").exists())
        self.hint.unlink()
        cfg = self.home / ".config"
        (cfg / "capstan").rmdir()
        cfg.rmdir()
        cfg.symlink_to(outside)
        self.assertFalse(SH.write("midnight-gold"))
        self.assertEqual(list(outside.iterdir()), [])


class HomeGuardTests(unittest.TestCase):
    def test_refuses_homes_outside_home_root(self):
        for home in ("/", "/root", "/etc", "/usr/share/capstan", "/home", "/var/lib/x", ""):
            with self.subTest(home=home), mock.patch.dict(os.environ, {"HOME": home}), \
                    mock.patch.object(SH.Path, "home", side_effect=RuntimeError("no home")), \
                    mock.patch.object(SH.os, "open", side_effect=AssertionError("wrote outside a user home")):
                self.assertIsNone(SH.hint_path())
                self.assertFalse(SH.write("midnight-gold"))

    def test_device_style_home_is_allowed(self):
        home = Path("/home") / "user"   # a generic account under /home, as on the device
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(SH.hint_path(), home / ".config" / "capstan" / "splash")

    def test_sync_never_raises(self):
        with mock.patch.object(SH, "write", side_effect=RuntimeError("boom")):
            self.assertFalse(SH.sync(SimpleNamespace(id="modern")))


class ShellHookTests(_Home):
    def test_theme_change_in_the_shell_updates_the_hint(self):
        from capstan_shell import chrome

        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app.osd = app.shade = app.lock = app.aod = None
        app.bar = None
        app._refresh_bar = lambda: None
        th = SimpleNamespace(id="midnight-gold")
        with mock.patch.object(chrome, "read_look", return_value=SimpleNamespace(th=th)), \
                mock.patch("capstan_ui.style.retheme"):
            try:
                app._on_theme(th)
            except Exception:
                pass   # later redraw steps need real windows; the hint is written first
        self.assertEqual(SH.read_variant(), "midnight-gold")

    def test_modern_mode_stays_modern_splash(self):
        from capstan_shell import chrome

        app = chrome.ChromeApp.__new__(chrome.ChromeApp)
        app.osd = app.shade = app.lock = app.aod = None
        app.bar = None
        app._refresh_bar = lambda: None
        for mode, want in (("bright", "modern"), ("dark", "modern")):
            th = SimpleNamespace(id="modern", mode_name=mode)
            with mock.patch.object(chrome, "read_look", return_value=SimpleNamespace(th=th)), \
                    mock.patch("capstan_ui.style.retheme"):
                try:
                    app._on_theme(th)
                except Exception:
                    pass
            self.assertEqual(SH.read_variant(), want, mode)

    def test_real_modern_theme_is_dark_only(self):
        from capstan_ui import theme as T

        tdir = ROOT.parent / "packages" / "capstan-theme-modern" / "theme"
        with mock.patch.dict(os.environ, {"CAPSTAN_THEME_MODE": "bright", "CAPSTAN_THEME_CACHE": "off",
                                          "CAPSTAN_STATE_DIR": str(Path(self.tmp.name) / "st")}):
            th = T.reload(tdir)
        self.assertEqual((th.id, th.mode_name), ("modern", None))
        self.assertTrue(SH.sync(th))
        self.assertEqual(SH.read_variant(), "modern")

    def test_hook_swallows_errors(self):
        from capstan_shell import chrome

        with mock.patch.object(SH, "sync", side_effect=RuntimeError("boom")):
            chrome._sync_splash_hint(None)


if __name__ == "__main__":
    unittest.main()
