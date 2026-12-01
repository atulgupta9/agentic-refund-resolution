"""C5 knowledge step in the case graph: evaluate (D1) -> knowledge (C5) -> risk.

Runs real cases through the graph on the in-process mock API (see tests/features/conftest.py).
"""

import dataclasses
from datetime import date

import pytest

from app.features.c5_policy.grounding import check_policy_quote
from app.features.c5_policy.schema import select_applicable
from app.features.c5_policy.service import PolicyService
from app.features.d1_eligibility.active import get_active_policy, set_active_policy
from app.features.d1_eligibility.policy_rules import Overlay
from app.shared.audit import memory_events
from app.shared.case import CaseStatus
from tests.features.conftest import _find_order, make_case


@pytest.fixture
def svc(env, tmp_path):
    s = PolicyService(runtime_dir=tmp_path / "policies")
    env.services.policies = lambda: s
    return s


def supplied(svc, order):
    """The clauses C5 would hand the policy-quote prompt for this order."""
    return select_applicable(svc.index.snapshot.chunks, date.fromisoformat(order["order_date"]),
                             order["category"], order["city_tier"], order["seller_type"])


def quote_answer(case):
    e = case.eligibility
    return {"customer_text": f"\"{e.text}\" {e.citation}",
            "citations": [{"chunk_id": None, "quote": e.text}], "grounded": True, "conflict": False}


def test_case_carries_the_verbatim_clause_and_policy_set(env, svc, cheap_order):
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    e = case.eligibility
    assert e.citation == f"[return_policy {e.policy_version} §{e.clause}]"
    assert e.policy_set == svc.index.snapshot.snapshot_id
    clause = svc.index.snapshot.clause(e.clause, date.fromisoformat(cheap_order["order_date"]),
                                       cheap_order["category"], cheap_order["city_tier"],
                                       cheap_order["seller_type"])
    assert e.text == clause.chunk.text                      # word for word from the PDF
    assert any(t.title == "Policy clause" for t in case.trace)
    assert case.status != CaseStatus.PENDING_RISK           # no conflict, normal routing
    ev = next(e for e in memory_events("RET-9001") if e["action"] == "Policy clause")
    assert ev["actor"] == "CODE" and ev["policy_set"] == e.policy_set and ev["conflict"] is False


def test_quote_on_the_case_passes_the_grounding_check(env, svc, cheap_order):
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    clauses = supplied(svc, cheap_order)
    answer = quote_answer(case)
    answer["citations"][0]["chunk_id"] = next(c.chunk_id for c in clauses
                                              if c.clause_id == case.eligibility.clause)
    assert not check_policy_quote(answer, clauses).blocked


def test_diwali_case_is_quoted_in_the_pdf_wording(env, svc):
    order = _find_order(lambda r: r["category"] == "Fashion" and r["seller_type"] == "first_party"
                        and "2026-10-20" <= r["order_date"] <= "2026-10-26")
    env.add(make_case(order, days=40))           # past the 30-day base window, inside Diwali's 45
    case = env.runner.start("RET-9001", "refund")
    assert case.eligibility.clause == "OV-DIWALI-2026-FASHION"
    # D1's built-in Diwali text is a paraphrase; the case now shows the PDF's Name line.
    assert case.eligibility.text == "Diwali Fest 2026: 45-day returns on Fashion and Footwear"
    assert case.eligibility.citation == "[sale_overlay DIWALI-2026-FASHION §OV-DIWALI-2026-FASHION]"


