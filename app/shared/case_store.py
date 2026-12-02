"""Case persistence (plan §4.1: cases live in PostgreSQL).

D2 needs this because a LangGraph checkpoint is written only at node boundaries. Statuses such as
`refund_pending` must be visible to the customer while a node is still running, so nodes save the
case here as they go.

Cases are stored as JSON and returned as fresh copies, so a caller cannot change a stored case
without calling save(). The Postgres store is used when DATABASE_URL is set, else the in-memory one.
"""

from __future__ import annotations

import os
import threading
from typing import Callable, Optional, Protocol

from app.shared.case import Case

Mutate = Callable[[Optional[Case]], Optional[Case]]


class CaseStore(Protocol):
    def get(self, case_id: str) -> Optional[Case]: ...

    def save(self, case: Case) -> None: ...

    def update(self, case_id: str, mutate: Mutate) -> Optional[Case]:
        """Atomic read-modify-write. `mutate` gets the stored case (or None) and returns the case to
        store, or None to store nothing. Two writers cannot overwrite each other's changes."""
        ...


class InMemoryCaseStore:
    def __init__(self) -> None:
        self._rows: dict[str, str] = {}
        self._lock = threading.RLock()

    def update(self, case_id: str, mutate: Mutate) -> Optional[Case]:
        with self._lock:  # re-entrant: get() and save() take the same lock
            new = mutate(self.get(case_id))
            if new is not None:
                self.save(new)
            return new

    def get(self, case_id: str) -> Optional[Case]:
        with self._lock:
            raw = self._rows.get(case_id)
        return Case.model_validate_json(raw) if raw is not None else None

    def save(self, case: Case) -> None:
        raw = case.model_dump_json()
        with self._lock:
            self._rows[case.id] = raw

    def all(self) -> list[Case]:
        with self._lock:
            rows = list(self._rows.values())
        return [Case.model_validate_json(r) for r in rows]

    def delete(self, case_id: str) -> None:
        """Remove one case (C4 demo reset only)."""
        with self._lock:
            self._rows.pop(case_id, None)


class PostgresCaseStore:
    """One row per case in `cases(id, body jsonb, updated_at)`. Needs psycopg and a database."""

    _DDL = (
        "CREATE TABLE IF NOT EXISTS cases ("
        " id text PRIMARY KEY, body jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())"
    )

    def __init__(self, dsn: str) -> None:
        import psycopg  # imported here so the in-memory path needs no database driver

        self._psycopg = psycopg
        self._dsn = dsn
        with self._connect() as conn:
            conn.execute(self._DDL)

    def _connect(self):
        return self._psycopg.connect(self._dsn, autocommit=True)

    def get(self, case_id: str) -> Optional[Case]:
        with self._connect() as conn:
            row = conn.execute("SELECT body::text FROM cases WHERE id = %s", (case_id,)).fetchone()
        return Case.model_validate_json(row[0]) if row else None

    def all(self) -> list[Case]:
        """Every case, for the supervisor console's queue (O1)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT body::text FROM cases ORDER BY updated_at").fetchall()
        return [Case.model_validate_json(r[0]) for r in rows]

    _UPSERT = (
        "INSERT INTO cases (id, body) VALUES (%s, %s::jsonb) "
        "ON CONFLICT (id) DO UPDATE SET body = EXCLUDED.body, updated_at = now()"
    )

    def save(self, case: Case) -> None:
        with self._connect() as conn:
            conn.execute(self._UPSERT, (case.id, case.model_dump_json()))

    def delete(self, case_id: str) -> None:
        """Remove one case (C4 demo reset only)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM cases WHERE id = %s", (case_id,))

    def update(self, case_id: str, mutate: Mutate) -> Optional[Case]:
        """Row lock for the duration, so a concurrent writer waits instead of overwriting."""
        with self._psycopg.connect(self._dsn) as conn:  # not autocommit: one transaction
            row = conn.execute("SELECT body::text FROM cases WHERE id = %s FOR UPDATE", (case_id,)).fetchone()
            new = mutate(Case.model_validate_json(row[0]) if row else None)
            if new is not None:
                conn.execute(self._UPSERT, (new.id, new.model_dump_json()))
            return new


_store: Optional[CaseStore] = None
_store_lock = threading.Lock()


def get_case_store() -> CaseStore:
    """Process-wide store. FastAPI routes take it as a dependency so tests can override it."""
    global _store
    with _store_lock:
        if _store is None:
            dsn = os.environ.get("DATABASE_URL")
            _store = PostgresCaseStore(dsn) if dsn else InMemoryCaseStore()
        return _store


def reset_case_store_for_tests() -> None:
    global _store
    with _store_lock:
        _store = None
