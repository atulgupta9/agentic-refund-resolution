"""D1 unit tests: one behaviour per test, with clause ids taken from the policy PDFs."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.features.d1_eligibility import DEFAULT_POLICY_SET, EvalInput, evaluate
from app.features.d1_eligibility.policy_rules import PolicySet, PolicyVersion

DELIVERED = date(2026, 8, 10)


def make(**kw) -> EvalInput:
    base = dict(
        order_date=date(2026, 8, 5),
        delivery_date=DELIVERED,
        request_date=DELIVERED + timedelta(days=5),
        category="Fashion",
        seller_type="first_party",
        city_tier="Tier1",
        reason="changed_mind",
        condition="tags_intact",
    )
    base.update(kw)
    return EvalInput(**base)


def on_day(n: int, **kw) -> EvalInput:
    return make(request_date=DELIVERED + timedelta(days=n), **kw)


def test_v3_fashion_first_party_30_days():
    d = evaluate(make())
    assert (d.code, d.clause, d.window_days, d.policy_version) == ("eligible", "RP-v3-WIN-FASH-FP", 30, "v3")


def test_window_day_equal_to_limit_is_eligible_and_one_over_is_not():
    assert evaluate(on_day(30)).code == "eligible"
    assert evaluate(on_day(31)).code == "not_eligible_window"


def test_closes_on_is_delivery_plus_window():
    assert evaluate(make()).closes_on == DELIVERED + timedelta(days=30)


@pytest.mark.parametrize(
    "order_date,expected",
    [
        (date(2025, 12, 31), "v1"),
        (date(2026, 1, 1), "v2"),
        (date(2026, 6, 30), "v2"),
        (date(2026, 7, 1), "v3"),
    ],
)
def test_version_is_chosen_by_order_date(order_date, expected):
    assert evaluate(make(order_date=order_date)).policy_version == expected


def test_version_uses_order_date_not_request_date():
    d = evaluate(make(order_date=date(2026, 6, 30), request_date=date(2026, 9, 1), delivery_date=date(2026, 8, 20)))
    assert d.policy_version == "v2"


def test_order_before_any_version_raises():
    with pytest.raises(ValueError):
        evaluate(make(order_date=date(2024, 12, 31)))


@pytest.mark.parametrize(
    "version_date,seller,days",
    [
        (date(2025, 8, 1), "marketplace", 7),
        (date(2026, 3, 1), "marketplace", 10),
        (date(2026, 8, 1), "marketplace", 15),
    ],
)
def test_marketplace_fashion_window_by_version(version_date, seller, days):
    assert evaluate(make(order_date=version_date, seller_type=seller)).window_days == days


def test_region_extension_applies_in_v2_and_v3_only():
    assert evaluate(make(city_tier="Tier2")).window_days == 32
    assert evaluate(make(city_tier="Tier3")).window_days == 33
    assert evaluate(make(order_date=date(2025, 8, 1), city_tier="Tier3")).window_days == 15


def test_region_extension_does_not_apply_to_defects():
    d = evaluate(make(city_tier="Tier3", reason="defective_damaged"))
    assert (d.clause, d.window_days) == ("RP-v3-DEF-01", 30)


@pytest.mark.parametrize(
    "order_date,days",
    [(date(2025, 8, 1), 10), (date(2026, 3, 1), 20), (date(2026, 8, 1), 30)],
)
def test_defect_window_by_version(order_date, days):
    assert evaluate(make(order_date=order_date, reason="wrong_item")).window_days == days


def test_damaged_in_transit_condition_counts_as_defect_even_with_other_reason():
    d = evaluate(make(reason="wrong_item", condition="damaged_in_transit"))
    assert d.clause == "RP-v3-DEF-01"


def test_worn_item_refused_on_condition():
    d = evaluate(make(condition="used_worn"))
    assert (d.code, d.clause) == ("not_eligible_condition", "RP-v3-CON-01")


def test_worn_defective_item_is_not_refused_on_condition():
    assert evaluate(make(condition="used_worn", reason="defective_damaged")).code == "eligible"


def test_tags_removed_is_not_a_refusal():
    assert evaluate(make(condition="tags_removed")).code == "eligible"


def test_opened_beauty_item_refused_with_bea_clause():
    d = evaluate(make(category="Beauty", condition="opened"))
    assert (d.code, d.clause) == ("not_eligible_condition", "RP-v3-BEA-01")


def test_beauty_marketplace_never_returnable_even_on_day_zero():
    d = evaluate(on_day(0, category="Beauty", seller_type="marketplace", condition="unopened"))
    assert (d.code, d.clause, d.window_days) == ("not_eligible_window", "RP-v3-WIN-BEAU-MP", 0)


def test_beauty_marketplace_defect_is_returnable_under_def_clause():
    d = evaluate(make(category="Beauty", seller_type="marketplace", reason="defective_damaged"))
    assert (d.code, d.clause) == ("eligible", "RP-v3-DEF-01")


def test_warranty_for_late_electronics_manufacturing_defect():
    d = evaluate(on_day(60, category="Electronics", reason="defective_damaged"))
    assert (d.code, d.clause) == ("warranty_route", "WT-01")


def test_warranty_not_used_for_wrong_or_missing_item():
    for reason in ("wrong_item", "item_missing"):
        assert evaluate(on_day(60, category="Electronics", reason=reason)).code == "not_eligible_window"


def test_warranty_ends_after_365_days():
    assert evaluate(on_day(366, category="Electronics", reason="defective_damaged")).code == "not_eligible_window"


def test_warranty_only_for_electronics():
    assert evaluate(on_day(60, category="Home", reason="defective_damaged")).code == "not_eligible_window"


@pytest.mark.parametrize(
    "order_date,eligible",
    [(date(2026, 10, 19), False), (date(2026, 10, 20), True), (date(2026, 10, 26), True), (date(2026, 10, 27), False)],
)
def test_diwali_overlay_edges(order_date, eligible):
    # Delivered 2026-11-01, returned on day 40: inside 45 days only if the overlay applies.
    delivered = date(2026, 11, 1)
    d = evaluate(make(order_date=order_date, delivery_date=delivered, request_date=delivered + timedelta(days=40)))
    assert d.eligible is eligible
    if eligible:
        assert (d.clause, d.window_days, d.overlay_id) == ("OV-DIWALI-2026-FASHION", 45, "DIWALI-2026-FASHION")


def test_diwali_overlay_does_not_apply_to_electronics():
    d = evaluate(make(order_date=date(2026, 10, 22), category="Electronics"))
    assert d.overlay_id is None and d.window_days == 7


def test_hot_swapped_policy_set_changes_the_outcome_without_code_change():
    """Curveball: pass another PolicySet and the same input gets a new answer."""
    v3 = DEFAULT_POLICY_SET.versions[2]
    longer = replace(v3, windows={**v3.windows, ("Fashion", "FP"): 60})
    swapped = PolicySet(versions=(*DEFAULT_POLICY_SET.versions[:2], longer), overlays=DEFAULT_POLICY_SET.overlays)
    inp = on_day(45)
    assert evaluate(inp).code == "not_eligible_window"
    assert evaluate(inp, swapped).code == "eligible"


def test_to_case_eligibility_maps_warranty_to_no():
    d = evaluate(on_day(60, category="Electronics", reason="defective_damaged"))
    e = d.to_case_eligibility()
    assert (e.result, e.clause, e.policy_version) == ("no", "WT-01", "v3")


def test_decision_is_deterministic():
    assert evaluate(make()) == evaluate(make())
