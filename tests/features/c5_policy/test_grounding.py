"""Tests for the policy-quote grounding check (C5, feeds T2-02).
Done-when: "Ungrounded answer blocked in test"."""
import json
from datetime import date

import pytest

from app.features.c5_policy.grounding import check_policy_quote
from app.features.c5_policy.schema import DocType, PolicyChunk

# RP-v3-WIN-ELEC-FP from return_policy_v3.pdf. The line break mimics PDF wrapping.
CLAUSE = PolicyChunk(
    chunk_id="return_policy:v3:RP-v3-WIN-ELEC-FP:0", doc_id="return_policy",
    doc_type=DocType.RETURN_POLICY, version="v3",
    effective_from=date(2026, 7, 1), effective_to=None, clause_id="RP-v3-WIN-ELEC-FP",
    section_title="Return windows by category and seller", source_file="return_policy_v3.pdf",
    text="Electronics items sold by CartNova may be returned\nwithin 7 days of delivery.")
QUOTE = "may be returned within 7 days of delivery."


def answer(**overrides):
    base = {"customer_text": f"Your return is accepted. \"{QUOTE}\" "
                             "[return_policy v3 §RP-v3-WIN-ELEC-FP]",
            "citations": [{"chunk_id": CLAUSE.chunk_id, "quote": QUOTE}],
            "grounded": True, "conflict": False}
    base.update(overrides)
    return json.dumps(base)


def test_grounded_answer_passes():
    r = check_policy_quote(answer(), [CLAUSE])
    assert not r.blocked and not r.route_to_human and r.safe_text


@pytest.mark.parametrize("output, reason", [
    ("Sure! You can return it within 30 days.", "not valid JSON"),
    (json.dumps(["x"]), "not a JSON object"),
    (json.dumps({"customer_text": "hi"}), "schema"),
    (answer(grounded=False), "could not ground"),
    (answer(conflict=True), "conflict"),
    (answer(customer_text=""), "empty"),
    (answer(citations=[]), "no citations"),
    # Invented quote: the clause says 7 days, the model claims 30.
    (answer(citations=[{"chunk_id": CLAUSE.chunk_id,
                        "quote": "Items may be returned within 30 days."}]),
     "not verbatim"),
    (answer(citations=[{"chunk_id": "return_policy:v1:RP-v1-WIN-ELEC-FP:0",
                        "quote": QUOTE}]), "not supplied"),
    (answer(customer_text="Your return is accepted."), "no [doc_id"),
    (answer(customer_text=f"\"{QUOTE}\" [return_policy v1 §RP-v1-WIN-ELEC-FP]"),
     "does not match a supplied clause"),
])
def test_ungrounded_answer_blocked(output, reason):
    r = check_policy_quote(output, [CLAUSE])
    assert r.blocked and r.route_to_human and r.safe_text is None
    assert any(reason in x for x in r.reasons), r.reasons


DEFECT = PolicyChunk(
    chunk_id="return_policy:v3:RP-v3-DEF-01:0", doc_id="return_policy",
    doc_type=DocType.RETURN_POLICY, version="v3",
    effective_from=date(2026, 7, 1), effective_to=None, clause_id="RP-v3-DEF-01",
    section_title="Defective items", source_file="return_policy_v3.pdf",
    text="Defective items may be returned within 30 days of delivery.")


def test_marker_must_name_a_clause_the_answer_quotes():
    """Both clauses were supplied, but the window quote is cited as the defect clause."""
    r = check_policy_quote(answer(customer_text=f"\"{QUOTE}\" [return_policy v3 §RP-v3-DEF-01]"),
                           [CLAUSE, DEFECT])
    assert r.blocked and any("does not quote" in x for x in r.reasons), r.reasons


def test_quote_is_case_sensitive():
    r = check_policy_quote(answer(citations=[
        {"chunk_id": CLAUSE.chunk_id, "quote": QUOTE.upper()}]), [CLAUSE])
    assert r.blocked
