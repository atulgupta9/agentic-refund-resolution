"""C3-01: the customer's view of a return and the notification bell, on real case outcomes."""

import pytest
from fastapi.testclient import TestClient

from app.features.c3_status.router import _inr, status_tag
from app.main import app
from app.shared.case import CaseStatus
from app.shared.case_store import get_case_store
from tests.features.conftest import KEY, make_case

INTERNAL = ("risk", "route", "approval", "audit", "trace", "thread_id", "band", "signals", "score")


@pytest.fixture
def client(env):
    previous_key = app.state.api_key
    app.state.api_key = KEY
    app.dependency_overrides[get_case_store] = lambda: env.store
    yield TestClient(app, headers={"X-API-Key": KEY})
    app.dependency_overrides.clear()
    app.state.api_key = previous_key


def view(client, cid="RET-9001"):
    r = client.get(f"/returns/{cid}")
    assert r.status_code == 200, r.text
    return r.json()


def assert_customer_safe(body):
    for key in INTERNAL:
        assert key not in body, key
    assert "payment_token" not in str(body)


def test_open_case(client, env, cheap_order):
    env.add(make_case(cheap_order))
    body = view(client)
    assert body["status"] == "open" and body["status_tag"]["tone"] == "info"
    assert_customer_safe(body)


def test_auto_refund_is_approved_with_the_amount(client, env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    body = view(client)
    assert body["status"] == "approved", body["status_tag"]
    assert body["status_tag"] == {"tone": "ok", "text": f"Return approved. Refund of {_inr(int(cheap_order['amount_inr']))} initiated."}
    assert body["eligibility"]["citation"] and body["eligibility"]["text"]
    assert_customer_safe(body)


def test_refund_above_the_limit_waits_for_a_supervisor(client, env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    body = view(client)
    assert body["status"] == "pending_approval" and "supervisor approval" in body["status_tag"]["text"]
    assert_customer_safe(body)


def test_rejection_shows_the_reason_but_not_the_supervisor(client, env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    env.runner.resume("RET-9001", {"decision": "reject", "by": "supervisor.anita", "reason": "Photo shows wear"})
    body = view(client)
    assert body["status"] == "rejected" and "Photo shows wear" in body["status_tag"]["text"]
    assert "anita" not in str(body)


def test_ineligible_case_quotes_the_clause(client, env, cheap_order):
    env.add(make_case(cheap_order, days=200))             # far outside any window
    env.runner.start("RET-9001", "refund")
    body = view(client)
    assert body["status"] == "ineligible"
    assert body["eligibility"]["text"] in body["status_tag"]["text"]


def test_every_status_has_a_tag(env, cheap_order):
    case = make_case(cheap_order)
    for s in CaseStatus:
        case.status = s
        tag = status_tag(case)
        assert tag["tone"] in ("info", "warn", "ok", "bad") and tag["text"]


def test_notifications_newest_first_for_that_customer_only(client, env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    body = client.get(f"/customers/{pricey_order['customer_id']}/notifications").json()
    assert body["notifications"] and body["unread"] == len(body["notifications"])
    assert all(n["case_id"] == "RET-9001" for n in body["notifications"])
    ats = [n["at"] for n in body["notifications"]]
    assert ats == sorted(ats, reverse=True)
    assert client.get("/customers/CUST-SOMEONE-ELSE/notifications").json()["notifications"] == []


def test_inr_grouping():
    assert (_inr(999), _inr(5000), _inr(123456), _inr(12345678)) == ("₹999", "₹5,000", "₹1,23,456", "₹1,23,45,678")


def test_status_routes_need_the_api_key(client):
    assert TestClient(app).get("/returns/RET-9001").status_code == 401
    assert client.get("/returns/RET-NOPE").status_code == 404
