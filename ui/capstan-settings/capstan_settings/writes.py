"""Optimistic writes with rollback.

A tap sets an override (the new value is drawn at once) and hands the
verb to a worker thread. The override is dropped when the verb succeeds
(its reply snapshot is merged into the cache) or when system.json shows
the value. On failure, or if nothing confirms within ROLLBACK_MS, the
override is removed (the old value comes back) and a dim one-line note
is shown for NOTE_MS. The tap path itself never runs a subprocess.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable

ROLLBACK_MS = 3000
NOTE_MS = 3000


def _spawn_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="capstan-settings-write").start()


def _ok(result: Any) -> bool:
    if isinstance(result, dict):
        return bool(result.get("ok", True)) and not result.get("error")
    return bool(result)


@dataclass
class Pending:
    key: str
    fields: dict
    gen: int
    label: str
    on_success: Callable[[], None] | None = None


class WriteQueue:
    def __init__(
        self,
        *,
        spawn: Callable[[Callable[[], None]], None] | None = None,
        idle_add: Callable[[Callable[[], bool]], Any] | None = None,
        timeout_add: Callable[[int, Callable[[], bool]], Any] | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.spawn = spawn or _spawn_thread
        self.idle_add = idle_add or (lambda fn: fn())
        self.timeout_add = timeout_add
        self.on_change = on_change or (lambda: None)
        self.pending: dict[str, Pending] = {}
        self.note: str | None = None
        self._gen = 0
        self._note_gen = 0
        self.merged: list[dict] = []   # reply snapshots for the state cache
        self._merge: dict[tuple[str, int], bool] = {}

    def overrides(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for p in self.pending.values():
            out.update(p.fields)
        return out

    def submit(
        self,
        key: str,
        fields: dict[str, Any],
        verb: Callable[[], Any],
        label: str,
        on_success: Callable[[], None] | None = None,
        *,
        merge: bool = True,
        rollback_ms: int | None = None,
    ) -> None:
        """Draw `fields` at once; run `verb` off the main thread.

        merge=False skips copying the verb's reply into the system.json
        cache (radio replies are a different shape). rollback_ms overrides
        the default 3 s window for slower verbs such as bluetooth on/scan.
        """
        self._gen += 1
        gen = self._gen
        self.pending[key] = Pending(key, dict(fields), gen, label, on_success)
        self.on_change()
        self._merge[key, gen] = bool(merge)

        def work() -> None:
            try:
                result = verb()
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": str(exc)}

            def deliver(result: Any = result) -> bool:
                self._finish(key, gen, result)
                return False

            self.idle_add(deliver)

        self.spawn(work)
        if self.timeout_add is not None:
            self.timeout_add(ROLLBACK_MS if rollback_ms is None else int(rollback_ms),
                             lambda: self._expire(key, gen))

    def _current(self, key: str, gen: int) -> Pending | None:
        p = self.pending.get(key)
        return p if p is not None and p.gen == gen else None

    def _finish(self, key: str, gen: int, result: Any) -> None:
        p = self._current(key, gen)
        if p is None:
            return
        del self.pending[key]
        merge = self._merge.pop((key, gen), True)
        if _ok(result):
            if p.on_success is not None:
                p.on_success()
            if merge:
                snap = {k: v for k, v in result.items() if k not in ("ok", "error")} if isinstance(result, dict) else {}
                # The verb's own reply wins over our guess; our fields fill the gaps.
                self.merged.append({**p.fields, **snap})
        else:
            self._set_note(f"could not change {p.label}")
        self.on_change()

    def _expire(self, key: str, gen: int) -> bool:
        p = self._current(key, gen)
        if p is not None:
            del self.pending[key]
            self._merge.pop((key, gen), None)
            self._set_note(f"could not change {p.label}")
            self.on_change()
        return False

    def confirm_from(self, system: dict[str, Any]) -> None:
        """Drop overrides that the new system.json already shows."""
        for key in [k for k, p in self.pending.items()
                    if p.fields and all(f in system and system[f] == v for f, v in p.fields.items())]:
            p = self.pending.pop(key)
            if p.on_success is not None:
                p.on_success()

    def _set_note(self, text: str) -> None:
        self.note = text
        self._note_gen += 1
        gen = self._note_gen
        if self.timeout_add is not None:
            def clear() -> bool:
                if self._note_gen == gen:
                    self.note = None
                    self.on_change()
                return False

            self.timeout_add(NOTE_MS, clear)
