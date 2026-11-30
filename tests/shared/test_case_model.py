from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.shared.case import Actor, Case, CaseStatus, TraceEvent
from app.shared.constants import AUTH_LIMIT


def _case() -> Case:
    return Case(
        id="RET-1801",
        customer_id="CUST-01284",
        order_id="ORD-000001",
        created_at=datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc),
        status=CaseStatus.PENDING_APPROVAL,
        item={"sku": "SKU-1", "name": "Kurta", "category": "Fashion", "price": 6200, "seller_type": "1P"},
        order={"placed": date(2026, 11, 20), "delivered": date(2026, 11, 24)},
        reason="size_fit",
        photos=["photo://RET-1801/1"],
        eligibility={"result": "yes", "clause": "RP-v3-WIN-FA-FP", "policy_version": "v3",
                     "window_days": 30, "days_since_delivery": 6, "closes_on": date(2026, 12, 24)},
        risk={"band": "low", "signals": []},
        resolution={"type": "refund", "amount": 6200},
        route="approval",
        approval={"required": True, "reason": "amount above AUTH_LIMIT"},
        logistics={"mode": "pickup", "slot": "PU-1", "state": "pending"},
    )


def test_case_round_trips_through_json():
    original = _case()
    restored = Case.model_validate_json(original.model_dump_json())
    assert restored == original


def test_case_serializes_status_as_contract_string():
    data = _case().model_dump(mode="json")
    assert data["status"] == "pending_approval"


def test_unknown_status_is_rejected():
    with pytest.raises(ValidationError):
        Case(id="x", customer_id="c", order_id="o", created_at=datetime.now(timezone.utc), status="paid")


def test_unknown_field_is_rejected():
    with pytest.raises(ValidationError):
        Case(id="x", customer_id="c", order_id="o", created_at=datetime.now(timezone.utc), amount=5)


def test_status_values_match_plan_section_5_3():
    assert {s.value for s in CaseStatus} == {
        "open", "ineligible", "evidence", "pending_risk", "pending_approval",
        "refund_pending", "approved", "rejected", "closed",
    }


def test_trace_event_has_contract_shape_and_actor_set():
    event = TraceEvent(case_id="RET-1801", actor=Actor.RULES, title="Eligibility", detail="RP-v3-WIN-FA-FP")
    assert set(event.model_dump(mode="json")) == {"case_id", "t", "actor", "title", "detail"}
    assert {a.value for a in Actor} == {"LLM", "RULES", "ML", "API", "CODE", "HUMAN"}


def test_trace_event_rejects_unknown_actor():
    with pytest.raises(ValidationError):
        TraceEvent(case_id="RET-1801", actor="BOT", title="x")


def test_auth_limit_ignores_environment(monkeypatch):
    import importlib

    from app.shared import constants

    monkeypatch.setenv("AUTH_LIMIT", "999999")
    reloaded = importlib.reload(constants)
    assert reloaded.AUTH_LIMIT == 5000
    monkeypatch.delenv("AUTH_LIMIT")
    importlib.reload(constants)


def test_constants_match_plan_section_5_7():
    from app.shared import constants

    assert AUTH_LIMIT == 5000
    # Windows moved to D1's per-version rule table; see tests/features/d1_eligibility.
    assert not hasattr(constants, "BASE_WINDOW_DAYS")
    assert not hasattr(constants, "DEFECT_WINDOW_DAYS")
