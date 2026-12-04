"""install-user.sh --migrate in a throwaway HOME with stub systemctl/pgrep/pkill."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUB = """#!/bin/bash
echo "$(basename "$0") $*" >> "$STUB_LOG"
if [ "$(basename "$0")" = systemctl ]; then
  case "$*" in
    *is-enabled*am2-player.service*) exit 0 ;;
    *is-enabled*) exit 1 ;;
    *list-units*) echo "am2-player-ui-run1.service loaded active running transient" ;;
  esac
fi
if [ "$(basename "$0")" = pgrep ]; then exit 1; fi
exit 0
"""


class MigrateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.stubs = Path(self.tmp.name) / "stubs"
        self.stubs.mkdir()
        for n in ("systemctl", "pgrep", "pkill", "cmp", "diff"):
            p = self.stubs / n
            p.write_text(STUB)
            p.chmod(0o755)
        self.log = Path(self.tmp.name) / "stub.log"
        self.env = dict(os.environ, HOME=str(self.home), STUB_LOG=str(self.log),
                        PATH=f"{self.stubs}:{os.environ['PATH']}")
        self.env.pop("PYTHONUSERBASE", None)
        self.site = Path(subprocess.check_output(
            [sys.executable, "-m", "site", "--user-site"], env=self.env, text=True).strip())
        h = self.home

        def w(rel, text="x"):
            p = h / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            return p
        # old install
        w(f"{self.site.relative_to(h)}/am2_player/__init__.py")
        w(f"{self.site.relative_to(h)}/am2_ui/app.py")
        for b in ("am2-player-service", "am2-player-open", "am2-player-ui", "am2-widgets"):
            w(f".local/bin/{b}")
        unitd = ".config/systemd/user"
        for u in ("am2-player.service", "am2-widgets.service", "am2-player-ui.service"):
            w(f"{unitd}/{u}", "[Service]\nExecStart=%h/.local/bin/x\n")
        (h / unitd / "default.target.wants").mkdir()
        os.symlink("../am2-player.service", h / unitd / "default.target.wants/am2-player.service")
        w(f"{unitd}/am2-player.service.d/mpd-tcp.conf",
          "[Service]\nEnvironment=AM2_MPD_HOST=127.0.0.1\nExecStart=\n"
          "ExecStart=%h/.local/bin/am2-player-service --port 6600\n")
        w(f"{unitd}/mpd.service.d/am2.conf", "[Service]\nPrivateUsers=no\n")
        w(".local/share/applications/am2-player.desktop")
        w(".local/share/am2-player/library.db", "DB")
        w(".local/share/am2-player/stats.json", "{}")
        w(".local/share/am2-player/bios/fixture-trio.json",
          (ROOT / "tests/fixtures/notes/bios/fixture-trio.json").read_text())
        w(".local/share/am2-player/bios/my-own.json", '{"mine": 1}')
        w(".cache/am2-player/art/ab-256.png", "PNG")
        w(".config/am2-player/sound.json", '{"eq": 1}')
        self.mpd_conf = w(".config/mpd/mpd.conf", "music_directory \"~/Music/Library\"\n")
        self.playlist = w(".config/mpd/playlists/Favorites.m3u", "a.flac\n")
        self.music = w("Music/Library/a.flac", "FLAC")
        w(".config/hypr/am2-player.lua", "-- old binds\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, *args):
        return subprocess.run(["bash", str(ROOT / "install-user.sh"), *args], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def test_dry_run_changes_nothing(self):
        before = sorted(str(p) for p in self.home.rglob("*"))
        r = self.run_install("--migrate", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would:", r.stdout)
        self.assertEqual(before, sorted(str(p) for p in self.home.rglob("*")))

    def test_migrate(self):
        r = self.run_install("--migrate")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        h = self.home
        log = self.log.read_text()
        for u in ("am2-player.service", "am2-widgets.service", "am2-player-ui.service",
                  "am2-player-ui-run1.service"):
            self.assertIn(f"systemctl --user stop {u}", log)
            self.assertIn(f"systemctl --user disable {u}", log)
        self.assertIn("systemctl --user enable capstan-player.service", log)
        self.assertNotIn("enable capstan-widgets", log)
        self.assertNotIn(" start ", log)
        # cmp/diff (diffutils) are not on the device: the installer must not call them.
        self.assertNotIn("\ncmp ", "\n" + log)
        self.assertNotIn("\ndiff ", "\n" + log)
        unitd = h / ".config/systemd/user"
        self.assertFalse(list(unitd.glob("am2-*")))
        self.assertFalse(os.path.lexists(unitd / "default.target.wants/am2-player.service"))
        for u in ("capstan-player.service", "capstan-widgets.service", "capstan-player-ui.service", "capstan-shell.service"):
            self.assertTrue((unitd / u).is_file())
        drop = (unitd / "capstan-player.service.d/mpd-tcp.conf").read_text()
        self.assertIn("CAPSTAN_MPD_HOST=127.0.0.1", drop)
        self.assertIn("%h/.local/bin/capstan-player-service --port 6600", drop)
        self.assertTrue((h / ".config/capstan-player/migrated/am2-player.service.d/mpd-tcp.conf").is_file())
        self.assertEqual((unitd / "mpd.service.d/am2.conf").read_text(), "[Service]\nPrivateUsers=no\n")
        self.assertFalse((self.site / "am2_player").exists())
        self.assertFalse((self.site / "am2_ui").exists())
        self.assertTrue((self.site / "capstan_player_ui/app.py").is_file())
        self.assertTrue((self.site / "capstan_ui/__init__.py").is_file())
        self.assertFalse((self.site / "capstan_ui/app.py").exists())
        self.assertFalse(list((h / ".local/bin").glob("am2-*")))
        self.assertTrue((h / ".local/bin/capstan-player-ui").is_file())
        self.assertFalse((h / ".local/share/applications/am2-player.desktop").exists())
        self.assertFalse((h / ".local/share/am2-player").exists())
        self.assertFalse((h / ".cache/am2-player").exists())
        self.assertEqual((h / ".local/share/capstan-player/library.db").read_text(), "DB")
        self.assertEqual((h / ".local/share/capstan-player/stats.json").read_text(), "{}")
        self.assertEqual((h / ".local/share/capstan-player/bios/my-own.json").read_text(), '{"mine": 1}')
        self.assertEqual((h / ".cache/capstan-player/art/ab-256.png").read_text(), "PNG")
        self.assertEqual((h / ".config/capstan-player/sound.json").read_text(), '{"eq": 1}')
        self.assertTrue((h / ".config/am2-player/sound.json").is_file())
        # untouched
        self.assertEqual(self.mpd_conf.read_text(), "music_directory \"~/Music/Library\"\n")
        self.assertEqual(self.playlist.read_text(), "a.flac\n")
        self.assertEqual(self.music.read_text(), "FLAC")
        # shim
        shim = (h / ".config/hypr/am2-player.lua").read_text()
        self.assertIn('"/.config/hypr/capstan-player.lua"', shim)
        self.assertIn("io.open(f", shim)
        self.assertIn("dofile(f)", shim)
        self.assertNotIn("hl.bind", shim)
        self.assertTrue(list((h / ".config/hypr").glob("am2-player.lua.bak-*")))
        lua = (h / ".config/hypr/capstan-player.lua").read_text()
        self.assertIn("--dest=org.mpris.MediaPlayer2.capstan", lua)
        self.assertIn("start capstan-player.service capstan-widgets.service", lua)
        self.assertNotIn("capstan-osd.service", lua)
        self.assertNotIn("capstan-shell.service", lua)
        self.assertNotIn("MediaPlayer2.am2", lua)

    def test_migrate_never_overwrites_new_data(self):
        new = self.home / ".local/share/capstan-player/library.db"
        new.parent.mkdir(parents=True)
        new.write_text("NEW")
        r = self.run_install("--migrate")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(new.read_text(), "NEW")
        self.assertEqual((self.home / ".local/share/am2-player/library.db").read_text(), "DB")
        self.assertIn("kept (exists at new path)", r.stdout)


if __name__ == "__main__":
    unittest.main()
