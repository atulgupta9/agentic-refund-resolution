"""C5-04 hot-swap end to end with D1, and C5/D1 agreement on the policy PDFs.

The conftest's autouse fixture resets D1's active policy around every test, so
activating overlays here never leaks into D1's ground-truth tests.
"""

import re
from datetime import date, timedelta

import pytest

from app.features.c5_policy.schema import DocType
from app.features.c5_policy.service import PolicyRejected, PolicyService, UnknownOverlay
from app.features.d1_eligibility.active import get_active_policy
from app.features.d1_eligibility.evaluate import EvalInput, evaluate
from app.features.d1_eligibility.policy_rules import (
    DEFAULT_POLICY_SET,
    NOT_RETURNABLE,
    window_text,
)

ELEC = "overlays/sale_overlay_ELEC-30D_EXAMPLE.pdf"


@pytest.fixture
def svc(tmp_path):
    return PolicyService(runtime_dir=tmp_path / "policies")


def elec_return(order_day: str, days_after_delivery: int = 20) -> EvalInput:
    placed = date.fromisoformat(order_day)
    delivered = placed + timedelta(days=2)
    return EvalInput(order_date=placed, delivery_date=delivered,
                     request_date=delivered + timedelta(days=days_after_delivery),
                     category="Electronics", seller_type="first_party", city_tier="Tier1",
                     reason="changed_mind", condition="unopened")


def window_of(svc, d):
    o = {"order_id": "T", "order_date": d, "category": "Electronics",
         "seller_type": "first_party", "city_tier": "Tier1"}
    return svc.search(o)["window_clause"]["clause_id"]


# ---- C5-04: activate takes effect on the next request, in C5 and D1 --------------------------
def test_activate_sale_overlay_changes_quote_and_decision_without_restart(svc):
    inp = elec_return("2026-12-03")
    assert not evaluate(inp, get_active_policy()).eligible           # 7-day base window
    assert window_of(svc, "2026-12-03") == "RP-v3-WIN-ELEC-FP"

    svc.ingest(ELEC)
    assert window_of(svc, "2026-12-03") == "RP-v3-WIN-ELEC-FP"       # staged is not live
    state = svc.activate(["DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"])
    assert state["in_sync_with_d1"] and state["live_overlays"] == [
        "DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"]

    decision = evaluate(inp, get_active_policy())                     # next request
    assert decision.eligible and decision.clause == "OV-ELEC-30D-EXAMPLE"
    assert window_of(svc, "2026-12-03") == "OV-ELEC-30D-EXAMPLE"      # C5 quotes the same clause


@pytest.mark.parametrize("d", ["2026-11-30", "2026-12-08"])
def test_sale_overlay_does_not_leak_outside_its_window(svc, d):
    svc.ingest(ELEC)
    svc.activate(["DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"])
    assert not evaluate(elec_return(d), get_active_policy()).eligible
    assert window_of(svc, d) == "RP-v3-WIN-ELEC-FP"


def test_roll_back_restores_base_window(svc):
    svc.ingest(ELEC)
    svc.activate(["DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"])
    state = svc.activate(["DIWALI-2026-FASHION"])
    assert state["in_sync_with_d1"] and state["live_overlays"] == ["DIWALI-2026-FASHION"]
    assert not evaluate(elec_return("2026-12-03"), get_active_policy()).eligible
    assert window_of(svc, "2026-12-03") == "RP-v3-WIN-ELEC-FP"


def test_activate_unknown_overlay_changes_nothing(svc):
    before = svc.active()
    with pytest.raises(UnknownOverlay):
        svc.activate(["BAD-OVERLAY"])
    assert svc.active()["snapshot_id"] == before["snapshot_id"]
    assert get_active_policy() is DEFAULT_POLICY_SET


def test_failed_reload_keeps_previous_set_in_c5_and_d1(svc):
    live_id = svc.index.snapshot.snapshot_id
    svc.staged["BROKEN"] = [{"chunk_id": "x"}]       # bypasses ingest validation on purpose
    with pytest.raises(PolicyRejected):
        svc.activate(["BROKEN"])
    assert svc.index.snapshot.snapshot_id == live_id
    assert svc.live == ["DIWALI-2026-FASHION"]
    assert get_active_policy() is DEFAULT_POLICY_SET


# ---- D1-02 cross-check: D1's rule tables against the parsed PDFs ------------------------------
def _parsed(svc):
    return {c.clause_id: c for c in svc.index.snapshot.chunks}


@pytest.mark.parametrize("v", DEFAULT_POLICY_SET.versions, ids=lambda v: v.version)
def test_d1_windows_match_the_pdfs(svc, v):
    clauses = _parsed(svc)
    for (category, seller), days in v.windows.items():
        code = {"Fashion": "FASH", "Footwear": "FOOT", "Electronics": "ELEC",
                "Home": "HOME", "Beauty": "BEAU"}[category]
        c = clauses[f"RP-{v.version}-WIN-{code}-{seller}"]
        m = re.search(r"within (\d+) days", c.text)
        assert (int(m.group(1)) if m else NOT_RETURNABLE) == days, c.clause_id
        assert c.text == window_text(v.version, category, seller, days), c.clause_id
    m = re.search(r"within (\d+) days", clauses[f"RP-{v.version}-DEF-01"].text)
    assert int(m.group(1)) == v.defect_days


@pytest.mark.parametrize("v", DEFAULT_POLICY_SET.versions, ids=lambda v: v.version)
def test_d1_quoted_texts_are_verbatim_in_the_pdfs(svc, v):
    clauses = _parsed(svc)
    for kind, text in v.texts.items():
        assert text == clauses[f"RP-{v.version}-{kind}-01"].text, kind


def test_activated_overlay_text_is_verbatim_from_the_pdf(svc):
    svc.ingest(ELEC)
    svc.activate(["DIWALI-2026-FASHION", "ELEC-30D-EXAMPLE"])
    overlays = {c.version: c for c in svc.index.snapshot.chunks
                if c.doc_type == DocType.SALE_OVERLAY}
    for o in get_active_policy().overlays:
        assert o.text in overlays[o.overlay_id].text, o.overlay_id
