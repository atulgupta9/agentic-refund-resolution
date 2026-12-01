"""T3-01 acceptance: every step writes one row with actor, model, prompt, policy version, timestamp.

These tests need the local Postgres from infra/docker-compose.yml. Set DATABASE_URL, for example
  DATABASE_URL=postgresql://refund:refund_dev@localhost:5432/refunds
Each test runs in its own schema, which is dropped afterwards. Rows are never deleted by the
app, so the append-only triggers stay in force during the tests.
"""

import os
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.features.t3_audit.store import AuditStore, log_audit
from app.main import build_app
from app.shared.case import Actor

DATABASE_URL = os.environ.get("DATABASE_URL")
KEY = "test-service-key-123"

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="DATABASE_URL not set: T3-01 tests need the local Postgres (infra/docker-compose.yml)",
)


@pytest.fixture
def store():
    schema = f"t3_test_{uuid.uuid4().hex[:12]}"
    s = AuditStore(DATABASE_URL, schema=schema)
    s.ensure_schema()
    yield s
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def _log(store, case_id="CASE-1", step="fraud", actor="ML", **kwargs):
    defaults = dict(model="fraud-endpoint", prompt_version="p1.4", policy_version="v3",
                    inputs={"return_id": "RET-0014"}, outputs={"band": "high"})
    defaults.update(kwargs)
    return log_audit(store, case_id=case_id, step=step, actor=actor, **defaults)


def test_each_step_writes_one_row_with_required_fields(store):
    _log(store, step="intake", actor="LLM", model="gpt-model", prompt_version="intake-v2")
    _log(store, step="fraud", actor="ML")
    _log(store, step="route", actor="RULES", model=None)

    rows = store.for_case("CASE-1")
    assert [r["step"] for r in rows] == ["intake", "fraud", "route"]
    for r in rows:
        assert r["actor"] in {"LLM", "RULES", "ML", "API", "CODE", "HUMAN"}
        assert r["created_at"] is not None
        assert isinstance(r["inputs"], dict)
        assert isinstance(r["outputs"], dict)
    assert rows[0]["model"] == "gpt-model"
    assert rows[0]["prompt_version"] == "intake-v2"
    assert rows[0]["policy_version"] == "v3"


def test_rows_are_ordered_and_scoped_to_their_case(store):
    _log(store, case_id="CASE-A", step="a1")
    _log(store, case_id="CASE-B", step="b1")
    _log(store, case_id="CASE-A", step="a2")

    assert [r["step"] for r in store.for_case("CASE-A")] == ["a1", "a2"]
    assert [r["step"] for r in store.for_case("CASE-B")] == ["b1"]
    assert store.for_case("CASE-NONE") == []


def test_update_is_refused_and_row_is_unchanged(store):
    _log(store, step="fraud")
    with pytest.raises(psycopg.Error, match="append-only"):
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute(f"UPDATE {store._table} SET step = 'tampered'")
    assert store.for_case("CASE-1")[0]["step"] == "fraud"


def test_delete_is_refused_and_row_remains(store):
    _log(store, step="fraud")
    with pytest.raises(psycopg.Error, match="append-only"):
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute(f"DELETE FROM {store._table}")
    assert len(store.for_case("CASE-1")) == 1


def test_truncate_is_refused(store):
    _log(store, step="fraud")
    with pytest.raises(psycopg.Error, match="append-only"):
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute(f"TRUNCATE {store._table}")
    assert len(store.for_case("CASE-1")) == 1


def test_unknown_actor_is_refused_in_code_and_by_the_table(store):
    with pytest.raises(ValueError):
        _log(store, actor="BOT")
    with pytest.raises(psycopg.Error):
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute(
                f"INSERT INTO {store._table} (case_id, step, actor) VALUES ('C', 's', 'BOT')"
            )


def test_card_number_in_inputs_is_redacted_before_storing(store):
    _log(store, inputs={"note": "customer card 4111 1111 1111 1111"}, outputs={})
    stored = store.for_case("CASE-1")[0]["inputs"]["note"]
    assert "4111" not in stored
    assert "[REDACTED:card]" in stored


def test_api_secret_in_outputs_is_redacted_before_storing(store):
    _log(store, outputs={"header": "X-API-Key: live-secret-abc123"})
    stored = store.for_case("CASE-1")[0]["outputs"]["header"]
    assert "live-secret-abc123" not in stored


