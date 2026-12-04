"""Capstan names: bus, interface, paths, and CAPSTAN_* environment variables."""
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from capstan_library import paths
from capstan_player import mpdclient, mpris
from capstan_player_ui import client as ui_client

ROOT = Path(__file__).resolve().parent.parent


class NamesTests(unittest.TestCase):
    def test_bus_and_interface(self):
        self.assertEqual(mpris.BUS_NAME, "org.mpris.MediaPlayer2.capstan")
        self.assertEqual(mpris.CAPSTAN_IFACE, "org.capstan.Player")
        self.assertEqual(mpris.UI_BUS_NAME, "org.capstan.PlayerUI")
        self.assertEqual(ui_client.UI_APP_ID, "org.capstan.PlayerUI")

    def test_data_paths(self):
        self.assertTrue(paths.DATA_HOME.endswith("/.local/share/capstan-player"))
        self.assertTrue(paths.CACHE_HOME.endswith("/.cache/capstan-player"))

    def test_env_capstan_wins(self):
        with mock.patch.dict(os.environ, {"CAPSTAN_MPD_HOST": "10.0.0.1", "CAPSTAN_MPD_PORT": "6601",
                                          "AM2_MPD_HOST": "10.0.0.2", "AM2_MPD_PORT": "6602"}):
            self.assertEqual(mpdclient._env_host(), ("10.0.0.1", 6601))

    def test_env_am2_ignored(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CAPSTAN_", "AM2_"))}
        env.update({"AM2_MPD_HOST": "10.0.0.2", "AM2_MPD_PORT": "6602", "AM2_LIBRARY_ROOTS": "/x/Music"})
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIsNone(mpdclient._env_host())
            self.assertNotIn("/x/Music", paths.default_roots())

    def test_no_am2_names_left_in_shipped_code(self):
        for pkg in ("capstan-player", "capstan-widgets", "capstan-ui", "capstan-shell", "capstan-settings"):
            for path in (ROOT / pkg).rglob("*"):
                if (not path.is_file() or "/data/" in str(path)
                        or path.suffix in (".png", ".pyc") or path.name == "am2-player.lua"):
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue
                if path.name == "PKGBUILD":  # conflicts=/replaces= name the old packages on purpose
                    text = "\n".join(
                        line for line in text.splitlines()
                        if not line.startswith(("conflicts=", "replaces="))
                    )
                scrubbed = text.replace("am2-player.lua", "")
                for bad in ("am2-player", "am2-widgets", "am2_player", "am2_widgets", "am2_library",
                            "am2_ui", "MediaPlayer2.am2", "org.omarchy"):
                    self.assertNotIn(bad, scrubbed, f"{bad} in {path}")
                leftover = re.search(r"\bAM2_[A-Z_]+\b", scrubbed)
                self.assertIsNone(leftover, f"{leftover.group(0) if leftover else ''} in {path}")

    def test_album_notes_say_track(self):
        import json
        for f in (ROOT / "capstan-player/data/albums").glob("*.json"):
            d = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                continue
            text = " ".join([d.get("notes") or ""] + list(d.get("paragraphs") or []))
            for bad in ("title song", "the song that carried", "original songs", "each song", "quieter songs"):
                self.assertNotIn(bad, text, f"{bad!r} in {f.name}")


if __name__ == "__main__":
    unittest.main()
