"""Audit hook. T3 (Atul) replaces the sink with the append-only Postgres table.

Features call audit() at every decision step. Until T3 lands the default sink only keeps events in
memory, so tests can check that D1 to D3 report what they did.
"""

from __future__ import annotations

import threading
from typing import Callable

AuditSink = Callable[[dict], None]

_lock = threading.Lock()
_memory: list[dict] = []


def _memory_sink(event: dict) -> None:
    with _lock:
        _memory.append(event)


_sink: AuditSink = _memory_sink


def set_audit_sink(sink: AuditSink) -> None:
    global _sink
    _sink = sink


def reset_audit_sink() -> None:
    """Back to the in-memory sink. The app calls this when it shuts down."""
    set_audit_sink(_memory_sink)


def audit(case_id: str, actor: str, action: str, detail: str = "", **fields) -> None:
    """Record one step. Never put secrets or payment tokens in detail or fields."""
    _sink({"case_id": case_id, "actor": actor, "action": action, "detail": detail, **fields})


def memory_events(case_id: str | None = None) -> list[dict]:
    with _lock:
        return [e for e in _memory if case_id is None or e["case_id"] == case_id]


def clear_memory_events() -> None:
    with _lock:
        _memory.clear()