def test_clause_not_in_the_live_policy_set_goes_to_a_person(env, svc):
    """D1 was given an overlay that was never activated through C5: quote and decision disagree."""
    order = _find_order(lambda r: r["category"] == "Electronics" and r["seller_type"] == "first_party")
    placed = date.fromisoformat(order["order_date"])
    rogue = Overlay(overlay_id="NOT-IN-C5", categories=frozenset({"Electronics"}),
                    order_from=placed, order_to=placed, window_days=60, precedence=100,
                    text="An overlay C5 never activated.")
    current = get_active_policy()
    set_active_policy(dataclasses.replace(current, overlays=(*current.overlays, rogue)))

    env.add(make_case(order, days=20))
    case = env.runner.start("RET-9001", "refund")
    assert case.eligibility.clause == "OV-NOT-IN-C5"
    assert case.eligibility.citation is None and case.eligibility.policy_set
    assert case.status == CaseStatus.PENDING_RISK and case.route == "human_risk"
    assert env.runner.is_waiting_for_human("RET-9001")
    assert env.mock.state()["refunds"] == 0
    assert any(t.title == "Policy conflict" for t in case.trace)
    ev = next(e for e in memory_events("RET-9001") if e["action"] == "Policy clause")
    assert ev["conflict"] is True and ev["detail"] == "OV-NOT-IN-C5" and ev["citation"] is None


def _grounded_answer(svc, case, order):
    """The answer the policy-quote prompt should give for this case, built from the case."""
    clauses = supplied(svc, order)
    answer = quote_answer(case)
    answer["citations"][0]["chunk_id"] = next(c.chunk_id for c in clauses
                                              if c.clause_id == case.eligibility.clause)
    return answer, clauses


def _marker(c):
    return f"[{c.doc_id} {c.version} §{c.clause_id}]"


@pytest.mark.parametrize("tamper, reason", [
    # paraphrased quote
    (lambda a, e, sup, other: a["citations"][0].update(quote=e.text.replace("within", "inside")),
     "is not verbatim"),
    # quote pinned to a chunk the model was never given (another policy version)
    (lambda a, e, sup, other: a["citations"][0].update(chunk_id=other.chunk_id),
     "was not supplied"),
    # citation marker for a clause the model was never given
    (lambda a, e, sup, other: a.update(customer_text=f"\"{e.text}\" {_marker(other)}"),
     "does not match a supplied clause"),
    # window wording cited as the defect clause: supplied, but not what was quoted
    (lambda a, e, sup, other: a.update(customer_text=f"\"{e.text}\" " + _marker(
        next(c for c in sup if c.clause_id.endswith("-DEF-01")))),
     "does not quote"),
], ids=["paraphrase", "unsupplied-chunk", "unsupplied-marker", "wrong-clause-marker"])
def test_tampered_quote_on_a_real_case_is_blocked(env, svc, cheap_order, tamper, reason):
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    answer, clauses = _grounded_answer(svc, case, cheap_order)
    assert not check_policy_quote(answer, clauses).blocked  # untampered, it passes
    assert "within" in case.eligibility.text                # so the paraphrase really changes it
    ids = {c.chunk_id for c in clauses}
    other = next(c for c in svc.index.snapshot.chunks
                 if c.chunk_id not in ids and c.version != clauses[0].version)
    tamper(answer, case.eligibility, clauses, other)
    result = check_policy_quote(answer, clauses)
    assert result.blocked and result.route_to_human and result.safe_text is None
    assert any(reason in r for r in result.reasons), result.reasons


def test_ineligible_case_with_a_conflict_is_not_refused(env, svc):
    """D1 refuses on a clause C5 does not have: nobody is refused on it; a person decides."""
    order = _find_order(lambda r: r["category"] == "Electronics" and r["seller_type"] == "first_party")
    placed = date.fromisoformat(order["order_date"])
    rogue = Overlay(overlay_id="NOT-IN-C5", categories=frozenset({"Electronics"}),
                    order_from=placed, order_to=placed, window_days=1, precedence=100,
                    text="An overlay C5 never activated.")
    current = get_active_policy()
    set_active_policy(dataclasses.replace(current, overlays=(*current.overlays, rogue)))

    env.add(make_case(order, days=20))                      # day 20 of a 1-day window
    case = env.runner.start("RET-9001", "refund")
    assert case.eligibility.clause == "OV-NOT-IN-C5" and case.eligibility.citation is None
    assert case.eligibility.result == "no"
    assert case.status == CaseStatus.PENDING_RISK and case.status != CaseStatus.INELIGIBLE
    assert env.runner.is_waiting_for_human("RET-9001")
