"""C5 endpoints from plan §5.5 over HTTP. The order comes from the OMS mock, not the CSV."""

import pytest
from fastapi.testclient import TestClient

from app.features.c5_policy.service import PolicyService, get_policy_service
from app.main import app
from app.shared.deps import get_oms
from tests.features.conftest import KEY, _find_order

ELEC = "overlays/sale_overlay_ELEC-30D_EXAMPLE.pdf"


@pytest.fixture
def client(env, tmp_path):
    # Every route needs the API key (T2-04), the same pattern as tests/features/test_http.py.
    previous_key = app.state.api_key
    app.state.api_key = KEY
    svc = PolicyService(runtime_dir=tmp_path / "policies")
    app.dependency_overrides[get_policy_service] = lambda: svc
    app.dependency_overrides[get_oms] = lambda: env.services.oms
    yield TestClient(app, headers={"X-API-Key": KEY})
    app.dependency_overrides.clear()
    app.state.api_key = previous_key


def test_policy_endpoints_need_the_api_key(client):
    bare = TestClient(app)
    assert bare.get("/policies/active").status_code == 401
    r = bare.post("/admin/policies/activate", json={"overlay_ids": []})
    assert r.status_code == 401


def test_active_reports_versions_overlays_and_d1_sync(client):
    body = client.get("/policies/active").json()
    assert [v["version"] for v in body["return_policy_versions"]] == ["v1", "v2", "v3"]
    assert body["live_overlays"] == ["DIWALI-2026-FASHION"] and body["in_sync_with_d1"]
    assert body["snapshot_id"] and body["clause_count"] == 60


def test_search_uses_the_oms_order(client, cheap_order):
    r = client.post("/policies/search", json={"order_id": cheap_order["order_id"],
                                              "question": "can I return this"})
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == cheap_order["category"]
    assert body["policy_version"] in ("v1", "v2", "v3")
    assert body["window_clause"]["citation"].startswith("[")
    assert body["clauses"] and all(c["citation"] for c in body["clauses"])


def test_search_flags_a_clause_not_in_force(client, cheap_order):
    r = client.post("/policies/search", json={"order_id": cheap_order["order_id"],
                                              "clause_id": "RP-v9-WIN-FASH-FP"})
    assert r.json()["conflict"] is True and r.json()["requested_clause"] is None


def test_unknown_order_is_a_502_from_oms(client):
    assert client.post("/policies/search", json={"order_id": "NOPE"}).status_code == 502


def test_bad_overlay_ingest_is_a_visible_rejection(client):
    before = client.get("/policies/active").json()["snapshot_id"]
    r = client.post("/admin/policies/ingest",
                    json={"file": "overlays/sale_overlay_BAD_example.pdf"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["error"] == "policy_rejected" and detail["overlay_id"] == "BAD-OVERLAY"
    assert any("missing field: precedence" in e for e in detail["errors"])
    assert client.get("/policies/active").json()["snapshot_id"] == before


def test_curveball_ingest_activate_and_roll_back(client):
    elec = _find_order(lambda r: r["category"] == "Electronics")
    # order_date overrides the date: no provided order falls in the 1-7 Dec sale window.
    q = {"order_id": elec["order_id"], "order_date": "2026-12-03"}
    assert client.post("/policies/search", json=q).json()["overlay_id"] is None

    assert client.post("/admin/policies/ingest", json={"file": ELEC}).json()["status"] == "staged"
    on = client.post("/admin/policies/activate",
                     json={"overlay_ids": ["DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"]}).json()
    assert on["in_sync_with_d1"] and "ELEC-30D-EXAMPLE" in on["d1_overlays"]
    assert client.post("/policies/search", json=q).json()["overlay_id"] == "ELEC-30D-EXAMPLE"

    off = client.post("/admin/policies/activate", json={"overlay_ids": ["DIWALI-2026-FASHION"]})
    assert off.json()["live_overlays"] == ["DIWALI-2026-FASHION"]
    assert client.post("/policies/search", json=q).json()["overlay_id"] is None


def test_activate_before_ingest_is_404(client):
    r = client.post("/admin/policies/activate", json={"overlay_ids": ["ELEC-30D-EXAMPLE"]})
    assert r.status_code == 404
