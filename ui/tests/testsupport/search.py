"""Search fixtures: an invented catalogue, a fake search API and a test environment."""
from __future__ import annotations

import os
import stat
import tempfile
import time
from pathlib import Path

from capstan_library.browser import sort_letter
from capstan_ui import osk

from testsupport.libctl import FakeApi

ALBUMS = [
    {"artist": "The Belfries", "title": "The Belfries 1967 – 1970 (2023 Edition)", "year": "1973", "art": ""},
    {"artist": "The Belfries", "title": "The Belfries 1962 – 1966 (2023 Edition)", "year": "1973-04-02", "art": ""},
    {"artist": "Mirel Davanzo", "title": "Kiln Of Blue", "year": "1959", "art": ""},
    {"artist": "Morvella", "title": "Charvelo", "year": "2002", "art": ""},
    {"artist": "Morvella", "title": "Big Cove", "year": "1998", "art": ""},
    {"artist": "A colina não", "title": "7 de Junho", "year": "2022", "art": ""},
    {"artist": "Evalíana Torvine", "title": "Miss Clover", "year": "2025", "art": ""},
    {"artist": "Dalia Krenn", "title": "The Glen In The Outer Ring", "year": "2004", "art": ""},
    {"artist": "Ira Quenby", "title": "Blue & Wistful", "year": "1962", "art": ""},
]


ARTISTS = [{"name": n, "letter": sort_letter(n), "albums": [a for a in ALBUMS if a["artist"] == n]}
           for n in sorted({a["artist"] for a in ALBUMS})]


TRACKS = [
    {"title": "So Warm", "artist": "Mirel Davanzo", "album_artist": "Mirel Davanzo", "album": "Kiln Of Blue",
     "path": "/m/Mirel Davanzo/Kiln Of Blue/01 - So Warm.flac", "file": "Mirel Davanzo/Kiln Of Blue/01 - So Warm.flac"},
    {"title": "Blue in Grey", "artist": "Mirel Davanzo", "album_artist": "Mirel Davanzo", "album": "Kiln Of Blue",
     "path": "/m/Mirel Davanzo/Kiln Of Blue/03 - Blue in Grey.flac", "file": "Mirel Davanzo/Kiln Of Blue/03 - Blue in Grey.flac"},
    {"title": "Ash Blues", "artist": "Mirel Davanzo", "album_artist": "Mirel Davanzo", "album": "Kiln Of Blue",
     "path": "/m/a.flac", "file": "a.flac"},
    {"title": "Black Whistle", "artist": "Evalíana Torvine", "album_artist": "Evalíana Torvine", "album": "Miss Clover",
     "path": "/m/b.flac", "file": "b.flac"},
    {"title": "Canção sem chave", "artist": "Luína Sorval", "album_artist": "Luína Sorval", "album": "DanLindo",
     "path": "/m/c.flac", "file": "c.flac"},
] + [{"title": f"Blue Study {i}", "artist": "Ira Quenby", "album_artist": "Ira Quenby",
      "album": "Blue & Wistful", "path": f"/m/s{i}.flac", "file": f"s{i}.flac"} for i in range(8)]


class SearchApi(FakeApi):
    def library_albums(self):
        return {"sort": "artist", "albums": [dict(a) for a in ALBUMS]}

    def library_artists(self):
        return {"artists": [dict(a) for a in ARTISTS]}

    def library_tracks(self):
        self.calls.append(("library_tracks",))
        return {"tracks": [dict(t) for t in TRACKS]}

    def album(self, artist, title):
        self.calls.append(("album", artist, title))
        return {"artist": artist, "title": title, "art": "", "notes": {},
                "tracks_list": [dict(t, playable=True, duration_s=300) for t in TRACKS if t["album"] == title]}


class Env:
    """Temp state dir and a recording capstan-osk for each test."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self._old = {k: os.environ.get(k) for k in ("CAPSTAN_STATE_DIR", "CAPSTAN_OSK", "CAPSTAN_AUDIO_STATUS",
                                                    "CAPSTAN_SOUND", "XDG_STATE_HOME", "XDG_CACHE_HOME")}
        os.environ["CAPSTAN_STATE_DIR"] = str(d / "state")
        os.environ["XDG_CACHE_HOME"] = str(d / "cache")   # capstan_ui.osk writes the keyboard colours here
        os.environ["CAPSTAN_AUDIO_STATUS"] = str(d / "audio.json")
        os.environ["CAPSTAN_SOUND"] = str(d / "sound.json")
        self.osk_log = d / "osk.log"
        script = d / "capstan-osk"
        script.write_text(f"#!/bin/sh\necho \"$1\" >> '{self.osk_log}'\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        os.environ["CAPSTAN_OSK"] = str(script)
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

    def osk_calls(self, n: int | None = None) -> list[str]:
        for _ in range(100):  # Popen is asynchronous
            lines = self.osk_log.read_text(encoding="utf-8").split() if self.osk_log.exists() else []
            if n is None or len(lines) >= n:
                return lines
            time.sleep(0.02)
        return lines
