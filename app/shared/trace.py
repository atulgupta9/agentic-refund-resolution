"""Trace helper (plan §5.4). One function every feature uses to add a trace event to a case.

O2 extends this to forward the same events to LangSmith. Keep the signature stable.
"""

from __future__ import annotations

from app.shared.case import Actor, Case, TraceEvent


def add_trace(case: Case, actor: Actor, title: str, detail: str = "") -> TraceEvent:
    event = TraceEvent(case_id=case.id, actor=actor, title=title, detail=detail)
    case.trace.append(event)
    return event
