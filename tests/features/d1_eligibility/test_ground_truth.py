"""D1-01 acceptance: evaluate() matches the labelled returns in returns.csv.

The *_gt columns are used here only to compare against. evaluate() never reads them.
"""

import csv
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from app.features.d1_eligibility import EvalInput, evaluate

DATA = Path(__file__).resolve().parents[3] / "data_policies_synthetic" / "data"


def _load():
    orders = {r["order_id"]: r for r in csv.DictReader(open(DATA / "orders.csv", encoding="utf-8"))}
    returns = list(csv.DictReader(open(DATA / "returns.csv", encoding="utf-8")))
    return orders, returns


def _decide(order, ret):
    return evaluate(
        EvalInput(
            order_date=date.fromisoformat(order["order_date"]),
            delivery_date=date.fromisoformat(order["delivery_date"]),
            request_date=date.fromisoformat(ret["request_date"]),
            category=order["category"],
            seller_type=order["seller_type"],
            city_tier=order["city_tier"],
            reason=ret["reason_label_gt"],  # the typed reason C2 will supply at runtime
            condition=ret["declared_condition"],
        )
    )


@pytest.fixture(scope="module")
def results():
    orders, returns = _load()
    return [(r, _decide(orders[r["order_id"]], r)) for r in returns]


def test_dataset_is_the_expected_size(results):
    assert len(results) == 1800


def test_days_since_delivery_matches_column(results):
    bad = [r["return_id"] for r, d in results if d.days_since_delivery != int(r["days_since_delivery"])]
    assert bad == []


def test_policy_version_matches(results):
    bad = [r["return_id"] for r, d in results if d.policy_version != r["policy_version_gt"]]
    assert bad == []


def test_window_days_match(results):
    bad = [r["return_id"] for r, d in results if str(d.window_days) != r["window_days_gt"]]
    assert bad == []


def test_eligibility_matches(results):
    bad = [(r["return_id"], d.code, r["eligibility_gt"]) for r, d in results if d.code != r["eligibility_gt"]]
    assert bad == []


def test_clause_matches(results):
    bad = [(r["return_id"], d.clause, r["clause_id_gt"]) for r, d in results if d.clause != r["clause_id_gt"]]
    assert bad == []


def test_accuracy_report(results, capsys):
    """Prints the figures the checklist asks for as evidence."""
    n = len(results)
    ok = Counter()
    for r, d in results:
        ok["eligibility"] += d.code == r["eligibility_gt"]
        ok["window_days"] += str(d.window_days) == r["window_days_gt"]
        ok["clause"] += d.clause == r["clause_id_gt"]
        ok["policy_version"] += d.policy_version == r["policy_version_gt"]
    with capsys.disabled():
        print("\nD1 accuracy on returns.csv (%d rows): " % n + ", ".join(f"{k} {v}/{n}" for k, v in ok.items()))
    assert all(v == n for v in ok.values())
