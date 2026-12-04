"""Temporary music trees, ID3 fixtures, fake rsync, and fake HTTP."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def synchsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def id3_payload(text: str) -> bytes:
    # ID3v2.3 Latin-1 / UTF-8 via encoding 3 is v2.4; use encoding 0 latin-1
    # for v2.3, but our fixtures are ASCII so encoding 0 is fine. Use 3 and
    # write a v2.4 tag so non-ASCII tests can use UTF-8 if needed.
    return b"\x03" + text.encode("utf-8") + b"\x00"


_ID3_FRAMES = {
    "title": "TIT2",
    "artist": "TPE1",
    "album": "TALB",
    "albumartist": "TPE2",
    "artistsort": "TSOP",
    "albumartistsort": "TSO2",
    "albumsort": "TSOA",
    "titlesort": "TSOT",
    "tracknumber": "TRCK",
}


def id3_bytes(**tags: str) -> bytes:
    frames = b""
    for key, value in tags.items():
        fid = _ID3_FRAMES[key].encode("ascii")
        payload = id3_payload(value)
        # ID3v2.4 synchsafe frame size
        frames += fid + synchsafe(len(payload)) + b"\x00\x00" + payload
    header = b"ID3\x04\x00\x00" + synchsafe(len(frames))
    return header + frames + b"\x00\x00"


def write_tagged(path: Path, **tags: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(id3_bytes(**tags) + b"\x00" * 16)
    return path


def make_library(root: Path) -> Path:
    """A small invented library: one album with a cover, one without, mixed tags."""
    # Album with a folder cover and complete tags
    covered = root / "Fixture Trio" / "First Session"
    write_tagged(
        covered / "01-intro.mp3",
        title="Intro",
        artist="Fixture Trio",
        albumartist="Fixture Trio",
        album="First Session",
        tracknumber="1",
    )
    write_tagged(
        covered / "02-outro.mp3",
        title="Outro",
        artist="Fixture Trio",
        albumartist="Fixture Trio",
        album="First Session",
        tracknumber="2",
    )
    (covered / "cover.jpg").write_bytes(tiny_jpeg())

    # Album missing cover, albumartist, and sort tags
    bare = root / "The Fixture Band" / "Jazz at the Tollhouse"
    write_tagged(
        bare / "01-live.mp3",
        title="Live Take",
        artist="The Fixture Band",
        album="Jazz at the Tollhouse",
        tracknumber="1",
    )
    write_tagged(
        bare / "02-reprise.mp3",
        title="Reprise",
        artist="Fixture Band",  # spelling variant
        album="Jazz at the Tollhouse",
        tracknumber="2",
    )
    return root


def tiny_jpeg() -> bytes:
    """A 2x2 JPEG generated without going through a network."""
    try:
        from PIL import Image
        import io

        im = Image.new("RGB", (2, 2), (200, 40, 40))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=80)
        return buf.getvalue()
    except Exception:
        # Minimal JPEG SOI/EOI so sniffers accept it; not a full image.
        return (
            b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            b"\xff\xdb\x00C\x00" + (b"\x08" * 64)
            + b"\xff\xd9"
        )


def write_fake_rsync(directory: Path, *, extra_stdout: str | None = None) -> Path:
    """Install a fake rsync that records argv and prints itemized output."""
    log = directory / "rsync-argv.json"
    script = directory / "fake-rsync"
    stdout = extra_stdout or (
        ">f+++++++++ The Fixture Band/Jazz at the Tollhouse/01-live.mp3\n"
        ">f+++++++++ The Fixture Band/Jazz at the Tollhouse/02-reprise.mp3\n"
        "total size is 1,024\n"
    )
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"log = {str(log)!r}\n"
        "with open(log, 'w', encoding='utf-8') as fh:\n"
        "    json.dump(sys.argv[1:], fh)\n"
        f"sys.stdout.write({stdout!r})\n"
        "sys.exit(0)\n"
    )
    script.chmod(0o755)
    return script


def read_rsync_argv(directory: Path) -> list[str]:
    log = directory / "rsync-argv.json"
    if not log.is_file():
        return []
    return json.loads(log.read_text(encoding="utf-8"))


class FakeFetch:
    """URL-map fetch function for capstan_library_tools.http.Client."""

    def __init__(self, routes: dict[str, Any] | None = None):
        self.routes = routes or {}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def add(self, url: str, body: Any, status: int = 200, headers: dict[str, str] | None = None) -> None:
        if isinstance(body, (dict, list)):
            raw = json.dumps(body).encode("utf-8")
            hdrs = {"content-type": "application/json"}
        elif isinstance(body, str):
            raw = body.encode("utf-8")
            hdrs = {"content-type": "text/plain"}
        else:
            raw = body
            hdrs = {"content-type": "application/octet-stream"}
        if headers:
            hdrs.update(headers)
        self.routes[url] = (status, hdrs, raw)

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, dict[str, str], bytes]:
        self.calls.append((url, dict(headers)))
        if url in self.routes:
            return self.routes[url]
        # prefix match, longest first
        for key in sorted(self.routes, key=len, reverse=True):
            if url.startswith(key):
                return self.routes[key]
        return 404, {"content-type": "text/plain"}, b"not found"
