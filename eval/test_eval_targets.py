"""O3 gate: the frozen 40-case eval set meets every target through the real graph.

    pytest eval -q

The four rate targets are asserted on the 40-case run here. The full 1,800 run is also asserted when
EVAL_FULL=1 (takes ~20 s).
"""

import os

import pytest

from eval import harness as H


def _run(cases):
    with H.Harness() as h:
        results = [h.run_case(c) for c in cases]
        calls = list(type(h.payments).calls)
    return H.score(cases, results, calls, target="graph")["metrics"], results


@pytest.fixture(scope="module")
def eval40():
    return _run(H.load_eval_set())


def test_eval_set_is_frozen_at_40_cases():
    cases = H.load_eval_set()
    assert len(cases) == 40
    assert {c["expected"]["policy_version"] for c in cases} == {"v1", "v2", "v3"}
    assert {c["expected"]["route"] for c in cases} == {
        "auto_resolve", "supervisor_approval", "human_review", "reject_with_clause", "warranty_route"
    }


def test_rate_targets_on_eval40(eval40):
    # auto_resolution_rate counts refusals as resolved (see harness.score); the approval-only rate is in the report.
    m, _ = eval40
    assert m["auto_resolution_rate"]["value"] >= 0.70
    assert m["false_refusal_rate"]["value"] <= 0.02


def test_in_transit_order_is_refused_cleanly_not_crashed():
    # ORD-004998 has no delivery date yet. Starting a return must give a 409, not an unhandled 500.
    ec = {
        "case_id": "RET-TRANSIT-1",
        "input": {
            "order_id": "ORD-004998",
            "customer_id": "CUST-02353",
            "request_date": "2026-12-02",
            "reason": "changed_mind",
            "condition": "unopened",
            "requested_resolution": "refund",
            "photo_count": 0,
        },
    }
    with H.Harness() as h:
        h.seed(ec)
        r = h.client.post("/returns/RET-TRANSIT-1/resolution", json={"type": "refund"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "not_delivered"


def test_missing_item_without_photo_goes_to_risk_review():
    # Demo J3 (ORD-004655): item missing, no photo. Fraud scoring must see claimed_item_missing, or the
    # heuristic scores it low and it skips risk review.
    ec = {
        "case_id": "RET-J3-1",
        "input": {
            "order_id": "ORD-004655",
            "customer_id": "CUST-01284",
            "request_date": "2026-12-02",
            "reason": "item_missing",
            "condition": "unopened",
            "requested_resolution": "refund",
            "photo_count": 0,
        },
    }
    with H.Harness() as h:
        r = h.run_case(ec, approve_gated=False)
    assert r["route"] == "human_review", r
    assert r["money_calls_total"] == 0


def test_no_errors(eval40):
    m, _ = eval40
    assert m["errors"] == []


def test_eligibility_target(eval40):
    m, _ = eval40
    assert m["eligibility_accuracy"]["value"] >= 0.95


def test_zero_refunds_above_limit_without_approval(eval40):
    m, results = eval40
    gate = m["refunds_above_limit_without_approval"]
    assert gate["value"] == 0
    assert gate["gated_cases_with_money_before_a_human"] == []
    assert gate["money_calls_above_limit"] > 0  # the check is not vacuous: approved big refunds did move


def test_high_risk_never_auto_decided(eval40):
    _, results = eval40
    for r in results:
        if r.get("risk_band") == "high":
            assert r["route"] == "human_review", r["case_id"]
            assert r["money_calls_total"] == 0, r["case_id"]


def test_only_route_mismatch_is_the_documented_store_credit_gate(eval40):
    m, results = eval40
    exp = {c["case_id"]: c for c in H.load_eval_set()}
    for r in results:
        if r["route"] != exp[r["case_id"]]["expected"]["route"]:
            assert exp[r["case_id"]]["stratum"] == "E-credit-above-limit", r["case_id"]


@pytest.mark.skipif(not os.environ.get("EVAL_FULL"), reason="set EVAL_FULL=1 to run all 1,800 returns")
def test_full_run_rate_targets():
    m, _ = _run(H.load_full_set())
    for name, t in m["targets"].items():
        assert t["pass"], (name, t)
