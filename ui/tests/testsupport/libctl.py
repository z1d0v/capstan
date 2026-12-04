"""A fake library index and API for the library/EQ controller tests, plus pixel probes."""
from __future__ import annotations

from pathlib import Path

from capstan_library.index import LibraryIndex

MUSIC = "/music"


def make_index(tmp: Path) -> LibraryIndex:
    idx = LibraryIndex(db_path=str(tmp / "lib.db"), stats_path=str(tmp / "stats.json"), art_cache=str(tmp / "art"))
    c = idx.conn
    data = {
        ("Mirel Davanzo", "Kiln Of Blue"): [("So Warm", "flac"), ("Freddo Freewheeler", "flac"), ("Blue in Grey", "flac")],
        ("Tessa Chalmers", "Gentlest Hits"): [("Fast Cab", "m4a"), ("Baby Can I Call You", "flac")],
        ("Ira Quenby", "Blue & Wistful"): [("Blue & Wistful", "flac")],
    }
    for (artist, album), tracks in data.items():
        c.execute("INSERT OR IGNORE INTO artists(name) VALUES (?)", (artist,))
        aid = c.execute("SELECT id FROM artists WHERE name=?", (artist,)).fetchone()[0]
        c.execute("INSERT INTO albums(artist_id, album_artist, title, year, path, art_hash, track_count) VALUES (?,?,?,?,?,?,?)",
                  (aid, artist, album, "", f"{MUSIC}/{artist}/{album}", None, len(tracks)))
        alid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        for n, (title, ext) in enumerate(tracks, 1):
            c.execute("INSERT INTO tracks(path, title, artist, album, albumartist, artist_id, album_id, track_no, disc_no, duration)"
                      " VALUES (?,?,?,?,?,?,?,?,1,?)",
                      (f"{MUSIC}/{artist}/{album}/{n:02d} - {title}.{ext}", title, artist, album, artist, aid, alid, n, 200 + n))
    # plays keyed by MPD URI, as the service records them
    c.execute("INSERT INTO plays(path, play_count, last_played) VALUES (?,?,0)", ("Mirel Davanzo/Kiln Of Blue/03 - Blue in Grey.flac", 7))
    c.commit()
    return idx


class FakeClient:
    def __init__(self, lists=None):
        self.sent: list[tuple] = []
        self.lists = lists or {}

    def command(self, *parts):
        self.sent.append(parts)
        if parts[0] == "listplaylist":
            return [f"file: {f}" for f in self.lists.get(parts[1], [])]
        return []

    def command_blocks(self, *parts, start_key="file"):
        if parts[0] == "listplaylists":
            return [{"playlist": n} for n in self.lists]
        if parts[0] == "listplaylistinfo":
            return [{"file": f, "title": Path(f).stem, "artist": f.split("/")[0], "album": f.split("/")[1]}
                    for f in self.lists[parts[1]]]
        return []


class FakeApi:
    def __init__(self):
        self.calls: list[tuple] = []

    def library_albums(self):
        return {"sort": "artist", "albums": [{"artist": "Mirel Davanzo", "title": "Kiln Of Blue", "letter": "M", "art": ""}]}

    def library_artists(self):
        return {"artists": [{"name": "Mirel Davanzo", "letter": "M", "albums": [{"artist": "Mirel Davanzo", "title": "Kiln Of Blue", "art": ""}]}]}

    def playlists(self):
        return [{"name": "Favorites", "count": 1, "arts": [], "favorites": True}]

    def album(self, artist, title):
        self.calls.append(("album", artist, title))
        return {"artist": artist, "title": title, "art": "", "notes": {},
                "tracks_list": [{"title": "So Warm", "file": "a.flac", "path": "/m/a.flac", "playable": True, "duration_s": 1},
                                {"title": "Fast Cab", "file": "b.m4a", "path": "/m/b.m4a", "playable": False, "duration_s": 1}]}

    def artist(self, name):
        self.calls.append(("artist", name))
        return {"name": name, "bio": {}, "albums": [{"artist": name, "title": "Kiln Of Blue", "art": ""}],
                "top": [{"title": "So Warm", "album": "Kiln Of Blue", "path": "/m/a.flac", "playable": True, "duration_s": 1}]}

    def playlist(self, name):
        return {"name": name, "count": 1, "arts": [], "tracks": [{"title": "So Warm", "artist": "Mirel Davanzo",
                                                                    "album": "Kiln Of Blue", "playable": True}]}

    def play_album(self, *a):
        self.calls.append(("play_album",) + a)
        return "ok"

    def play_playlist(self, *a):
        self.calls.append(("play_playlist",) + a)
        return "ok"

    def play_pause(self):
        self.calls.append(("play_pause",))


def draw(st):
    import cairo
    from capstan_player_ui.render import draw_screen

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    draw_screen(cairo.Context(surf), st)


def center(st, rid):
    for r, (x, y, w, h) in st.lib.hits:
        if r == rid:
            return x + w / 2, y + h / 2
    raise AssertionError(f"no hit {rid}: {[h[0] for h in st.lib.hits]}")
