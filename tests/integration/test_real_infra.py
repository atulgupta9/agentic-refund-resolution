"""Tests that need real PostgreSQL and RabbitMQ (infra/docker-compose.yml). Skipped when absent.

Run them after `docker compose -f infra/docker-compose.yml up -d`:

    DATABASE_URL=postgresql://refund:refund_dev@localhost:5432/refunds \
    RABBITMQ_URL=amqp://refund:refund_dev@localhost:5672/%2F \
    python -m pytest tests/integration -v

These were written without a Docker host available, so they have not been run yet.
"""

import json
import os
import threading
import uuid

import pytest

from app.features.d3_logistics.booking import BookingRequest, process_booking
from app.shared.case import Case, CaseStatus
from tests.features.conftest import build_env, make_case

# Fixtures live in tests/features/conftest.py. Importing them here makes them visible to this package.
from tests.features.conftest import cheap_order, mock, pricey_order  # noqa: F401

DATABASE_URL = os.environ.get("DATABASE_URL")
RABBITMQ_URL = os.environ.get("RABBITMQ_URL")
needs_pg = pytest.mark.skipif(not DATABASE_URL, reason="set DATABASE_URL to a PostgreSQL database")
needs_mq = pytest.mark.skipif(not RABBITMQ_URL, reason="set RABBITMQ_URL to a RabbitMQ broker")


def _cid() -> str:
    return "RET-" + uuid.uuid4().hex[:8].upper()  # unique, so reruns never meet old checkpoints


@needs_pg
def test_postgres_case_store_round_trip():
    from app.shared.case_store import PostgresCaseStore

    store = PostgresCaseStore(DATABASE_URL)
    case = Case(id=_cid(), customer_id="CUST-1", order_id="ORD-1", created_at="2026-11-30T10:00:00Z")
    store.save(case)
    got = store.get(case.id)
    assert got is not None and got.id == case.id and got.status == CaseStatus.OPEN
    assert store.get("RET-DOES-NOT-EXIST") is None


@needs_pg
def test_postgres_update_is_atomic_under_concurrent_writers():
    from app.shared.case_store import PostgresCaseStore

    store = PostgresCaseStore(DATABASE_URL)
    case = Case(id=_cid(), customer_id="CUST-1", order_id="ORD-1", created_at="2026-11-30T10:00:00Z")
    store.save(case)

    def add_photo(i: int):
        def mutate(c):
            c.photos.append(f"p{i}")
            return c

        store.update(case.id, mutate)

    threads = [threading.Thread(target=add_photo, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(store.get(case.id).photos) == sorted(f"p{i}" for i in range(8))  # none lost


@needs_pg
def test_paused_case_resumes_after_a_restart_from_the_postgres_checkpoint(mock, pricey_order):
    """The D2 restart test: pause for approval, build everything again, resume, case completes."""
    from app.workflows.checkpointer import make_checkpointer

    cid = _cid()
    first = build_env(mock, checkpointer=make_checkpointer(DATABASE_URL))
    first.add(make_case(pricey_order, case_id=cid))
    assert first.runner.start(cid, "refund").status == CaseStatus.PENDING_APPROVAL
    assert mock.state()["refunds"] == 0

    # "Restart": a new checkpointer and connection pool, a new graph, a new runner.
    second = build_env(mock, checkpointer=make_checkpointer(DATABASE_URL))
    second.store.save(first.store.get(cid))
    case = second.runner.resume(cid, {"decision": "approve", "by": "Meera Nair"})
    assert case.status == CaseStatus.APPROVED
    assert mock.state()["refunds"] == 1


@needs_mq
def test_pickup_booking_through_a_real_queue(mock, cheap_order):
    import pika

    from app.features.d3_logistics.rabbit import DEAD_QUEUE, QUEUE, RabbitBooker, declare, handle_delivery, publish

    env = build_env(mock)
    cid = _cid()
    env.add(make_case(cheap_order, case_id=cid))
    case = env.store.get(cid)
    from app.features.d3_logistics.booking import mark_pending, record_booking_request

    record_booking_request(case, "PU-1")
    mark_pending(case)
    env.store.save(case)

    conn = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
    ch = conn.channel()
    declare(ch)
    ch.queue_purge(QUEUE)
    ch.queue_purge(DEAD_QUEUE)

    RabbitBooker(RABBITMQ_URL).request(BookingRequest(cid, cid, cheap_order["order_id"], "PU-1"))

    method, props, body = ch.basic_get(QUEUE, auto_ack=False)
    assert method is not None, "the booking message never reached the queue"
    assert props.delivery_mode == 2
    outcome = handle_delivery(
        body,
        int((props.headers or {}).get("attempt", 1)),
        process=lambda req: process_booking(req, env.services.logistics, env.store, poll_seconds=0.1),
        republish=lambda p, n: publish(ch, p, n),
        dead_letter=lambda p, n, why: publish(ch, {**p, "error": why}, n, queue=DEAD_QUEUE),
    )
    ch.basic_ack(method.delivery_tag)
    conn.close()
    assert outcome == "done"
    assert env.store.get(cid).logistics.state == "booked"
    assert mock.state()["pickups"] == 1
    assert json.loads(body)["case_id"] == cid
