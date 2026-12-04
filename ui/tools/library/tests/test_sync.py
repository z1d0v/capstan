"""capstan-sync: dry-run by default, dest safety, fake rsync."""
from __future__ import annotations

import sys
from pathlib import Path as _Path

_TESTS_DIR = _Path(__file__).resolve().parent
_TOOLS_DIR = _TESTS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from capstan_library_tools.config import Settings
from capstan_library_tools.sync import build_command, main, parse_output
from support import make_library, read_rsync_argv, write_fake_rsync


class BuildCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.music = make_library(self.root / "Music")
        self.addCleanup(self.tmp.cleanup)

    def test_dry_run_default_has_no_delete(self):
        settings = Settings(
            music=str(self.music),
            host="player.example",
            user="capstan",
            target="~/Music/Library",
        )
        plan = build_command(settings, dry_run=True, delete=False, rsync_bin="/usr/bin/rsync")
        self.assertIn("--dry-run", plan.command)
        self.assertNotIn("--delete", plan.command)
        self.assertTrue(plan.dry_run)
        for pattern in (".DS_Store", "._*", ".Spotlight-V100", ".Trashes", ".fseventsd", "Icon\r"):
            self.assertIn(f"--exclude={pattern}", plan.command)
        self.assertEqual(plan.destination, "capstan@player.example:~/Music/Library/")
        # Source has a trailing slash so contents land *inside* the target.
        self.assertTrue(any(item.endswith(os_sep_music(self.music)) for item in plan.command if item.endswith(("/", "\\"))))
        self.assertIn("--", plan.command)
        self.assertNotIn("/etc", " ".join(plan.command))

    def test_apply_and_delete_flags(self):
        settings = Settings(music=str(self.music), target=str(self.root / "dest" / "Library"))
        plan = build_command(settings, dry_run=False, delete=True, rsync_bin="rsync")
        self.assertNotIn("--dry-run", plan.command)
        self.assertIn("--delete", plan.command)
        self.assertTrue(plan.local)
        self.assertTrue(plan.destination.endswith("/"))

    def test_no_default_excludes(self):
        settings = Settings(music=str(self.music), target=str(self.root / "dest" / "Library"))
        plan = build_command(settings, default_excludes=False, rsync_bin="rsync")
        self.assertFalse(any(arg.startswith("--exclude=") for arg in plan.command))

    def test_refuses_climbing_target(self):
        settings = Settings(music=str(self.music), host="player.example", user="capstan", target="/tmp/../etc")
        with self.assertRaises(ValueError):
            build_command(settings)

    def test_refuses_root_target(self):
        settings = Settings(music=str(self.music), host="player.example", user="capstan", target="/")
        with self.assertRaises(ValueError):
            build_command(settings)

    def test_ssh_requires_user(self):
        settings = Settings(music=str(self.music), host="player.example", target="~/Music/Library")
        with self.assertRaises(ValueError):
            build_command(settings)


def os_sep_music(music: Path) -> str:
    return str(music) + "/"


class FakeRsyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.music = make_library(self.root / "Music")
        self.rsync = write_fake_rsync(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_dry_run_cli_invokes_fake_rsync_and_prints_summary(self):
        code = main(
            [
                "--music", str(self.music),
                "--host", "player.example",
                "--user", "capstan",
                "--target", "~/Music/Library",
                "--rsync", str(self.rsync),
            ]
        )
        self.assertEqual(code, 0)
        argv = read_rsync_argv(self.root)
        self.assertIn("--dry-run", argv)
        self.assertNotIn("--delete", argv)
        self.assertIn("--protect-args", argv)
        self.assertIn("--exclude=.DS_Store", argv)
        self.assertIn("--exclude=._*", argv)
        self.assertIn("--exclude=Icon\r", argv)
        self.assertTrue(any(a.endswith("~/Music/Library/") or a.endswith("~/Music/Library") for a in argv))
        dest = [a for a in argv if a.startswith("capstan@player.example:")]
        self.assertEqual(dest, ["capstan@player.example:~/Music/Library/"])

    def test_apply_drops_dry_run(self):
        code = main(
            [
                "--music", str(self.music),
                "--target", str(self.root / "Library"),
                "--rsync", str(self.rsync),
                "--apply",
            ]
        )
        self.assertEqual(code, 0)
        argv = read_rsync_argv(self.root)
        self.assertNotIn("--dry-run", argv)
        # dest is local and stays under the requested directory
        dests = [a for a in argv if a.endswith("Library/") or a.endswith("Library")]
        self.assertTrue(dests)
        self.assertTrue(any(str(self.root / "Library") in a for a in dests))

    def test_no_default_excludes_cli(self):
        code = main(
            [
                "--music", str(self.music),
                "--target", str(self.root / "Library"),
                "--rsync", str(self.rsync),
                "--no-default-excludes",
            ]
        )
        self.assertEqual(code, 0)
        argv = read_rsync_argv(self.root)
        self.assertFalse(any(a.startswith("--exclude=") for a in argv))

    def test_climbing_target_never_calls_rsync(self):
        code = main(
            [
                "--music", str(self.music),
                "--host", "player.example",
                "--user", "capstan",
                "--target", "~/Music/../etc",
                "--rsync", str(self.rsync),
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(read_rsync_argv(self.root), [])


class ParseOutputTests(unittest.TestCase):
    def test_itemize(self):
        created, updated, deleted, hint = parse_output(
            ">f+++++++++ Artist/Album/a.flac\n"
            ">f.st...... Artist/Album/b.flac\n"
            "*deleting Artist/Album/gone.flac\n"
            "total size is 12,345\n"
        )
        self.assertEqual(created, ["Artist/Album/a.flac"])
        self.assertEqual(updated, ["Artist/Album/b.flac"])
        self.assertEqual(deleted, ["Artist/Album/gone.flac"])
        self.assertIn("12,345", hint)


if __name__ == "__main__":
    unittest.main()
