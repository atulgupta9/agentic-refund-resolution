"""Checkpointer for the case graph (ADR-2, ADR-3).

With DATABASE_URL set, state lives in PostgreSQL, so a case paused for approval survives a process
restart and resumes where it stopped. Without it, an in-memory saver is used: fine for unit tests
and a quick local run, but a restart loses paused cases.
"""

from __future__ import annotations

import os
from typing import Any, Optional


def make_checkpointer(dsn: Optional[str] = None) -> Any:
    dsn = dsn or os.environ.get("DATABASE_URL")
    if not dsn:
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()

    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        dsn,
        max_size=10,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
    )
    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()  # creates the checkpoint tables on first use
    saver._pool = pool  # keep a reference so the pool is not garbage collected
    return saver
