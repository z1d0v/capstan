"""A sample now-playing payload for the home widgets."""
from __future__ import annotations

SAMPLE = {
    "version": 1,
    "ok": True,
    "error": None,
    "generated_at": 1731600000,
    "tracks": 451,
    "albums": 32,
    "artists": 28,
    "bytes": 35_000_000_000,
    "hours": 42.5,
    "size": "33G",
    "length": "42h 30m",
    "duration_s": 153000,
    "format": {"FLAC": {"tracks": 400, "pct_tracks": 88.7, "bytes": 1, "pct_bytes": 90.0}},
    "quality": {
        "hires": {"tracks": 200, "pct_tracks": 44.3, "bytes": 1, "pct_bytes": 50.0},
        "cd": {"tracks": 200, "pct_tracks": 44.3, "bytes": 1, "pct_bytes": 40.0},
        "lossy": {"tracks": 51, "pct_tracks": 11.3, "bytes": 1, "pct_bytes": 10.0},
        "dsd": {"tracks": 0, "pct_tracks": 0.0, "bytes": 0, "pct_bytes": 0.0},
        "unknown": {"tracks": 0, "pct_tracks": 0.0, "bytes": 0, "pct_bytes": 0.0},
    },
    "quality_tiers": [
        {"label": "96k/24", "tracks": 200, "pct_tracks": 44.3},
        {"label": "44k/16", "tracks": 200, "pct_tracks": 44.3},
        {"label": "lossy", "tracks": 51, "pct_tracks": 11.3},
    ],
    "quality_tile": [
        {"label": "96k/24", "tracks": 200, "pct_tracks": 44.3},
        {"label": "44k/16", "tracks": 200, "pct_tracks": 44.3},
        {"label": "lossy", "tracks": 51, "pct_tracks": 11.3},
    ],
    "hires": {"tracks": 200, "pct_tracks": 44.3},
    "top_artists": [{"name": "Mirel Davanzo", "albums": 1, "tracks": 5}],
    "recently_added": [{"artist": "Mirel Davanzo", "album": "Kiln of Blue", "added_at": 1731600000, "path": "/tmp", "art_hash": None, "tracks": 5}],
}
