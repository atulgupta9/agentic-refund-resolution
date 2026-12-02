"""C4 demo reset on real PostgreSQL: the demo customers' cases and graph checkpoints are deleted,
so the same order can be returned again; other customers' cases stay. Skipped without DATABASE_URL.

    DATABASE_URL=postgresql://refund:refund_dev@localhost:5432/refunds python -m pytest tests/integration
"""

import os
import uuid

import pytest

from app.features.c4_demo.router import clear_demo_returns
from app.shared.case import CaseStatus
from tests.features.conftest import build_env, make_case
from tests.features.conftest import cheap_order, mock  # noqa: F401  (fixtures)

DATABASE_URL = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="set DATABASE_URL to a PostgreSQL database")


def test_reset_deletes_demo_cases_and_checkpoints_in_postgres(mock, cheap_order):
    from app.shared.case_store import PostgresCaseStore
    from app.workflows.checkpointer import make_checkpointer

    store = PostgresCaseStore(DATABASE_URL)
    env = build_env(mock, checkpointer=make_checkpointer(DATABASE_URL))
    env.services.store = store          # cases in Postgres, as with DATABASE_URL set
    env.store = store
    demo_id, other_id = "RET-D" + uuid.uuid4().hex[:7].upper(), "RET-O" + uuid.uuid4().hex[:7].upper()
    demo = make_case(cheap_order, case_id=demo_id)
    demo.customer_id = "CUST-01284"
    store.save(demo)
    store.save(make_case(cheap_order, case_id=other_id))
    first = env.runner.start(demo_id, "refund")
    assert first.status != CaseStatus.OPEN and env.runner.graph.get_state(env.runner._config(demo_id)).values

    cleared = clear_demo_returns(store, env.runner)
    assert demo_id in cleared and other_id not in cleared
    assert store.get(demo_id) is None and store.get(other_id) is not None
    assert not env.runner.graph.get_state(env.runner._config(demo_id)).values      # checkpoint gone

    store.save(demo)                                                              # the same case again
    assert env.runner.start(demo_id, "refund").status == first.status
    env.booker.wait()
    store.delete(other_id); clear_demo_returns(store, env.runner)                  # tidy up
