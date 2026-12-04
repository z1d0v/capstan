"""Load host-tool settings from flags, environment, or a config file.

Nothing here hard-codes a host, user, or path. Defaults are only the
safe ones: dry-run, no delete, and the documented User-Agent template.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Iterable

from . import USER_AGENT
from .util import expand

# XDG-style default location, used only if the file exists.
DEFAULT_CONFIG_NAME = "host.conf"


def default_config_path() -> Path:
    override = os.environ.get("CAPSTAN_HOST_CONF") or os.environ.get("CAPSTAN_SYNC_CONF")
    if override:
        return expand(override)
    return expand("~/.config/capstan-player/host.conf")


# Config keys and the environment variables that override them (last wins
# among file then env; flags win after that).
ENV_MAP = {
    "host": ("CAPSTAN_SYNC_HOST",),
    "user": ("CAPSTAN_SYNC_USER",),
    "identity": ("CAPSTAN_SYNC_IDENTITY",),
    "known_hosts": ("CAPSTAN_SYNC_KNOWN_HOSTS",),
    "port": ("CAPSTAN_SYNC_PORT",),
    "target": ("CAPSTAN_SYNC_TARGET",),
    "music": ("CAPSTAN_MUSIC", "CAPSTAN_SYNC_MUSIC"),
    "user_agent": ("CAPSTAN_USER_AGENT",),
    "covers_dir": ("CAPSTAN_COVERS_DIR",),
    "data_dir": ("CAPSTAN_DATA_DIR",),
    "replaygain_json": ("CAPSTAN_REPLAYGAIN",),
    "mb_base": ("CAPSTAN_MB_BASE",),
    "caa_base": ("CAPSTAN_CAA_BASE",),
    # Notes generator (capstan-fetch-notes, and capstan-sync --notes).
    "notes": ("CAPSTAN_NOTES",),
    "notes_sources": ("CAPSTAN_NOTES_SOURCES",),
    "notes_review_sites": ("CAPSTAN_NOTES_REVIEW_SITES",),
    "notes_language": ("CAPSTAN_NOTES_LANGUAGE",),
    "notes_retry_days": ("CAPSTAN_NOTES_RETRY_DAYS",),
    "notes_cache_dir": ("CAPSTAN_NOTES_CACHE_DIR",),
    "notes_cache_days": ("CAPSTAN_NOTES_CACHE_DAYS",),
    "notes_target": ("CAPSTAN_NOTES_TARGET",),
    "discogs_token_file": ("CAPSTAN_DISCOGS_TOKEN_FILE",),
}


@dataclass
class Settings:
    host: str = ""
    user: str = ""
    identity: str = ""
    known_hosts: str = ""
    port: str = ""
    target: str = ""
    music: str = ""
    user_agent: str = USER_AGENT
    covers_dir: str = ""
    data_dir: str = ""
    replaygain_json: str = ""
    mb_base: str = "https://musicbrainz.org/ws/2"
    caa_base: str = "https://coverartarchive.org"
    # Notes generator. Defaults: off in capstan-sync until notes=on.
    # Prose is always the extractive writer (sourced sentences, fact-checked).
    notes: str = ""
    notes_sources: str = ""
    notes_review_sites: str = ""
    notes_language: str = "en"
    notes_retry_days: str = "7"
    notes_cache_dir: str = ""
    notes_cache_days: str = "30"
    notes_target: str = "~/.local/share/capstan-player"
    discogs_token_file: str = ""
    # Missing keys stay at these defaults; user_agent falls back to USER_AGENT.


def parse_conf(text: str) -> dict[str, str]:
    """Parse a simple key=value file. Lines starting with # are comments."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"invalid config line (expected key=value): {raw}")
        key, _, value = line.partition("=")
        key = key.strip().lower().replace("-", "_")
        out[key] = value.strip()
    return out


def load_file(path: str | os.PathLike | None = None) -> dict[str, str]:
    p = expand(path) if path else default_config_path()
    if not p.is_file():
        return {}
    return parse_conf(p.read_text(encoding="utf-8"))


def from_env() -> dict[str, str]:
    out: dict[str, str] = {}
    for key, names in ENV_MAP.items():
        for name in names:
            val = os.environ.get(name)
            if val:
                out[key] = val
                break
    return out


def load(path: str | os.PathLike | None = None, overrides: dict[str, Any] | None = None) -> Settings:
    """Merge config file, environment, then explicit overrides (flags).

    Empty override values are ignored so argparse defaults do not wipe a
    file or env setting.
    """
    data: dict[str, Any] = {}
    data.update(load_file(path))
    data.update(from_env())
    if overrides:
        for k, v in overrides.items():
            if v is None:
                continue
            if isinstance(v, str) and v == "":
                continue
            data[k] = v
    allowed = {f.name for f in fields(Settings)}
    kwargs = {k: v for k, v in data.items() if k in allowed}
    settings = Settings(**kwargs)
    if not (settings.user_agent or "").strip():
        settings.user_agent = USER_AGENT
    return settings


def fill_from_args(args: Any, keys: Iterable[str] | None = None) -> dict[str, Any]:
    """Pick flag values off an argparse namespace."""
    wanted = set(keys) if keys is not None else {f.name for f in fields(Settings)}
    out: dict[str, Any] = {}
    for key in wanted:
        if hasattr(args, key):
            out[key] = getattr(args, key)
    if hasattr(args, "config") and not out.get("config"):
        pass
    return out
