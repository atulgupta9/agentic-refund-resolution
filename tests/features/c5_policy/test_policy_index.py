"""C5-01 to C5-04 on the provided policies and data.

The policy PDFs in data_policies_synthetic/policies are parsed for every test
(into a temp folder), so these tests cover the parser as well as the index.
`*_gt` columns in returns.csv are used only to score.
"""

import csv
import json
from datetime import date

import pytest

from app.features.c5_policy.index import PolicyIndex
from app.features.c5_policy.pdf_ingest import HEADINGS, parse_pdf
from app.features.c5_policy.schema import (
    DocType,
    active_overlay,
    find_version_overlaps,
    select_applicable,
)
from app.features.c5_policy.service import POLICY_ROOT, PolicyRejected, PolicyService

DATA = POLICY_ROOT.parent / "data"


def load_csv(name):
    with open(DATA / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.fixture
def svc(tmp_path):
    return PolicyService(runtime_dir=tmp_path / "policies")


def order(d, category="Electronics", tier="Tier1", seller="first_party"):
    return (date.fromisoformat(d), category, tier, seller)


def ids(chunks):
    return {c.clause_id for c in chunks}


def chunks_of(svc):
    return svc.index.snapshot.chunks


# ---- C5-01 ingest with metadata ---------------------------------------------------------------
def test_parsed_counts_and_dates_come_from_the_files(svc):
    by_version = {}
    for c in chunks_of(svc):
        by_version.setdefault((c.doc_type, c.version), []).append(c)
    assert [len(by_version[(DocType.RETURN_POLICY, v)]) for v in ("v1", "v2", "v3")] == [16, 17, 17]
    v1 = by_version[(DocType.RETURN_POLICY, "v1")][0]
    v3 = by_version[(DocType.RETURN_POLICY, "v3")][0]
    assert (v1.effective_from, v1.effective_to) == (date(2025, 1, 1), date(2025, 12, 31))
    assert v3.effective_from == date(2026, 7, 1) and v3.effective_to is None
    assert len(chunks_of(svc)) == 60  # 50 return-policy, 3 warranty, 5 care guides, 2 Diwali


def test_no_heading_glued_onto_a_clause(svc):
    for c in chunks_of(svc):
        assert not any(c.text.endswith(" " + h) for h in HEADINGS), c.clause_id


def test_wrapped_cross_reference_stays_in_its_clause(svc):
    con = next(c for c in chunks_of(svc) if c.clause_id == "RP-v1-CON-01")
    assert "unless RP-v1-DEF-01 applies." in con.text
    assert sum(c.clause_id == "RP-v1-DEF-01" for c in chunks_of(svc)) == 1


def test_scope_from_clause_id(svc):
    c = next(c for c in chunks_of(svc) if c.clause_id == "RP-v2-WIN-FASH-MP")
    assert (c.category, c.seller_type, c.topic) == ("Fashion", "marketplace", "return_window")


def test_versions_have_no_overlaps_or_gaps(svc):
    assert find_version_overlaps(chunks_of(svc)) == []
    spans = sorted({(c.effective_from, c.effective_to) for c in chunks_of(svc)
                    if c.doc_type == DocType.RETURN_POLICY})
    for (_, end), (start, _) in zip(spans, spans[1:]):
        assert (start - end).days == 1


def test_startup_loads_only_allowlisted_overlays(svc):
    live = {c.version for c in chunks_of(svc) if c.doc_type == DocType.SALE_OVERLAY}
    assert live == {"DIWALI-2026-FASHION"}  # ELEC-30D and BAD never load at startup


# ---- C5-03 right version for each order date --------------------------------------------------
@pytest.mark.parametrize("d, version", [
    ("2025-07-01", "v1"), ("2025-12-31", "v1"), ("2026-01-01", "v2"), ("2026-03-15", "v2"),
    ("2026-06-30", "v2"), ("2026-07-01", "v3"), ("2026-10-19", "v3"), ("2026-11-15", "v3"),
])
def test_version_in_force_on_order_date(svc, d, version):
    cands = select_applicable(chunks_of(svc), *order(d, "Fashion"))
    assert {c.version for c in cands if c.doc_type == DocType.RETURN_POLICY} == {version}


def test_seller_and_category_pick_one_window_clause(svc):
    cands = select_applicable(chunks_of(svc), *order("2026-03-01", "Home", "Tier2", "marketplace"))
    assert [c.clause_id for c in cands if c.topic == "return_window"] == ["RP-v2-WIN-HOME-MP"]


def test_all_1800_returns_get_version_clause_and_overlay(svc):
    """C5-03 on every provided return, not only a sample: version, ground-truth clause, overlay."""
    orders = {o["order_id"]: o for o in load_csv("orders.csv")}
    returns = load_csv("returns.csv")
    assert len(returns) == 1800
    for r in returns:
        o = orders[r["order_id"]]
        cands = select_applicable(chunks_of(svc), *order(
            o["order_date"], o["category"], o["city_tier"], o["seller_type"]))
        assert {c.version for c in cands if c.doc_type == DocType.RETURN_POLICY} == {
            r["policy_version_gt"]}, r["return_id"]
        assert r["clause_id_gt"] in ids(cands), r["return_id"]
        if r["overlay_id_gt"]:
            assert [c.version for c in cands if c.doc_type == DocType.SALE_OVERLAY] == [
                r["overlay_id_gt"]], r["return_id"]


# ---- overlays supersede the window clause only -----------------------------------------------
def test_diwali_replaces_window_but_not_defect_clause(svc):
    cands = select_applicable(chunks_of(svc), *order("2026-10-22", "Fashion", "Tier2"))
    assert "OV-DIWALI-2026-FASHION" in ids(cands)
    assert "RP-v3-WIN-FASH-FP" not in ids(cands)
    assert {"RP-v3-DEF-01", "RP-v3-CON-01"} <= ids(cands)


@pytest.mark.parametrize("d, category, applies", [
    ("2026-10-19", "Fashion", False), ("2026-10-20", "Fashion", True),
    ("2026-10-26", "Footwear", True), ("2026-10-27", "Fashion", False),
    ("2026-10-22", "Electronics", False),
])
def test_diwali_window_and_scope(svc, d, category, applies):
    ov = active_overlay(chunks_of(svc), date.fromisoformat(d), category)
    assert (ov is not None) is applies
    if applies:
        assert ov.return_window_days == 45


def test_clause_lookup_only_returns_clauses_in_force(svc):
    snap = svc.index.snapshot
    args = order("2026-03-01", "Fashion")
    assert snap.clause("RP-v2-WIN-FASH-FP", *args).citation == "[return_policy v2 §RP-v2-WIN-FASH-FP]"
    assert snap.clause("RP-v3-WIN-FASH-FP", *args) is None


# ---- C5-02 bad overlay rejected visibly ---------------------------------------------------------
def test_bad_overlay_rejected_for_every_reason(svc):
    live_id = svc.index.snapshot.snapshot_id
    with pytest.raises(PolicyRejected) as e:
        svc.ingest("overlays/sale_overlay_BAD_example.pdf")
    text = " ".join(e.value.errors)
    for reason in ("missing field: precedence", "before effective_from", "known category",
                   "between 1 and 90"):
        assert reason in text, reason
    assert "BAD-OVERLAY" not in svc.staged
    assert svc.index.snapshot.snapshot_id == live_id


def test_ingest_refuses_paths_outside_the_policy_folder(svc):
    for bad in ("../data/orders.csv", "/etc/hosts", "return_policy_v1.pdf"):
        with pytest.raises(PolicyRejected):
            svc.ingest(bad)


def test_index_rejects_a_bad_file_dropped_in_by_hand(svc):
    """Even if someone copies the BAD overlay into the live folder, the reload rejects it."""
    index = PolicyIndex(svc.runtime)
    live_id = index.snapshot.snapshot_id
    bad = parse_pdf(POLICY_ROOT / "overlays" / "sale_overlay_BAD_example.pdf")
    (svc.runtime / "overlays" / "bad.json").write_text(json.dumps(bad))
    result = index.reload()
    assert not result.ok and index.snapshot.snapshot_id == live_id
