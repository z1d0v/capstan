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
- Pins capstan-dsp PIDs to CPU 3 and mpd PIDs to CPU 2.
- Holds cpufreq scaling_max_freq at 1.2 GHz to prevent DVFS/PMIC voltage hops.
When inactive:
- Removes /run/capstan/audio-quiet, restores CPU affinity across all cores,
  and restores scaling_max_freq to cpuinfo_max_freq.
"""
from __future__ import annotations

import os
import re

QUIET_MODES = ("off", "auto", "on")
DEFAULT_STATE_FILE = "/var/lib/capstan/audio_quiet"
DEFAULT_FLAG_FILE = "/run/capstan/audio-quiet"
DEFAULT_CPUFREQ_DIR = "/sys/devices/system/cpu/cpufreq/policy0"
STEADY_CPU_KHZ = 1200000
AUDIO_IRQ_KEYWORDS = (
    "sai3", "30c30000", "audio-controller",
    "sdma", "30e10000", "30bd0000", "302c0000",
)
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
        cpufreq_dir: str = DEFAULT_CPUFREQ_DIR,
        steady_khz: int = STEADY_CPU_KHZ,
        cpu_count: int | None = None,
        set_affinity=None,
    ) -> None:
        self.state_file = state_file
        self.flag_file = flag_file
        self.proc_dir = proc_dir
        self.cpufreq_dir = cpufreq_dir
        self.steady_khz = int(steady_khz)
        self.cpu_count = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
        self._set_affinity = set_affinity or os.sched_setaffinity
        self.active = False
        self._clock_pinned = False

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
        pids = _find_pids_by_comm({"capstan-dsp", "mpd"}, self.proc_dir)
        targets = {
            "capstan-dsp": {AUDIO_CPU} if active else all_cpus,
            "mpd": {STREAM_CPU} if active else all_cpus,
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

    def _apply_cpu_clock(self, active: bool) -> int | None:
        """Hold scaling_max_freq at steady_khz while Quiet mode is active; restore on exit."""
        if not self.cpufreq_dir or self.steady_khz <= 0:
            return None
        max_path = os.path.join(self.cpufreq_dir, "scaling_max_freq")
        info_max_path = os.path.join(self.cpufreq_dir, "cpuinfo_max_freq")
        info_min_path = os.path.join(self.cpufreq_dir, "cpuinfo_min_freq")
        try:
            with open(info_max_path, "r", encoding="utf-8") as f:
                hw_max = int(f.read().strip())
        except (OSError, ValueError):
            return None
        if active:
            target = min(self.steady_khz, hw_max)
            try:
                with open(info_min_path, "r", encoding="utf-8") as f:
                    hw_min = int(f.read().strip())
                target = max(target, hw_min)
            except (OSError, ValueError):
                pass
            try:
                with open(max_path, "w", encoding="utf-8") as f:
                    f.write(f"{target}\n")
                self._clock_pinned = True
                return target
            except OSError:
                return None
        if self._clock_pinned:
            try:
                with open(max_path, "w", encoding="utf-8") as f:
                    f.write(f"{hw_max}\n")
                self._clock_pinned = False
                return hw_max
            except OSError:
                return None
        return None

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
            cpu_max_khz = self._apply_cpu_clock(True)
        else:
            try:
                os.unlink(self.flag_file)
            except OSError:
                pass
            all_range = f"0-{max(0, self.cpu_count - 1)}"
            irqs = self._pin_irqs(all_range) if self.cpu_count >= 4 else []
            procs = self._pin_processes(False)
            cpu_max_khz = self._apply_cpu_clock(False)
        return {
            "mode": mode,
            "active": self.active,
            "irqs": irqs,
            "procs": procs,
            "cpu_max_khz": cpu_max_khz,
        }

    def status(self, *, plugged: bool, direct_dc: bool = False) -> dict:
        mode = self.load_mode()
        return {
            "mode": mode,
            "active": self.should_engage(mode, plugged=plugged, direct_dc=direct_dc),
            "flag_present": os.path.exists(self.flag_file),
        }
