"""O1-01..03: supervisor console API (queue, case view, decisions) and the console page."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import build_app
from app.workflows.wiring import get_runner
from tests.features.conftest import build_env, make_case

KEY = "app-test-key"


def _client(env) -> TestClient:
    app = build_app(KEY)
    app.dependency_overrides[get_runner] = lambda: env.runner
    return TestClient(app, headers={"X-API-Key": KEY})


@pytest.fixture
def pricey(mock, pricey_order):
    env = build_env(mock)
    env.add(make_case(pricey_order, condition="unopened"))
    env.runner.start("RET-9001", "refund")
    return env, _client(env)


def test_queue_lists_the_approval_case_with_kpis(pricey):
    env, client = pricey
    q = client.get("/console/queue").json()
    assert [r["id"] for r in q["queue"]] == ["RET-9001"]
    row = q["queue"][0]
    assert row["status"] == "pending_approval" and row["amount"] > 5000
    assert q["kpis"]["waiting"] == 1 and q["kpis"]["approvals"] == 1


def test_case_view_has_policy_basis_risk_and_trace(pricey):
    env, client = pricey
    c = client.get("/console/cases/RET-9001").json()
    assert c["waiting_for_decision"] is True
    assert c["policy"]["clause"] and c["policy"]["policy_set"]  # C5 knowledge step fields
    assert c["risk"]["band"] == "low"
    assert any(t["title"] == "Policy clause" for t in c["trace"])
    assert c["langsmith"]["runs"][0]["stage"] == "start"
    assert client.get("/console/cases/RET-NOPE").status_code == 404


def test_approve_releases_the_refund_and_moves_the_case_to_decided(pricey):
    env, client = pricey
    r = client.post("/console/cases/RET-9001/decision", json={"decision": "approve", "by": "SUP-1"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["summary"]["status"] == "approved" and c["approval"]["by"] == "SUP-1"
    assert c["waiting_for_decision"] is False
    q = client.get("/console/queue").json()
    assert q["queue"] == [] and q["decided"][0]["id"] == "RET-9001"
    assert env.mock.state()["refunds"] == 1
    # A second decision is refused: the case is no longer waiting.
    assert client.post("/console/cases/RET-9001/decision", json={"decision": "approve", "by": "SUP-1"}).status_code == 409


def test_reject_needs_a_reason_and_makes_no_refund(pricey):
    env, client = pricey
    assert client.post("/console/cases/RET-9001/decision", json={"decision": "reject", "by": "SUP-1"}).status_code == 422
    c = client.post("/console/cases/RET-9001/decision", json={"decision": "reject", "by": "SUP-1", "reason": "Photo shows damage by use"}).json()
    assert c["summary"]["status"] == "rejected"
    assert env.mock.state()["refunds"] == 0


def test_request_evidence_keeps_the_case_paused_then_approve_still_works(pricey):
    env, client = pricey
    assert client.post("/console/cases/RET-9001/decision", json={"decision": "request_evidence", "by": "SUP-1"}).status_code == 422
    c = client.post(
        "/console/cases/RET-9001/decision", json={"decision": "request_evidence", "by": "SUP-1", "reason": "Please send a photo of the screen"}
    ).json()
    assert c["summary"]["status"] == "evidence" and c["waiting_for_decision"] is True
    assert c["trace"][-1]["title"] == "Evidence requested"
    assert client.get("/console/queue").json()["kpis"]["evidence_requested"] == 1
    c = client.post("/console/cases/RET-9001/decision", json={"decision": "approve", "by": "SUP-1"}).json()
    assert c["summary"]["status"] == "approved"
    titles = [t["title"] for t in c["trace"]]
    assert "Evidence requested" in titles and titles.index("Evidence requested") < titles.index("Supervisor approved")


def test_console_never_takes_an_amount(pricey):
    env, client = pricey
    r = client.post("/console/cases/RET-9001/decision", json={"decision": "approve", "by": "SUP-1", "amount": 1})
    assert r.status_code == 422


def test_high_risk_case_waits_for_a_person(mock, cheap_order):
    env = build_env(mock, band="high")
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    q = _client(env).get("/console/queue").json()
    assert q["queue"][0]["status"] == "pending_risk" and q["kpis"]["risk_reviews"] == 1


def test_console_api_needs_the_key_but_the_page_does_not(pricey):
    env, client = pricey
    app = client.app
    bare = TestClient(app)
    assert bare.get("/console/queue").status_code == 401
    page = bare.get("/console-ui/")
    assert page.status_code == 200 and "Supervisor console" in page.text
    assert bare.get("/console-ui/console.js").status_code == 200
    assert bare.get("/console-uiX").status_code == 401  # only the exact prefix is open


def test_demo_seed_creates_the_prototype_journeys(mock):
    env = build_env(mock, band=None)  # real T1 scorer against the mock, as in the demo
    client = _client(env)
    first = {x["journey"]: x for x in client.post("/console/demo/seed").json()["seeded"]}
    assert first["J1"]["status"] == "approved"
    assert first["J2"]["status"] == "pending_approval"
    assert first["J3"]["status"] == "pending_risk"
    assert first["J4"]["status"] == "ineligible"
    again = client.post("/console/demo/seed").json()["seeded"]
    assert again[0]["id"] != first["J1"]["id"]  # fresh ids each time


def test_app_starts_with_its_lifespan(pricey):
    """The key check must let the lifespan scope through: it has no path (regression from the merge with #13)."""
    env, client = pricey
    with TestClient(client.app, headers={"X-API-Key": KEY}) as c:  # the context manager runs startup and shutdown
        assert c.get("/health").status_code == 200
        assert c.get("/console/queue").status_code == 200
