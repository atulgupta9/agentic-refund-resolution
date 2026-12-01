"""Append-only audit store (T3-01, plan §6 Atul, ADR-6).

One table, audit_events. Every feature writes through log_audit(), and nothing else writes to it.
Database triggers refuse UPDATE, DELETE and TRUNCATE, so the log cannot be edited after the fact.

Inputs and outputs are passed through the shared redactor before they are stored. The audit
records the prompt and policy version, not the prompt text.

Create the table with:  python -m app.features.t3_audit.store
(needs DATABASE_URL; see .env.example and infra/docker-compose.yml)

Limit: the triggers stop the app's own role from changing rows. A DBA with table ownership can
still drop the trigger. A deployment should also revoke UPDATE, DELETE and TRUNCATE from the app role.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

import psycopg
from psycopg.types.json import Jsonb

from app.shared.case import Actor
from app.shared.redaction import redact

_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_COLUMNS = (
    "id, case_id, step, actor, model, prompt_version, policy_version, "
    "inputs, outputs, created_at"
)


def _clean(value: Any) -> Jsonb:
    """Serialise, redact, and parse back. Card numbers and secrets never reach the table."""
    serialised = json.dumps(value if value is not None else {}, default=str)
    return Jsonb(json.loads(redact(serialised)))


def _row_to_dict(row: tuple) -> dict[str, Any]:
    keys = [c.strip() for c in _COLUMNS.split(",")]
    return dict(zip(keys, row))


class AuditStore:
    def __init__(self, database_url: str, schema: str = "public"):
        if not _SCHEMA_NAME.match(schema):
            raise ValueError(f"invalid schema name: {schema!r}")
        self._url = database_url
        self._schema = schema
        self._table = f"{schema}.audit_events"

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self._url)

    def ensure_schema(self) -> None:
        """Create the table, index and triggers. Safe to run more than once."""
        with self._connect() as conn:
            if self._schema != "public":
                conn.execute(f"CREATE SCHEMA IF NOT EXISTS {self._schema}")
            for statement in self._ddl():
                conn.execute(statement)

    def _ddl(self) -> list[str]:
        s, t = self._schema, self._table
        return [
            f"""CREATE TABLE IF NOT EXISTS {t} (
                id BIGSERIAL PRIMARY KEY,
                case_id TEXT NOT NULL,
                step TEXT NOT NULL,
                actor TEXT NOT NULL CHECK (actor IN ('LLM','RULES','ML','API','CODE','HUMAN')),
                model TEXT,
                prompt_version TEXT,
                policy_version TEXT,
                inputs JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                outputs JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )""",
            f"CREATE INDEX IF NOT EXISTS audit_events_case_idx ON {t} (case_id, id)",
            f"""CREATE OR REPLACE FUNCTION {s}.audit_events_block_change() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'audit_events is append-only';
                END;
                $$""",
            f"DROP TRIGGER IF EXISTS audit_events_no_change ON {t}",
            f"""CREATE TRIGGER audit_events_no_change
                BEFORE UPDATE OR DELETE ON {t}
                FOR EACH ROW EXECUTE FUNCTION {s}.audit_events_block_change()""",
            f"DROP TRIGGER IF EXISTS audit_events_no_truncate ON {t}",
            f"""CREATE TRIGGER audit_events_no_truncate
                BEFORE TRUNCATE ON {t}
                FOR EACH STATEMENT EXECUTE FUNCTION {s}.audit_events_block_change()""",
        ]

    def insert(
        self,
        *,
        case_id: str,
        step: str,
        actor: Actor,
        model: Optional[str],
        prompt_version: Optional[str],
        policy_version: Optional[str],
        inputs: Optional[dict],
        outputs: Optional[dict],
    ) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                f"""INSERT INTO {self._table}
                    (case_id, step, actor, model, prompt_version, policy_version, inputs, outputs)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING {_COLUMNS}""",
                (
                    case_id,
                    step,
                    actor.value,
                    model,
                    prompt_version,
                    policy_version,
                    _clean(inputs),
                    _clean(outputs),
                ),
            ).fetchone()
        return _row_to_dict(row)

    def for_case(self, case_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM {self._table} WHERE case_id = %s ORDER BY id",
                (case_id,),
            ).fetchall()
        return [_row_to_dict(r) for r in rows]


def log_audit(
    store: AuditStore,
    *,
    case_id: str,
    step: str,
    actor: str | Actor,
    model: Optional[str] = None,
    prompt_version: Optional[str] = None,
    policy_version: Optional[str] = None,
    inputs: Optional[dict] = None,
    outputs: Optional[dict] = None,
) -> dict[str, Any]:
    """The one function features call to write an audit row. Returns the stored row.

    actor must be one of the plan §5.4 values (LLM, RULES, ML, API, CODE, HUMAN).
    The timestamp is set by the database (created_at).
    """
    return store.insert(
        case_id=case_id,
        step=step,
        actor=Actor(actor),
        model=model,
        prompt_version=prompt_version,
        policy_version=policy_version,
        inputs=inputs,
        outputs=outputs,
    )


if __name__ == "__main__":
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    AuditStore(url).ensure_schema()
    print("audit_events is ready")
