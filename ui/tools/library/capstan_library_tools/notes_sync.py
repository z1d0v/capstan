"""Post-sync step: generate notes for new music and copy them to the player.

Run by ``capstan-sync`` after the music copy when ``notes=on`` is set in
host.conf (or ``--notes`` is passed). Steps:

1. pull the player's ``bios/`` and ``albums/`` (JSON only) into
   ``data_dir`` so entries that already exist on the player, including
   hand-written ones, are known and never regenerated;
2. generate notes for artists and albums that have none (notes.generate);
3. push only new record files (``--ignore-existing``: nothing on the player
   is replaced), then the merged ``index.json`` files, keeping a dated
   backup of each index on the player.

In a dry run the pull goes into a temporary copy of ``data_dir`` and nothing
is written to ``data_dir`` or to the player.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable

from .config import Settings
from .notes import INDEX, format_report, generate, load_index, merge_index
from .notes_state import STATE_NAME
from .util import atomic_write_json, check_ssh_host, check_ssh_user, expand, safe_target_dir

Runner = Callable[[list[str]], tuple[int, str, str]]
TRUTHY = {"1", "on", "yes", "true", "auto"}


def notes_enabled(settings: Settings, flag: bool | None) -> bool:
    if flag is not None:
        return flag
    return str(settings.notes or "").strip().lower() in TRUTHY


def player_notes_dir(settings: Settings) -> str:
    """rsync address of the player directory that holds bios/ and albums/."""
    target = safe_target_dir(settings.notes_target or "~/.local/share/capstan-player")
    if not settings.host:
        return str(expand(target)).rstrip("/") + "/"
    user = check_ssh_user(settings.user)
    host = check_ssh_host(settings.host)
    # A leading ~/ becomes a path relative to the remote home, which rsync
    # resolves without a shell.
    path = target[2:] if target.startswith("~/") else target
    return f"{user}@{host}:{path.rstrip('/')}/"


def _base(rsync_bin: str, ssh: list[str] | None) -> list[str]:
    cmd = [rsync_bin, "-a", "--protect-args", "--itemize-changes"]
    if ssh:
        cmd += ["--rsh", " ".join(ssh)]
    return cmd


JSON_ONLY = ["--include=bios/", "--include=albums/", "--include=bios/*.json", "--include=albums/*.json", "--exclude=*"]


def pull_command(settings: Settings, rsync_bin: str, ssh: list[str] | None, dest: Path) -> list[str]:
    return _base(rsync_bin, ssh) + JSON_ONLY + ["--", player_notes_dir(settings), str(dest).rstrip("/") + "/"]


def push_commands(settings: Settings, rsync_bin: str, ssh: list[str] | None, src: Path, stamp: str) -> list[list[str]]:
    remote = player_notes_dir(settings)
    local = str(src).rstrip("/") + "/"
    records = _base(rsync_bin, ssh) + ["--ignore-existing", f"--exclude={INDEX}", f"--exclude={STATE_NAME}"] + JSON_ONLY + ["--", local, remote]
    index = _base(rsync_bin, ssh) + [
        "--backup", f"--suffix=.bak-{stamp}",
        "--include=bios/", "--include=albums/", f"--include=bios/{INDEX}", f"--include=albums/{INDEX}", "--exclude=*",
        "--", local, remote,
    ]
    return [records, index]


def reindex_from_state(data_dir: Path) -> int:
    """Re-add index keys for files this tool wrote, after a pull replaced index.json."""
    path = data_dir / STATE_NAME
    if not path.is_file():
        return 0
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    added = 0
    for kind in ("bios", "albums"):
        directory = data_dir / kind
        index = load_index(directory)
        before = dict(index)
        for rec in (state.get(kind) or {}).values():
            slug = rec.get("slug")
            if rec.get("status") == "wrote" and slug and (directory / f"{slug}.json").is_file():
                index = merge_index(index, list(rec.get("keys") or []), slug)
        if index != before:
            atomic_write_json(directory / INDEX, dict(sorted(index.items())))
            added += len(index) - len(before)
    return added


def run_notes_step(
    settings: Settings,
    *,
    dry_run: bool,
    runner: Runner,
    rsync_bin: str,
    ssh: list[str] | None,
    gen: Callable[..., object] = generate,
) -> list[str]:
    if not settings.data_dir:
        raise ValueError("notes: data_dir is required (config data_dir=) to hold generated notes")
    data_dir = expand(settings.data_dir)
    out: list[str] = ["notes:"]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp: tempfile.TemporaryDirectory | None = None
    work = data_dir
    if dry_run:
        tmp = tempfile.TemporaryDirectory(prefix="capstan-notes-")
        work = Path(tmp.name)
        for name in ("bios", "albums"):
            if (data_dir / name).is_dir():
                shutil.copytree(data_dir / name, work / name)
        if (data_dir / STATE_NAME).is_file():
            shutil.copy2(data_dir / STATE_NAME, work / STATE_NAME)
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
    try:
        code, _, err = runner(pull_command(settings, rsync_bin, ssh, work))
        if code == 0:
            out.append(f"  read existing notes from the player ({player_notes_dir(settings)})")
        else:
            out.append(f"  could not read the player's notes (rsync {code}: {err.strip()[:200]}); "
                       "existing entries are taken from data_dir only")
        if not dry_run:
            reindex_from_state(work)
        report = gen(replace(settings, data_dir=str(work)), dry_run=dry_run)
        out += ["  " + line for line in format_report(report, show=dry_run).rstrip("\n").splitlines()]
        wrote = [x for x in report.log if " wrote:" in x]
        if dry_run:
            out.append("  dry run: nothing written to data_dir or the player")
        elif wrote:
            for cmd in push_commands(settings, rsync_bin, ssh, work, stamp):
                code, _, err = runner(cmd)
                if code != 0:
                    out.append(f"  copying notes to the player failed (rsync {code}: {err.strip()[:200]}); "
                               "they stay in data_dir and are copied on the next sync")
                    break
            else:
                out.append(f"  copied {len(wrote)} new file(s) to the player; index.json backups end in .bak-{stamp}")
                out.append("  the player shows them after its UI reloads the notes index")
        else:
            out.append("  nothing new to copy")
    finally:
        if tmp is not None:
            tmp.cleanup()
    return out
