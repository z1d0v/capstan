"""Music card location: env, path.conf, auto-detect, and no card."""
from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from capstan_library import paths
from capstan_library.paths import (
    is_card_path,
    music_card_note,
    music_card_uuid,
    read_mount_table as _read_mount_table,
    refuse_write,
    resolve_music_card,
)

FIXTURE_UUID = "0000-C0DE"


def _clear_card_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in {
            "CAPSTAN_MUSIC_CARD",
            "AM2_MUSIC_CARD",
            "CAPSTAN_PATH_CONF",
            "AM2_PATH_CONF",
            "XDG_CONFIG_HOME",
        }
    }


class MusicCardTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.linux = self.root / "run-media" / "tester"
        self.android = self.root / "storage"
        self.linux.mkdir(parents=True)
        self.android.mkdir(parents=True)
        self.mounts_file = self.root / "mounts"
        self.mounts_file.write_text("")
        self._stack = self._isolate()
        self._stack.__enter__()

    def tearDown(self):
        self._stack.__exit__(None, None, None)
        self.td.cleanup()

    def _mounts(self, path=None):
        return _read_mount_table(self.mounts_file)

    def _isolate(self, extra_env=None):
        env = _clear_card_env()
        if extra_env:
            env.update(extra_env)
        stack = ExitStack()
        stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
        stack.enter_context(mock.patch.object(paths, "linux_media_roots", return_value=[self.linux]))
        stack.enter_context(mock.patch.object(paths, "android_storage_roots", return_value=[self.android]))
        stack.enter_context(mock.patch.object(paths, "read_mount_table", side_effect=self._mounts))
        return stack

    def _add_linux_card(self, uuid=FIXTURE_UUID, fstype="vfat"):
        mount = self.linux / uuid
        (mount / "Music").mkdir(parents=True)
        self.mounts_file.write_text(f"/dev/sdb1 {mount} {fstype} rw,nosuid,nodev 0 0\n")
        return mount

    def test_env_uuid_overrides_and_refuses_android_layout(self):
        os.environ["CAPSTAN_MUSIC_CARD"] = FIXTURE_UUID
        uuid, mount = resolve_music_card()
        self.assertEqual(uuid, FIXTURE_UUID)
        self.assertIsNone(mount)
        self.assertTrue(is_card_path(f"/storage/{FIXTURE_UUID}/foo"))
        self.assertTrue(is_card_path(f"/mnt/media_rw/{FIXTURE_UUID}/foo"))
        self.assertFalse(is_card_path("/storage/1111-2222/foo"))
        with self.assertRaises(ValueError) as ctx:
            refuse_write(Path(f"/storage/{FIXTURE_UUID}/track.flac"), "test")
        self.assertIn(FIXTURE_UUID, str(ctx.exception))
        refuse_write(self.root / "stats.json", "test")

    def test_env_path_and_lowercase_uuid(self):
        mount = self.linux / "music-card"
        (mount / "Music").mkdir(parents=True)
        os.environ["CAPSTAN_MUSIC_CARD"] = str(mount)
        uuid, found = resolve_music_card()
        self.assertIsNone(uuid)
        self.assertEqual(found, mount)
        self.assertTrue(is_card_path(mount / "Music" / "album"))
        self.assertFalse(is_card_path(self.linux / "other"))

        os.environ["CAPSTAN_MUSIC_CARD"] = "0000-c0de"
        uuid, _found = resolve_music_card()
        self.assertEqual(uuid, FIXTURE_UUID)
        self.assertTrue(is_card_path(Path("/storage/0000-c0de/x")))

    def test_env_overrides_config_and_auto_detect(self):
        self._add_linux_card("1111-AAAA")
        conf = self.root / "path.conf"
        conf.write_text("stage=b\nmusic_card=2222-BBBB\n")
        os.environ["CAPSTAN_PATH_CONF"] = str(conf)
        os.environ["CAPSTAN_MUSIC_CARD"] = FIXTURE_UUID
        self.assertEqual(music_card_uuid(), FIXTURE_UUID)
        self.assertTrue(is_card_path(f"/storage/{FIXTURE_UUID}/a"))
        self.assertFalse(is_card_path("/storage/2222-BBBB/a"))
        self.assertFalse(is_card_path("/storage/1111-AAAA/a"))

    def test_path_conf_and_xdg_config(self):
        conf = self.root / "path.conf"
        conf.write_text("# comment\nmusic_card=0000-C0DE\n")
        os.environ["CAPSTAN_PATH_CONF"] = str(conf)
        self.assertEqual(music_card_uuid(), FIXTURE_UUID)

        del os.environ["CAPSTAN_PATH_CONF"]
        xdg = self.root / "xdg"
        dest = xdg / "capstan-player"
        dest.mkdir(parents=True)
        (dest / "path.conf").write_text("music_card=/media/tester/0000-C0DE\n")
        os.environ["XDG_CONFIG_HOME"] = str(xdg)
        uuid, mount = resolve_music_card()
        self.assertEqual(uuid, FIXTURE_UUID)
        self.assertEqual(mount, Path("/media/tester/0000-C0DE"))

    def test_auto_detect_linux_vfat_with_music(self):
        mount = self._add_linux_card(FIXTURE_UUID, fstype="exfat")
        uuid, found = resolve_music_card()
        self.assertEqual(uuid, FIXTURE_UUID)
        self.assertEqual(found, mount)
        self.assertTrue(is_card_path(mount / "Music" / "Library"))
        self.assertIn(FIXTURE_UUID, music_card_note())

    def test_auto_detect_skips_non_vfat_and_missing_music(self):
        other = self.linux / "ext-disk"
        (other / "Music").mkdir(parents=True)
        empty = self.linux / FIXTURE_UUID
        empty.mkdir()
        self.mounts_file.write_text(
            f"/dev/sdb1 {other} ext4 rw 0 0\n"
            f"/dev/sdc1 {empty} vfat rw 0 0\n"
        )
        uuid, found = resolve_music_card()
        self.assertIsNone(uuid)
        self.assertIsNone(found)

    def test_auto_detect_android_storage_layout(self):
        card = self.android / FIXTURE_UUID
        card.mkdir()
        uuid, found = resolve_music_card()
        self.assertEqual(uuid, FIXTURE_UUID)
        self.assertEqual(found, card)
        self.assertTrue(is_card_path(card / "Android"))

    def test_no_card_falls_back_to_internal_only(self):
        uuid, found = resolve_music_card()
        self.assertIsNone(uuid)
        self.assertIsNone(found)
        self.assertFalse(is_card_path(f"/storage/{FIXTURE_UUID}/foo"))
        self.assertFalse(is_card_path("/mnt/media_rw/0000-C0DE/foo"))
        refuse_write(self.root / "stats.json", "test")
        with self.assertRaises(ValueError):
            refuse_write(self.root / "Music" / "track.flac", "test")



if __name__ == "__main__":
    unittest.main()
