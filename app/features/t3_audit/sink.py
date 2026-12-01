"""Connects the graph's audit() calls (app/shared/audit.py) to the append-only table (T3-01).

Each audit() call becomes one row through log_audit(). Model, prompt version and policy version are
taken from the event when the caller gives them; steps without them store null for those columns.
"""

from __future__ import annotations

from app.features.t3_audit.store import AuditStore, log_audit

# Keys that map to dedicated columns. Anything else in the event goes to outputs.
_COLUMN_KEYS = {"case_id", "actor", "action", "detail", "model", "prompt_version", "policy", "policy_version"}


def store_sink(store: AuditStore):
    """Return an audit sink that writes every event to `store`.

    A write failure raises. The graph step then fails instead of running with no audit row.
    """

    def sink(event: dict) -> None:
        extra = {k: v for k, v in event.items() if k not in _COLUMN_KEYS}
        log_audit(
            store,
            case_id=event["case_id"],
            step=event["action"],
            actor=event["actor"],
            model=event.get("model"),
            prompt_version=event.get("prompt_version"),
            policy_version=event.get("policy_version", event.get("policy")),
            inputs={"detail": event.get("detail", "")},
            outputs=extra,
        )

    return sink
