"""Capstan Quiet / Studio audio profile (CPU affinity, IRQ pinning, RT flag).

Inspired by zm2-linux's Quiet mode, adapted for a portable DAP:
- mode='off'  (default): stock scheduling, zero battery overhead.
- mode='auto': engages ONLY while USB-powered (or Direct DC is active),
  automatically disengaging when unplugged so portable battery life is never
  penalized.
- mode='on': always engaged.

When active:
- Writes /run/capstan/audio-quiet so capstan-dsp enters SCHED_FIFO + mlockall.
- Pins SAI3 / SDMA audio IRQs to CPU 3 (best-effort; skipped cleanly if absent).
- Pins capstan-dsp PIDs to CPU 3 and mpd/capstan-stream PIDs to CPU 2.
When inactive:
- Removes /run/capstan/audio-quiet and restores CPU affinity across all cores.
"""
from __future__ import annotations

import os
import re

QUIET_MODES = ("off", "auto", "on")
DEFAULT_STATE_FILE = "/var/lib/capstan/audio_quiet"
DEFAULT_FLAG_FILE = "/run/capstan/audio-quiet"
AUDIO_IRQ_KEYWORDS = ("sai3", "30c30000", "sdma", "30bd0000", "302c0000")
AUDIO_CPU = 3
STREAM_CPU = 2


def parse_audio_irqs(interrupts_text: str) -> list[int]:
    """Return IRQ numbers matching i.MX8MP SAI3 / SDMA audio lines from /proc/interrupts."""
    irqs: list[int] = []
    for line in (interrupts_text or "").splitlines():
        low = line.lower()
        if not any(k in low for k in AUDIO_IRQ_KEYWORDS):
            continue
        m = re.match(r"^\s*(\d+):", line)
        if m:
            irqs.append(int(m.group(1)))
    return sorted(set(irqs))


def _atomic_write_text(path: str, text: str) -> None:
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _find_pids_by_comm(names: set[str], proc_dir: str = "/proc") -> dict[str, list[int]]:
    out: dict[str, list[int]] = {n: [] for n in names}
    try:
        entries = os.listdir(proc_dir)
    except OSError:
        return out
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(proc_dir, entry, "comm"), "r", encoding="utf-8") as f:
                comm = f.read().strip()
        except OSError:
            continue
        if comm in out:
            out[comm].append(int(entry))
    return out


class QuietAudioProfile:
    """Manages Quiet / Studio audio mode with testable sysfs/proc roots."""

    def __init__(
        self,
        *,
        state_file: str = DEFAULT_STATE_FILE,
        flag_file: str = DEFAULT_FLAG_FILE,
        proc_dir: str = "/proc",
        cpu_count: int | None = None,
        set_affinity=None,
    ) -> None:
        self.state_file = state_file
        self.flag_file = flag_file
        self.proc_dir = proc_dir
        self.cpu_count = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
        self._set_affinity = set_affinity or os.sched_setaffinity
        self.active = False

    def load_mode(self) -> str:
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                raw = f.read().strip().lower()
            if raw in QUIET_MODES:
                return raw
        except OSError:
            pass
        return "off"

    def save_mode(self, mode: str) -> str:
        mode = str(mode or "").strip().lower()
        if mode not in QUIET_MODES:
            raise ValueError(f"quiet mode must be one of {', '.join(QUIET_MODES)}")
        _atomic_write_text(self.state_file, mode + "\n")
        return mode

    def should_engage(self, mode: str, *, plugged: bool, direct_dc: bool = False) -> bool:
        if mode == "on":
            return True
        if mode == "auto":
            return bool(plugged or direct_dc)
        return False

    def _pin_irqs(self, target_list: str) -> list[int]:
        pinned: list[int] = []
        intr_path = os.path.join(self.proc_dir, "interrupts")
        try:
            with open(intr_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return pinned
        for irq in parse_audio_irqs(text):
            aff = os.path.join(self.proc_dir, "irq", str(irq), "smp_affinity_list")
            try:
                with open(aff, "w", encoding="utf-8") as f:
                    f.write(target_list + "\n")
                pinned.append(irq)
            except OSError:
                continue
        return pinned

    def _pin_processes(self, active: bool) -> dict[str, list[int]]:
        applied: dict[str, list[int]] = {}
        if self.cpu_count < 4:
            return applied
        all_cpus = set(range(self.cpu_count))
        pids = _find_pids_by_comm({"capstan-dsp", "mpd", "capstan-stream"}, self.proc_dir)
        targets = {
            "capstan-dsp": {AUDIO_CPU} if active else all_cpus,
            "mpd": {STREAM_CPU} if active else all_cpus,
            "capstan-stream": {STREAM_CPU} if active else all_cpus,
        }
        for name, pid_list in pids.items():
            ok_pids: list[int] = []
            for pid in pid_list:
                try:
                    self._set_affinity(pid, targets[name])
                    ok_pids.append(pid)
                except OSError:
                    continue
            if ok_pids:
                applied[name] = ok_pids
        return applied

    def apply(self, *, plugged: bool, direct_dc: bool = False) -> dict:
        mode = self.load_mode()
        want = self.should_engage(mode, plugged=plugged, direct_dc=direct_dc)
        self.active = want
        if want:
            try:
                _atomic_write_text(self.flag_file, "1\n")
            except OSError:
                pass
            irqs = self._pin_irqs(str(AUDIO_CPU)) if self.cpu_count >= 4 else []
            procs = self._pin_processes(True)
        else:
            try:
                os.unlink(self.flag_file)
            except OSError:
                pass
            all_range = f"0-{max(0, self.cpu_count - 1)}"
            irqs = self._pin_irqs(all_range) if self.cpu_count >= 4 else []
            procs = self._pin_processes(False)
        return {
            "mode": mode,
            "active": self.active,
            "irqs": irqs,
            "procs": procs,
        }

    def status(self, *, plugged: bool, direct_dc: bool = False) -> dict:
        mode = self.load_mode()
        return {
            "mode": mode,
            "active": self.should_engage(mode, plugged=plugged, direct_dc=direct_dc),
            "flag_present": os.path.exists(self.flag_file),
        }
