"""T2-02 acceptance: an answer without a clause ID on each policy sentence is blocked in a test.

Synthetic cases pin the rule. The last tests use the real bundled policy PDFs through C5 and the
real clause for a real order, so the rule is checked against the wording the customer would see.
"""

import json
from datetime import date

import pytest

from app.features.c5_policy.schema import DocType, PolicyChunk, select_applicable
from app.features.c5_policy.service import PolicyService
from app.features.t2_guardrails.citation import check_cited_answer, split_sentences

CLAUSE = PolicyChunk(
    chunk_id="return_policy:v3:RP-v3-WIN-ELEC-FP:0", doc_id="return_policy",
    doc_type=DocType.RETURN_POLICY, version="v3",
    effective_from=date(2026, 7, 1), effective_to=None, clause_id="RP-v3-WIN-ELEC-FP",
    section_title="Return windows by category and seller", source_file="return_policy_v3.pdf",
    text="Electronics items sold by CartNova may be returned\nwithin 7 days of delivery.")
DEFECT = PolicyChunk(
    chunk_id="return_policy:v3:RP-v3-DEF-01:0", doc_id="return_policy",
    doc_type=DocType.RETURN_POLICY, version="v3",
    effective_from=date(2026, 7, 1), effective_to=None, clause_id="RP-v3-DEF-01",
    section_title="Defective items", source_file="return_policy_v3.pdf",
    text="Defective items may be returned within 30 days of delivery.")
QUOTE = "may be returned within 7 days of delivery."
MARK = "[return_policy v3 §RP-v3-WIN-ELEC-FP]"


def answer(text, citations=None):
    return json.dumps({
        "customer_text": text,
        "citations": citations if citations is not None
        else [{"chunk_id": CLAUSE.chunk_id, "quote": QUOTE}],
        "grounded": True, "conflict": False})


def test_every_sentence_cited_passes():
    r = check_cited_answer(answer(f"\"{QUOTE}\" {MARK}"), [CLAUSE])
    assert not r.blocked and r.safe_text


def test_uncited_first_sentence_blocks_even_when_the_quote_is_cited():
    r = check_cited_answer(answer(f"Your return is accepted. \"{QUOTE}\" {MARK}"), [CLAUSE])
    assert r.blocked and any("Your return is accepted." in x for x in r.reasons), r.reasons


def test_marker_after_a_claim_cites_that_claim():
    """The marker sits after the sentence it cites, as a separate fragment."""
    r = check_cited_answer(answer(f"Your return is accepted. {MARK} \"{QUOTE}\" {MARK}"), [CLAUSE])
    assert not r.blocked, r.reasons


def test_answer_with_no_clause_id_at_all_is_blocked():
    r = check_cited_answer(answer("Your return is accepted."), [CLAUSE])
    assert r.blocked and r.route_to_human and r.safe_text is None


def test_one_uncited_policy_sentence_blocks_the_whole_answer():
    """Two sentences cited correctly, one not: the answer is still blocked."""
    text = f"\"{QUOTE}\" {MARK} Your refund will be paid within 7 days. Thank you."
    r = check_cited_answer(answer(text), [CLAUSE])
    assert r.blocked and r.safe_text is None
    assert any("Your refund will be paid within 7 days." in x for x in r.reasons), r.reasons


def test_uncited_sentence_is_named_in_the_reasons():
    r = check_cited_answer(answer(f"Refund in 2 days. \"{QUOTE}\" {MARK}"), [CLAUSE])
    assert r.blocked
    assert any("Refund in 2 days." in x for x in r.reasons), r.reasons


def test_c5_check_still_applies_before_the_sentence_rule():
    """A marker that names a clause the answer does not quote is blocked by C5's check."""
    r = check_cited_answer(
        answer(f"\"{QUOTE}\" [return_policy v3 §RP-v3-DEF-01]", citations=[
            {"chunk_id": CLAUSE.chunk_id, "quote": QUOTE}]),
        [CLAUSE, DEFECT])
    assert r.blocked and any("does not quote" in x for x in r.reasons), r.reasons


def test_non_json_output_is_blocked():
    assert check_cited_answer("Your return is accepted.", [CLAUSE]).blocked


@pytest.mark.parametrize("text, expected", [
    ("A. B.", ["A.", "B."]),
    ("One. [return_policy v3 §X]", ["One. [return_policy v3 §X]"]),
    (f"Two. {MARK} Three.", [f"Two. {MARK}", "Three."]),
    ("", []),
])
def test_split_sentences(text, expected):
    assert split_sentences(text) == expected


@pytest.fixture(scope="module")
def real_policy(tmp_path_factory):
    return PolicyService(runtime_dir=tmp_path_factory.mktemp("t2_policies") / "policies")


def test_real_clause_with_its_own_marker_passes(real_policy):
    """Bundled policy PDF, real clause, real order date. Quote and citation from the live set."""
    chunks = real_policy.index.snapshot.chunks
    applicable = select_applicable(chunks, date(2026, 8, 1), "Fashion", "Tier1", "first_party")
    window = next(c for c in applicable if c.doc_type == DocType.RETURN_POLICY
                  and "window" in c.section_title.lower())
    marker = f"[{window.doc_id} {window.version} §{window.clause_id}]"
    ok = {"customer_text": f"\"{window.text}\" {marker}",
          "citations": [{"chunk_id": window.chunk_id, "quote": window.text}],
          "grounded": True, "conflict": False}
    assert not check_cited_answer(ok, applicable).blocked

    uncited = dict(ok, customer_text=f"Your return is accepted. \"{window.text}\" {marker}")
    r = check_cited_answer(uncited, applicable)
    assert r.blocked and any("Your return is accepted." in x for x in r.reasons), r.reasons