def test_ensure_schema_is_safe_to_run_twice(store):
    store.ensure_schema()
    _log(store, step="still-works")
    assert store.for_case("CASE-1")[0]["step"] == "still-works"


# ---- GET /audit ----------------------------------------------------------------------

def test_get_audit_returns_events_for_case(store):
    _log(store, step="intake", actor="LLM")
    _log(store, step="fraud", actor="ML")
    client = TestClient(build_app(KEY, audit_store=store))

    response = client.get("/audit", params={"case_id": "CASE-1"}, headers={"X-API-Key": KEY})
    assert response.status_code == 200
    body = response.json()
    assert body["case_id"] == "CASE-1"
    assert [e["step"] for e in body["events"]] == ["intake", "fraud"]


def test_get_audit_needs_the_api_key(store):
    client = TestClient(build_app(KEY, audit_store=store))
    assert client.get("/audit", params={"case_id": "CASE-1"}).status_code == 401


def test_get_audit_requires_case_id(store):
    client = TestClient(build_app(KEY, audit_store=store))
    response = client.get("/audit", headers={"X-API-Key": KEY})
    assert response.status_code == 422


def test_get_audit_without_store_is_503():
    client = TestClient(build_app(KEY, audit_store=None))
    response = client.get("/audit", params={"case_id": "CASE-1"}, headers={"X-API-Key": KEY})
    assert response.status_code == 503
    assert response.json()["error"] == "audit_store_not_configured"


def test_get_audit_database_failure_is_503_with_no_db_detail():
    bad = AuditStore("postgresql://nobody:not-the-password@127.0.0.1:1/none", schema="public")
    client = TestClient(build_app(KEY, audit_store=bad))
    response = client.get("/audit", params={"case_id": "CASE-1"}, headers={"X-API-Key": KEY})
    assert response.status_code == 503
    assert response.json()["error"] == "audit_unavailable"
    assert "not-the-password" not in response.text
    assert "127.0.0.1" not in response.text


def test_actor_enum_matches_plan_section_5_4():
    assert {a.value for a in Actor} == {"LLM", "RULES", "ML", "API", "CODE", "HUMAN"}


# ---- every graph step writes one row (T3-01) -----------------------------------------------

def test_every_graph_step_of_a_refund_writes_one_audited_row(store, env, cheap_order):
    from app.features.t3_audit.sink import store_sink
    from app.shared.audit import reset_audit_sink, set_audit_sink
    from tests.features.conftest import make_case

    set_audit_sink(store_sink(store))
    try:
        env.add(make_case(cheap_order))
        case = env.runner.start("RET-9001", "refund")
    finally:
        reset_audit_sink()

    rows = store.for_case("RET-9001")
    steps = [r["step"] for r in rows]
    # Auto refund path: request, eligibility, risk, route, money, pickup skip, restock.
    for expected in ["Resolution requested", "Eligibility decided", "Risk band", "Routed",
                     "refund issued", "Pickup step skipped", "Restock grade sent"]:
        assert expected in steps, f"missing audit step: {expected}"
    assert len(rows) >= 7
    assert case.status.value == "approved"

    eligibility = next(r for r in rows if r["step"] == "Eligibility decided")
    assert eligibility["policy_version"] in ("v1", "v2", "v3")
    assert eligibility["actor"] == "RULES"
    assert all(r["created_at"] is not None and r["actor"] in {"LLM", "RULES", "ML", "API", "CODE", "HUMAN"} for r in rows)


def test_app_lifespan_writes_audit_events_to_the_store(store):
    from app.shared import audit as audit_mod

    with TestClient(build_app(KEY, audit_store=store)):
        audit_mod.audit("CASE-LIFE", "CODE", "probe", "written during the app lifespan")

    assert [r["step"] for r in store.for_case("CASE-LIFE")] == ["probe"]
    # After shutdown the in-memory sink is back, so later tests do not touch the database.
    audit_mod.audit("CASE-LIFE", "CODE", "after shutdown")
    assert len(store.for_case("CASE-LIFE")) == 1
    assert audit_mod.memory_events("CASE-LIFE")[-1]["action"] == "after shutdown"
    audit_mod.clear_memory_events()
