"""Mirror a music folder to the player with rsync. Dry-run by default.

The destination is always a single, validated target directory. rsync is
invoked so it can only write under that directory. --delete is off unless
it is passed explicitly. Source audio is never modified. Optional --replaygain writes `.capstan-replaygain` sidecars on the destination from a replaygain.json catalog; audio files are not tagged.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable, Sequence

from .config import Settings, fill_from_args, load
from .replaygain import (
    CATALOG_NAME,
    SIDECAR_NAME,
    catalog_to_json,
    load_catalog,
    resolve_catalog_path,
    sidecars_from_catalog,
    write_sidecars,
)
from .notes_sync import notes_enabled, run_notes_step
from .util import check_ssh_host, check_ssh_user, expand, safe_target_dir


# Mac metadata that should not be copied onto the player. "Icon\r" is the
# two-word resource-fork name Finder writes (Icon + carriage return).
DEFAULT_EXCLUDES = (
    ".DS_Store",
    "._*",
    ".Spotlight-V100",
    ".Trashes",
    ".fseventsd",
    "Icon\r",
)

# Keep destination ReplayGain sidecars when --delete is on: they are not
# in the music source, and must not be treated as leftover junk.
PROTECT_FILTERS = (SIDECAR_NAME, CATALOG_NAME)

# Itemized change first-character meanings we summarise.
# https://download.samba.org/pub/rsync/rsync.1#itemized
_NEW_FILE_PREFIXES = (">f+++++++++", "cfts", "cL")


@dataclass
class SyncPlan:
    command: list[str]
    destination: str
    dry_run: bool
    delete: bool
    local: bool
    default_excludes: bool = True


@dataclass
class SyncResult:
    plan: SyncPlan
    code: int
    stdout: str
    stderr: str
    files: list[str] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    bytes_hint: str = ""
    sidecars: list[str] = field(default_factory=list)
    replaygain: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0


def build_ssh(settings: Settings) -> list[str] | None:
    """Return the ssh argv used with rsync --rsh, or None for a local copy."""
    if not settings.host:
        return None
    host = check_ssh_host(settings.host)
    cmd = ["ssh"]
    if settings.port:
        port = str(settings.port).strip()
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            raise ValueError(f"invalid ssh port: {settings.port!r}")
        cmd += ["-p", port]
    if settings.identity:
        identity = str(expand(settings.identity))
        if not Path(identity).is_file():
            raise ValueError(f"ssh identity not found: {identity}")
        cmd += ["-i", identity, "-o", "IdentitiesOnly=yes"]
    if settings.known_hosts:
        known = str(expand(settings.known_hosts))
        cmd += ["-o", f"UserKnownHostsFile={known}", "-o", "StrictHostKeyChecking=yes"]
    cmd += ["-o", "BatchMode=yes"]
    # host is validated; included so rsync's -e string is complete? No: rsync
    # appends user@host itself. Do not add the host here.
    _ = host
    return cmd


def remote_destination(settings: Settings) -> str:
    target = safe_target_dir(settings.target)
    if not settings.host:
        # Local destination: still a validated directory, never the root.
        if target.startswith("~"):
            return str(expand(target))
        if target.startswith("/"):
            return target
        return str(expand(target))
    user = check_ssh_user(settings.user)
    host = check_ssh_host(settings.host)
    # rsync remote dest. The path has already been checked for `..` and root.
    return f"{user}@{host}:{target.rstrip('/')}/"


def build_command(
    settings: Settings,
    *,
    dry_run: bool = True,
    delete: bool = False,
    default_excludes: bool = True,
    rsync_bin: str = "rsync",
) -> SyncPlan:
    if not settings.music:
        raise ValueError("music folder is required (--music or config music=)")
    source = expand(settings.music)
    if not source.is_dir():
        raise FileNotFoundError(f"music folder not found: {source}")
    if not settings.target:
        raise ValueError("target directory is required (--target or config target=)")
    if settings.host and not settings.user:
        raise ValueError("ssh user is required when --host is set")

    dest = remote_destination(settings)
    local = not bool(settings.host)

    cmd = [
        rsync_bin,
        "-a",
        "--human-readable",
        "--itemize-changes",
        "--protect-args",
        "--info=stats1",
    ]
    if dry_run:
        cmd.append("--dry-run")
    if delete:
        # --delete only affects files under the destination directory rsync
        # was given. Still off unless the caller asked for it.
        cmd.append("--delete")
    if default_excludes:
        for pattern in DEFAULT_EXCLUDES:
            cmd.append(f"--exclude={pattern}")
    # Always protect dest-only ReplayGain files from --delete, even when
    # this run is not writing sidecars.
    for name in PROTECT_FILTERS:
        cmd.append(f"--filter=P {name}")

    ssh = build_ssh(settings)
    if ssh:
        # One --rsh argument; paths are already validated and quoted by
        # passing a single list element (no shell).
        cmd += ["--rsh", " ".join(_rsh_join(ssh))]

    # Trailing slash on the source copies the *contents* into the target
    # directory, which is the documented destination and nothing else.
    src = str(source)
    if not src.endswith(os.sep):
        src += os.sep
    if not dest.endswith("/") and ":" in dest:
        dest = dest + "/"
    elif local and not dest.endswith(os.sep):
        dest = dest + os.sep
    cmd += ["--", src, dest]
    return SyncPlan(command=cmd, destination=dest, dry_run=dry_run, delete=delete, local=local, default_excludes=default_excludes)


def _rsh_join(ssh: list[str]) -> list[str]:
    """Join ssh argv into tokens that rsync's --rsh can parse.

    Identity and known_hosts paths are not quoted with a shell because
    rsync splits --rsh on spaces. Paths with spaces are rejected.
    """
    for token in ssh:
        if any(c.isspace() for c in token):
            raise ValueError(f"ssh option contains whitespace, which rsync --rsh cannot take: {token!r}")
    return ssh


def parse_output(stdout: str) -> tuple[list[str], list[str], list[str], str]:
    """Split rsync itemized output into created / updated / deleted plus a bytes hint."""
    created: list[str] = []
    updated: list[str] = []
    deleted: list[str] = []
    bytes_hint = ""
    for line in stdout.splitlines():
        raw = line.rstrip()
        if " total size is " in raw.lower() or raw.lower().startswith("total size"):
            bytes_hint = raw.strip()
            continue
        if not raw:
            continue
        # itemized: YXcstpogtina filename
        if len(raw) > 12 and raw[1] in "fLdD" and raw[0] in "<>ch.*":
            code, _, name = raw.partition(" ")
            name = name.strip()
            if not name or name == "./":
                continue
            if code.startswith("*deleting"):
                deleted.append(name)
            elif "+++++++++" in code:
                created.append(name)
            else:
                updated.append(name)
            continue
        if raw.startswith("*deleting"):
            deleted.append(raw[len("*deleting"):].strip())
    return created, updated, deleted, bytes_hint


def run_plan(
    plan: SyncPlan,
    *,
    runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
) -> SyncResult:
    runner = runner or _run
    code, out, err = runner(plan.command)
    created, updated, deleted, bytes_hint = parse_output(out)
    return SyncResult(
        plan=plan,
        code=code,
        stdout=out,
        stderr=err,
        files=updated,
        created=created,
        deleted=deleted,
        bytes_hint=bytes_hint,
    )


def _run(command: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(command, check=False, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def format_summary(result: SyncResult) -> str:
    mode = "dry-run" if result.plan.dry_run else "apply"
    delete = "delete on" if result.plan.delete else "delete off"
    lines = [
        f"capstan-sync ({mode}, {delete})",
        f"destination: {result.plan.destination}",
        f"created: {len(result.created)}",
        f"updated: {len(result.files)}",
        f"deleted: {len(result.deleted)}",
    ]
    if result.bytes_hint:
        lines.append(result.bytes_hint)
    # Show a short file list; never truncate a name with an ellipsis.
    preview = result.created + result.files + [f"delete {n}" for n in result.deleted]
    if preview:
        shown = preview[:20]
        lines.append("changes:")
        lines.extend(f"  {name}" for name in shown)
        rest = len(preview) - len(shown)
        if rest > 0:
            lines.append(f"  and {rest} more")
    if result.replaygain:
        label = "replaygain sidecars (dry-run):" if result.plan.dry_run else "replaygain sidecars:"
        if result.sidecars:
            lines.append(label)
            shown = result.sidecars[:20]
            lines.extend(f"  {name}" for name in shown)
            rest = len(result.sidecars) - len(shown)
            if rest > 0:
                lines.append(f"  and {rest} more")
        else:
            lines.append("replaygain sidecars: none")
    if result.code != 0:
        lines.append(f"rsync exited {result.code}")
        if result.stderr.strip():
            lines.append(result.stderr.strip())
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="capstan-sync",
        description="mirror a local music folder to the player with rsync (dry-run by default)",
    )
    p.add_argument("--config", help="config file (key=value). default: ~/.config/capstan-player/host.conf")
    p.add_argument("--music", help="local music folder to copy from (read-only)")
    p.add_argument("--host", help="ssh host of the player (omit for a local copy)")
    p.add_argument("--user", help="ssh user")
    p.add_argument("--identity", help="ssh private key")
    p.add_argument("--known-hosts", dest="known_hosts", help="ssh known_hosts file")
    p.add_argument("--port", help="ssh port")
    p.add_argument("--target", help="destination directory on the player (or locally)")
    p.add_argument("--apply", action="store_true", help="actually copy; without this flag the run is a dry-run")
    p.add_argument("--dry-run", action="store_true", help="show what would be copied (default)")
    p.add_argument("--delete", action="store_true", help="also delete files at the destination that are not in the source")
    p.add_argument("--rsync", dest="rsync_bin", default="", help="path to rsync (default: rsync on PATH)")
    p.add_argument(
        "--no-default-excludes",
        action="store_true",
        help="do not skip Mac metadata (.DS_Store, ._* , .Spotlight-V100, .Trashes, .fseventsd, Icon\\r)",
    )
    p.add_argument(
        "--notes",
        dest="notes_flag",
        action="store_const",
        const=True,
        default=None,
        help="after the copy, generate missing artist bios and album notes and copy them to the player "
             "(default: config notes=on); see the README section on notes",
    )
    p.add_argument("--no-notes", dest="notes_flag", action="store_const", const=False, help="skip the notes step")
    p.add_argument(
        "--replaygain",
        action="store_true",
        help=(
            "write .capstan-replaygain sidecars into destination album folders "
            "from a replaygain.json catalog (never modifies audio files)"
        ),
    )
    p.add_argument(
        "--replaygain-json",
        dest="replaygain_json",
        default="",
        help=(
            "replaygain.json catalog (default: $CAPSTAN_REPLAYGAIN, or "
            "data_dir/replaygain.json, or ~/.local/share/capstan-player/replaygain.json)"
        ),
    )
    return p


def planned_sidecars(tracks) -> list[str]:
    names = list(sidecars_from_catalog(tracks))
    names.append(CATALOG_NAME)
    return names


def apply_replaygain_sidecars(
    plan: SyncPlan,
    tracks,
    *,
    catalog_meta: dict | None = None,
) -> list[str]:
    """Write sidecars on a local destination. Remote dest uses a staging rsync."""
    payload = catalog_to_json(tracks, **(catalog_meta or {}))
    if plan.local:
        dest = plan.destination
        return write_sidecars(dest, tracks, write_catalog=payload)

    # Remote: stage the sidecar tree and rsync it to the same destination
    # so we never write tags or sidecars on the source, and never shell out
    # a free-form remote command.
    import tempfile

    with tempfile.TemporaryDirectory(prefix="capstan-rg-") as raw:
        stage = Path(raw)
        written = write_sidecars(stage, tracks, write_catalog=payload)
        dest = plan.destination
        src = str(stage) + os.sep
        cmd = [
            plan.command[0] if plan.command else (shutil.which("rsync") or "rsync"),
            "-a",
            "--protect-args",
        ]
        # Reuse --rsh from the music plan when present.
        if "--rsh" in plan.command:
            i = plan.command.index("--rsh")
            cmd += ["--rsh", plan.command[i + 1]]
        for name in PROTECT_FILTERS:
            cmd.append(f"--filter=P {name}")
        cmd += ["--", src, dest]
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            err = proc.stderr.strip() or f"rsync exited {proc.returncode}"
            raise RuntimeError(f"failed to copy ReplayGain sidecars: {err}")
        return written


def main(argv: Sequence[str] | None = None, *, runner=None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    overrides = fill_from_args(args)
    settings = load(args.config, overrides)
    rsync_bin = args.rsync_bin or shutil.which("rsync") or "rsync"
    dry_run = not args.apply
    try:
        plan = build_command(settings, dry_run=dry_run, delete=args.delete, default_excludes=not args.no_default_excludes, rsync_bin=rsync_bin)
        result = run_plan(plan, runner=runner)
        if args.replaygain:
            catalog = resolve_catalog_path(
                getattr(args, "replaygain_json", None) or settings.replaygain_json,
                settings.data_dir,
                must_exist=True,
            )
            tracks = load_catalog(catalog)
            result.replaygain = True
            result.sidecars = planned_sidecars(tracks)
            if not dry_run and result.ok:
                result.sidecars = apply_replaygain_sidecars(plan, tracks)
    except (ValueError, FileNotFoundError, RuntimeError, json.JSONDecodeError, OSError) as exc:
        sys.stderr.write(f"capstan-sync: {exc}\n")
        return 2
    sys.stdout.write(format_summary(result))
    if result.ok and notes_enabled(settings, args.notes_flag):
        try:
            lines = run_notes_step(
                settings,
                dry_run=dry_run,
                runner=runner or _run,
                rsync_bin=rsync_bin,
                ssh=build_ssh(settings),
            )
        except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
            lines = [f"notes: skipped ({exc})"]
        sys.stdout.write("\n".join(lines) + "\n")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
