"""C4-01: the timeout toggle makes the next refund call fail on the server; reset clears it."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.features.c4_demo.router import MockControlClient, get_mock_control
from app.features.c5_policy.service import PolicyService, UnknownOverlay, get_policy_service
from app.main import app
from tests.features.conftest import KEY, make_case

ELEC = "overlays/sale_overlay_ELEC-30D_EXAMPLE.pdf"


@pytest.fixture
def svc(tmp_path):
    return PolicyService(runtime_dir=tmp_path / "policies")


@pytest.fixture
def client(env, svc):
    previous_key = app.state.api_key
    app.state.api_key = KEY
    app.dependency_overrides[get_mock_control] = lambda: MockControlClient(base_url=env.mock.url, api_key=KEY)
    app.dependency_overrides[get_policy_service] = lambda: svc
    yield TestClient(app, headers={"X-API-Key": KEY})
    app.dependency_overrides.clear()
    app.state.api_key = previous_key


def test_toggle_arms_and_disarms_the_mock_timeout(client, env):
    r = client.post("/demo/inject-payment-timeout", json={"armed": True})
    assert r.status_code == 200 and r.json()["payments_timeout_armed"] is True
    assert env.mock.state()["payments_timeout_armed"] is True
    client.post("/demo/inject-payment-timeout", json={"armed": False})
    assert env.mock.state()["payments_timeout_armed"] is False


def test_armed_timeout_makes_the_next_refund_fail_on_the_server(client, env, cheap_order):
    """The failure is real: D2 sees the timeout, retries with the same key, and refunds once."""
    client.post("/demo/inject-payment-timeout", json={"armed": True})
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    attempts = [t.title for t in case.trace if t.title.startswith("Payments · refund attempt")]
    assert len(attempts) >= 2, attempts                   # attempt 1 timed out (504), then a retry
    assert env.mock.state()["refunds"] == 1               # retried, never duplicated
    assert env.mock.state()["payments_timeout_armed"] is False  # one-shot


def test_reset_clears_transactions_timeout_and_policy(client, env, cheap_order, svc):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    svc.ingest(ELEC)
    svc.activate(["DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"])
    client.post("/demo/inject-payment-timeout", json={"armed": True})
    assert env.mock.state()["refunds"] == 1

    body = client.post("/demo/reset").json()
    assert body["mock_state"]["refunds"] == 0 and body["mock_state"]["payments_timeout_armed"] is False
    assert body["policy"]["live_overlays"] == ["DIWALI-2026-FASHION"] and body["policy"]["in_sync_with_d1"]


def test_mock_down_is_a_502(client):
    app.dependency_overrides[get_mock_control] = lambda: MockControlClient(
        base_url="http://127.0.0.1:9", api_key=KEY,
        transport=httpx.MockTransport(lambda req: httpx.Response(503, json={"error": "down", "message": "down"})))
    assert client.post("/demo/reset").status_code == 502


def test_policy_failure_on_reset_is_reported_separately(client, env, cheap_order, svc, monkeypatch):
    """The mock part of reset still happens; the reply says the policy part did not."""
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    before = svc.active()["snapshot_id"]

    def fail(ids):
        raise UnknownOverlay(list(ids))
    monkeypatch.setattr(svc, "activate", fail)

    r = client.post("/demo/reset")
    assert r.status_code == 500
    body = r.json()
    assert body["error"] == "policy_reset_failed"
    assert body["mock_state"]["refunds"] == 0 and env.mock.state()["refunds"] == 0
    assert "DIWALI-2026-FASHION" in body["policy"]["errors"][0]
    assert body["policy"]["active"]["snapshot_id"] == before


def test_demo_controls_need_the_api_key(client):
    assert TestClient(app).post("/demo/reset").status_code == 401


def test_reset_clears_demo_returns_so_a_rehearsal_can_run_again(wired_my, env, cheap_order):
    """Riya's shirt: opened and resolved, reset, then opened and resolved again from scratch."""
    me, keyed = wired_my
    def run():
        r = me.post("/my/returns", json={"order_id": "ORD-004871"})
        assert r.status_code == 201, r.text
        cid = r.json()["case_id"]
        me.post(f"/my/returns/{cid}/reason", json={"chip": "size_fit"})
        me.post(f"/my/returns/{cid}/condition", json={"condition": "tags_intact"})
        assert me.post(f"/my/returns/{cid}/resolution", json={"type": "refund"}).status_code == 200
        return cid
    cid = run()
    env.add(make_case(cheap_order, case_id="RET-NOT-DEMO"))          # someone else's case
    assert me.post("/my/returns", json={"order_id": "ORD-004871"}).status_code == 409

    body = keyed.post("/demo/reset").json()
    assert cid in body["returns"]["cleared"] and "RET-NOT-DEMO" not in body["returns"]["cleared"]
    assert env.store.get(cid) is None and env.store.get("RET-NOT-DEMO") is not None
    assert me.get("/my/notifications").json()["notifications"] == []
    assert run() == cid                                               # same order, fresh case, graph runs again


@pytest.fixture
def wired_my(client, env, tmp_path, monkeypatch):
    from app.shared.case_store import get_case_store
    from app.shared.deps import get_oms
    from app.workflows.wiring import get_runner
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    prev = app.state.session_secret
    app.state.session_secret = "test-session-secret"
    app.dependency_overrides.update({get_case_store: lambda: env.store, get_oms: lambda: env.services.oms,
                                     get_runner: lambda: env.runner})
    me = TestClient(app)
    assert me.post("/session", json={"customer_id": "CUST-01284"}).status_code == 201
    yield me, client
    app.state.session_secret = prev


def test_demo_state_shows_the_timeout_disarms_after_one_use_and_the_case_says_it_retried(client, env, cheap_order):
    from app.features.c3_status.router import RETRY_NOTE, customer_view
    client.post("/demo/inject-payment-timeout", json={"armed": True})
    assert client.get("/demo/state").json() == {"payments_timeout_armed": True}
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    assert client.get("/demo/state").json() == {"payments_timeout_armed": False}   # used once, then off
    view = customer_view(case)
    assert view["status"] == "approved" and view["notes"] == [RETRY_NOTE]
    assert "504" not in RETRY_NOTE and "timeout" not in RETRY_NOTE.lower()           # customer wording


def test_no_retry_no_note(env, cheap_order):
    from app.features.c3_status.router import customer_view
    env.add(make_case(cheap_order))
    assert customer_view(env.runner.start("RET-9001", "refund"))["notes"] == []
