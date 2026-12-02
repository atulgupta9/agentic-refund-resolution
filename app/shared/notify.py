"""Customer notification hook. C3 (Aadil) owns the bell and `GET /customers/{id}/notifications`.

D2 calls notify() when a case changes in a way the customer should hear about. This default keeps
messages in memory so the bell can read them until C3 swaps in its own store.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Callable

NotifySink = Callable[[dict], None]

_lock = threading.Lock()
_messages: list[dict] = []


def _memory_sink(msg: dict) -> None:
    with _lock:
        _messages.append(msg)


_sink: NotifySink = _memory_sink


def set_notify_sink(sink: NotifySink) -> None:
    global _sink
    _sink = sink


def notify(customer_id: str, case_id: str, text: str) -> None:
    _sink(
        {
            "customer_id": customer_id,
            "case_id": case_id,
            "text": text,
            "at": datetime.now(timezone.utc).isoformat(),
            "read": False,
        }
    )


def memory_notifications(customer_id: str | None = None) -> list[dict]:
    with _lock:
        return [m for m in _messages if customer_id is None or m["customer_id"] == customer_id]


def clear_memory_notifications(customer_id: str | None = None) -> None:
    """All messages, or one customer's (C4 demo reset)."""
    with _lock:
        if customer_id is None:
            _messages.clear()
        else:
            _messages[:] = [m for m in _messages if m["customer_id"] != customer_id]
