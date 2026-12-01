"""O3 gate: the frozen 40-case eval set meets every target through the real graph.

    pytest eval -q

Rate targets are also asserted on the full 1,800 run when EVAL_FULL=1 (takes ~20 s).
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
