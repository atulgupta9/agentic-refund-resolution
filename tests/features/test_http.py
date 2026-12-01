"""The D1, D2 and D3 endpoints from plan §5.5, called over HTTP with FastAPI's test client."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.shared.case_store import get_case_store
from app.shared.deps import get_oms
from app.workflows.wiring import get_runner
from tests.features.conftest import KEY, make_case


@pytest.fixture
def client(env):
    # Every route needs the API key (T2-04). The test app gets the test key, and the previous value
    # is put back afterwards.
    previous_key = app.state.api_key
    app.state.api_key = KEY
    app.dependency_overrides[get_runner] = lambda: env.runner
    app.dependency_overrides[get_case_store] = lambda: env.store
    app.dependency_overrides[get_oms] = lambda: env.services.oms
    yield TestClient(app, headers={"X-API-Key": KEY})
    app.dependency_overrides.clear()
    app.state.api_key = previous_key


# ---- D1 ---------------------------------------------------------------------------------------


def test_eligibility_endpoint(client, env, cheap_order):
    env.add(make_case(cheap_order))
    r = client.get("/returns/RET-9001/eligibility")
    assert r.status_code == 200
    body = r.json()
    assert body["result"] == "yes" and body["code"] == "eligible"
    assert body["clause"].startswith("RP-") and body["policy_version"] in ("v1", "v2", "v3")
    assert body["text"] and body["closes_on"]


def test_eligibility_unknown_case_and_missing_reason(client, env, cheap_order):
    assert client.get("/returns/NOPE/eligibility").status_code == 404
    case = make_case(cheap_order)
    case.reason = None
    env.add(case)
    r = client.get("/returns/RET-9001/eligibility")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "reason_missing"


# ---- D2 ---------------------------------------------------------------------------------------


def test_resolution_refuses_a_client_supplied_amount(client, env, cheap_order):
    env.add(make_case(cheap_order))
    r = client.post("/returns/RET-9001/resolution", json={"type": "refund", "amount": 1})
    assert r.status_code == 422
    assert env.mock.state()["refunds"] == 0


def test_over_limit_flow_over_http(client, env, pricey_order):
    env.add(make_case(pricey_order))
    r = client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert r.status_code == 200 and r.json()["status"] == "pending_approval"
    assert env.mock.state()["refunds"] == 0
    r = client.post("/returns/RET-9001/approve", json={"by": "Meera Nair"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["approval"]["decision"] == "approve"
    assert env.mock.state()["refunds"] == 1


def test_reject_over_http_needs_a_reason(client, env, pricey_order):
    env.add(make_case(pricey_order))
    client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert client.post("/returns/RET-9001/reject", json={"by": "Meera"}).status_code == 422
    r = client.post("/returns/RET-9001/reject", json={"by": "Meera", "reason": "Photo does not match"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert env.mock.state()["refunds"] == 0


def test_approve_blank_supervisor_is_refused(client, env, pricey_order):
    env.add(make_case(pricey_order))
    client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert client.post("/returns/RET-9001/approve", json={"by": ""}).status_code == 422
    assert client.post("/returns/RET-9001/approve", json={"by": "   "}).status_code == 422
    assert env.mock.state()["refunds"] == 0


def test_approve_unknown_or_not_waiting(client, env, cheap_order):
    assert client.post("/returns/NOPE/approve", json={"by": "M"}).status_code == 404
    env.add(make_case(cheap_order))
    client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    r = client.post("/returns/RET-9001/approve", json={"by": "M"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "not_waiting"


def test_start_twice_gives_409(client, env, cheap_order):
    env.add(make_case(cheap_order))
    assert client.post("/returns/RET-9001/resolution", json={"type": "refund"}).status_code == 200
    r = client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "already_started"


def test_timeout_drill_over_http(client, env, cheap_order):
    env.add(make_case(cheap_order))
    env.mock.arm_timeout()
    r = client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert env.mock.state()["refunds"] == 1


def test_retry_refund_on_a_case_that_is_not_pending(client, env, cheap_order):
    env.add(make_case(cheap_order))
    client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert client.post("/returns/RET-9001/retry-refund").status_code == 409


# ---- D3 ---------------------------------------------------------------------------------------


def test_slots_endpoint_returns_three(client, cheap_order):
    r = client.get("/logistics/slots", params={"order_id": cheap_order["order_id"]})
    assert r.status_code == 200 and len(r.json()["slots"]) == 3
    assert client.get("/logistics/slots", params={"order_id": cheap_order["order_id"], "mode": "bad"}).status_code == 422
    assert client.get("/logistics/slots", params={"order_id": "ORD-NOPE"}).status_code == 404


def test_choosing_a_slot_before_release_is_held_then_booked_on_approval(client, env, pricey_order):
    env.add(make_case(pricey_order))
    client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    r = client.post("/returns/RET-9001/pickup", json={"slot_id": "PU-1"})
    assert r.status_code == 202 and r.json()["held"] is True
    assert env.mock.state()["pickups"] == 0
    client.post("/returns/RET-9001/approve", json={"by": "Meera Nair"})
    env.booker.wait()
    assert env.mock.state()["pickups"] == 1


def test_choosing_a_slot_after_release_books_now_and_poll_shows_booked(client, env, cheap_order):
    env.add(make_case(cheap_order))
    client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    r = client.post("/returns/RET-9001/pickup", json={"slot_id": "PU-2"})
    assert r.status_code == 202 and r.json()["held"] is False
    assert r.json()["logistics"]["state"] == "pending"
    env.booker.wait()
    pid = env.store.get("RET-9001").logistics.pickup_id
    assert client.get(f"/logistics/pickups/{pid}").json()["status"] == "booked"
    # a second choice is refused
    assert client.post("/returns/RET-9001/pickup", json={"slot_id": "PU-1"}).status_code == 409


def test_pickup_endpoint_rejects_bad_input(client, env, cheap_order):
    env.add(make_case(cheap_order))
    assert client.post("/returns/RET-9001/pickup", json={"slot_id": "XX-9"}).status_code == 422
    assert client.post("/returns/NOPE/pickup", json={"slot_id": "PU-1"}).status_code == 404
    assert client.get("/logistics/pickups/PKP-NOPE").status_code == 404


# ---- an order that has not been delivered ------------------------------------------------------


def test_resolution_on_an_undelivered_order_is_a_clean_refusal(client, env):
    """ORD-004998 is in transit with an empty delivery date. It was a 500 (pydantic error)."""
    order = {"order_id": "ORD-004998", "customer_id": "CUST-01284", "delivery_date": ""}
    case = make_case({**order, "delivery_date": "2026-11-27"})  # make_case needs a date to build created_at
    case.order_id = "ORD-004998"
    env.add(case)
    r = client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "not_delivered"
    assert "not been delivered" in r.json()["detail"]["message"]
    assert env.mock.state()["refunds"] == 0
    # nothing was started: the case is untouched and can be retried once the order arrives
    assert env.store.get("RET-9001").resolution is None


def test_resolution_on_an_unknown_order_is_a_clean_refusal(client, env, cheap_order):
    case = make_case(cheap_order)
    case.order_id = "ORD-NOPE"
    env.add(case)
    r = client.post("/returns/RET-9001/resolution", json={"type": "refund"})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "order_not_found"
