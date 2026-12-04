"""Config file, environment, and flag precedence."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from capstan_library_tools import USER_AGENT
from capstan_library_tools.config import load, parse_conf
from capstan_library_tools.util import (
    album_keys,
    artist_keys,
    check_ssh_host,
    fingerprint_name,
    safe_target_dir,
    slugify,
)


class ParseConfTests(unittest.TestCase):
    def test_comments_and_keys(self):
        data = parse_conf("# comment\nhost=player.example\nuser = capstan\n")
        self.assertEqual(data["host"], "player.example")
        self.assertEqual(data["user"], "capstan")

    def test_rejects_bad_line(self):
        with self.assertRaises(ValueError):
            parse_conf("just-a-host")


class LoadTests(unittest.TestCase):
    def test_flags_beat_env_beat_file(self):
        with TemporaryDirectory() as raw:
            path = Path(raw) / "host.conf"
            path.write_text("host=from-file\nuser=file-user\nmusic=/from/file\n")
            env = {
                "CAPSTAN_SYNC_HOST": "from-env",
                "CAPSTAN_MUSIC": "/from/env",
            }
            with patch.dict(os.environ, env, clear=False):
                # drop other capstan env that might leak from the runner
                for key in list(os.environ):
                    if key.startswith("CAPSTAN_") and key not in env:
                        os.environ.pop(key, None)
                settings = load(path, {"host": "from-flag"})
            self.assertEqual(settings.host, "from-flag")
            self.assertEqual(settings.user, "file-user")
            self.assertEqual(settings.music, "/from/env")
            self.assertEqual(settings.user_agent, USER_AGENT)

    def test_empty_flag_does_not_wipe(self):
        with TemporaryDirectory() as raw:
            path = Path(raw) / "host.conf"
            path.write_text("host=kept\n")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CAPSTAN_SYNC_HOST", None)
                settings = load(path, {"host": ""})
            self.assertEqual(settings.host, "kept")


class PathSafetyTests(unittest.TestCase):
    def test_accepts_nested_targets(self):
        self.assertEqual(safe_target_dir("~/Music/Library"), "~/Music/Library")
        self.assertEqual(safe_target_dir("/home/z1d0v/Music/Library"), "/home/z1d0v/Music/Library")

    def test_rejects_root_and_climb(self):
        for bad in ("/", "", "/etc", "/tmp/../etc", "~/../other", "~/../../etc", "..", "../Music"):
            with self.assertRaises(ValueError, msg=bad):
                safe_target_dir(bad)

    def test_rejects_bad_host(self):
        with self.assertRaises(ValueError):
            check_ssh_host("player.example; yes")
        with self.assertRaises(ValueError):
            check_ssh_host("player example")
        self.assertEqual(check_ssh_host("player.example"), "player.example")
        self.assertEqual(check_ssh_host("10.0.0.5"), "10.0.0.5")


class NameTests(unittest.TestCase):
    def test_keys_match_loader_style(self):
        self.assertIn("the belfries", artist_keys("The Belfries"))
        self.assertIn("belfries", artist_keys("The Belfries"))
        keys = album_keys("Fixture Trio", "First Session")
        self.assertIn("first session", keys)
        self.assertIn("fixture trio - first session", keys)
        self.assertIn("fixture trio|first session", keys)

    def test_slug_and_fingerprint(self):
        self.assertEqual(slugify("Jazz at the Tollhouse"), "jazz-at-the-tollhouse")
        self.assertEqual(fingerprint_name("The Belfries"), fingerprint_name("belfries"))
        self.assertEqual(fingerprint_name("Simen & Garvald"), fingerprint_name("Simen and Garvald"))


if __name__ == "__main__":
    unittest.main()
