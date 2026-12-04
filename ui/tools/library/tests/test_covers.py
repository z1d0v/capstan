"""capstan-fetch-covers: MusicBrainz + CAA, never writes into the source."""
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

from capstan_library_tools.covers import main, run
from capstan_library_tools.http import Client
from capstan_library_tools.mb import MusicBrainz
from capstan_library_tools.music import read_tags

from support import FakeFetch, make_library, tiny_jpeg, write_tagged


MB = "https://musicbrainz.org/ws/2"
CAA = "https://coverartarchive.org"
RELEASE_ID = "11111111-1111-1111-1111-111111111111"
RG_ID = "22222222-2222-2222-2222-222222222222"


def mb_client(fetch: FakeFetch) -> MusicBrainz:
    client = Client(user_agent="CapstanLibraryTools/0.1.0 (https://github.com/z1d0v)", min_interval=0, fetch=fetch)
    return MusicBrainz(client=client, mb_base=MB, caa_base=CAA, min_interval=0)


class TagReadTests(unittest.TestCase):
    def test_id3_roundtrip(self):
        with TemporaryDirectory() as raw:
            path = write_tagged(
                Path(raw) / "track.mp3",
                title="Intro",
                artist="Fixture Trio",
                albumartist="Fixture Trio",
                album="First Session",
                artistsort="Fixture Trio",
            )
            tags = read_tags(path)
            self.assertEqual(tags["title"], "Intro")
            self.assertEqual(tags["artist"], "Fixture Trio")
            self.assertEqual(tags["albumartist"], "Fixture Trio")
            self.assertEqual(tags["album"], "First Session")
            self.assertEqual(tags["artistsort"], "Fixture Trio")


class FetchCoversTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.music = make_library(self.root / "Music")
        self.output = self.root / "covers"
        self.fetch = FakeFetch()
        # Search + lookup for the bare album only; the covered album is skipped.
        self.fetch.add(
            f"{MB}/release",
            {
                "releases": [
                    {
                        "id": RELEASE_ID,
                        "title": "Jazz at the Tollhouse",
                        "score": 100,
                        "release-group": {"id": RG_ID},
                    }
                ]
            },
        )
        self.fetch.add(
            f"{MB}/release/{RELEASE_ID}",
            {
                "id": RELEASE_ID,
                "title": "Jazz at the Tollhouse",
                "release-group": {"id": RG_ID},
            },
        )
        self.fetch.add(
            f"{CAA}/release/{RELEASE_ID}/front-1200",
            tiny_jpeg(),
            headers={"content-type": "image/jpeg"},
        )
        self.addCleanup(self.tmp.cleanup)

    def test_writes_cover_outside_source_and_skips_existing(self):
        mb = mb_client(self.fetch)
        results = run(self.music, self.output, mb, size=640)
        statuses = {str(album.relative): status for album, status in results}
        self.assertEqual(statuses["Fixture Trio/First Session"], "has-cover")
        self.assertEqual(statuses["The Fixture Band/Jazz at the Tollhouse"], "wrote")
        dest = self.output / "The Fixture Band" / "Jazz at the Tollhouse" / "cover.jpg"
        self.assertTrue(dest.is_file())
        self.assertTrue(dest.read_bytes().startswith(b"\xff\xd8"))
        # Source tree still has no cover in the bare album.
        bare = self.music / "The Fixture Band" / "Jazz at the Tollhouse"
        self.assertIsNone(next((p for p in bare.iterdir() if p.suffix.lower() in {".jpg", ".png"}), None))
        # Every request carried a User-Agent.
        self.assertTrue(self.fetch.calls)
        for url, headers in self.fetch.calls:
            self.assertIn("CapstanLibraryTools/", headers.get("User-Agent", ""))

    def test_refuses_output_under_source(self):
        mb = mb_client(self.fetch)
        with self.assertRaises(ValueError):
            run(self.music, self.music / "covers-inside", mb)

    def test_cli(self):
        code = main(
            [
                "--music", str(self.music),
                "--output", str(self.output),
                "--interval", "0",
            ],
            mb=mb_client(self.fetch),
        )
        self.assertEqual(code, 0)
        self.assertTrue((self.output / "The Fixture Band" / "Jazz at the Tollhouse" / "cover.jpg").is_file())


class RateLimitTests(unittest.TestCase):
    def test_waits_between_calls(self):
        slept: list[float] = []
        clock = {"t": 0.0}

        def now() -> float:
            return clock["t"]

        def sleep(dt: float) -> None:
            slept.append(dt)
            clock["t"] += dt

        fetch = FakeFetch()
        fetch.add("https://example.test/a", {"ok": True})
        client = Client(
            user_agent="CapstanLibraryTools/0.1.0 (https://github.com/z1d0v)",
            min_interval=1.0,
            fetch=fetch,
            sleeper=sleep,
            clock=now,
        )
        client.get_json("https://example.test/a")
        clock["t"] += 0.2
        client.get_json("https://example.test/a")
        self.assertTrue(slept)
        self.assertGreaterEqual(slept[0], 0.8)


if __name__ == "__main__":
    unittest.main()
