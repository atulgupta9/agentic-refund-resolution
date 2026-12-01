"""T1-01 acceptance: band high never auto-decides; route is human_risk.

The fraud tests run against an in-process copy of mock_api/ (the real server code), the same
way tests/clients does. The high-band cases come from data_policies_synthetic/data/returns.csv.
"""

import csv
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.clients.fraud import FraudClient, FraudScore
from app.features.t1_fraud.routing import assess_risk, may_auto_decide, route_for_risk
from app.shared.case import Case, CaseStatus
from app.shared.constants import RETURNS_90D_HUMAN_THRESHOLD
from mock_api.server import make_server

KEY = "test-key"
RETURNS_CSV = Path(__file__).resolve().parents[2] / "data_policies_synthetic" / "data" / "returns.csv"


@pytest.fixture
def mock_url():
    srv = make_server(host="127.0.0.1", port=0, api_key=KEY)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address[:2]
    yield f"http://{host}:{port}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def fraud(mock_url):
    client = FraudClient(base_url=mock_url, api_key=KEY)
    yield client
    client.close()


@pytest.fixture(scope="module")
def returns_rows():
    with RETURNS_CSV.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def new_case(case_id: str = "CASE-T1-TEST") -> Case:
    return Case(
        id=case_id,
        customer_id="CUST-TEST",
        order_id="ORD-TEST",
        created_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )


# ---- Pure routing rule --------------------------------------------------------------

@pytest.mark.parametrize("returns_90d", [0, 1, 4, 5, 12, 40])
def test_high_band_always_routes_to_human(returns_90d):
    assert route_for_risk("high", returns_90d) == "human_risk"


@pytest.mark.parametrize("band", ["low", "medium"])
def test_low_and_medium_auto_below_threshold(band):
    assert route_for_risk(band, RETURNS_90D_HUMAN_THRESHOLD - 1) == "auto"


@pytest.mark.parametrize("band", ["low", "medium"])
def test_five_returns_in_90_days_routes_to_human(band):
    assert route_for_risk(band, RETURNS_90D_HUMAN_THRESHOLD) == "human_risk"


@pytest.mark.parametrize("band", ["", "critical", "HIGH", None])
def test_unknown_band_fails_closed(band):
    assert route_for_risk(band, 0) == "human_risk"


def test_t1_never_returns_approval_route():
    for band in ("low", "medium", "high", "unknown"):
        for n in range(0, 10):
            assert route_for_risk(band, n) != "approval"


# ---- Against the mock fraud endpoint -------------------------------------------------

def test_every_high_band_return_in_dataset_routes_to_human(fraud, returns_rows):
    high_rows = [r for r in returns_rows if r["fraud_band"] == "high"]
    assert high_rows, "dataset should contain high-band returns"

    for row in high_rows:
        case = assess_risk(
            new_case(),
            fraud,
            return_id=row["return_id"],
            returns_90d=int(row["customer_returns_90d"]),
        )
        assert case.risk.band == "high", row["return_id"]
        assert case.route == "human_risk", row["return_id"]
        assert case.status == CaseStatus.PENDING_RISK, row["return_id"]
        assert may_auto_decide(case) is False, row["return_id"]


def test_low_band_return_auto_routes_and_keeps_status(fraud, returns_rows):
    row = next(
        r
        for r in returns_rows
        if r["fraud_band"] == "low" and int(r["customer_returns_90d"]) < RETURNS_90D_HUMAN_THRESHOLD
    )
    case = assess_risk(
        new_case(),
        fraud,
        return_id=row["return_id"],
        returns_90d=int(row["customer_returns_90d"]),
    )
    assert case.risk.band == "low"
    assert case.route == "auto"
    assert case.status == CaseStatus.OPEN
    assert may_auto_decide(case) is True


def test_unscored_return_uses_heuristic_and_says_so(fraud):
    # A return the dataset has not scored. The mock returns a heuristic stand-in.
    case = assess_risk(
        new_case(),
        fraud,
        returns_90d=12,
        amount_inr=40000,
        claimed_item_missing=True,
        declared_condition="worn",
        reason="item_missing",
        photo_count=0,
    )
    assert case.risk.band == "high"
    assert case.route == "human_risk"
    assert any("heuristic stand-in" in s for s in case.risk.signals)


def test_trace_records_score_and_route(fraud, returns_rows):
    row = next(r for r in returns_rows if r["fraud_band"] == "high")
    case = assess_risk(
        new_case(),
        fraud,
        return_id=row["return_id"],
        returns_90d=int(row["customer_returns_90d"]),
    )
    actors = [e.actor.value for e in case.trace]
    assert actors == ["ML", "RULES"]
    assert case.trace[1].detail.startswith("route human_risk")


# ---- The band is the contract --------------------------------------------------------

class _BandOnlyClient:
    """Stands in for the endpoint: the band says low, the score alone would say high."""

    def score(self, return_id=None, **features):
        return FraudScore(return_id=return_id, band="low", score=0.9, source="dataset")


def test_band_is_taken_from_endpoint_not_recomputed_from_score():
    case = assess_risk(new_case(), _BandOnlyClient(), returns_90d=0, return_id="RET-X")
    assert case.risk.band == "low"
    assert case.risk.score == 0.9
    assert case.route == "auto"


def test_may_auto_decide_is_false_without_a_fraud_step():
    case = new_case()
    assert may_auto_decide(case) is False


# ---- fail closed in the case graph's routing (T1-01) ---------------------------------------

@pytest.mark.parametrize("band", [None, "", "critical"])
def test_graph_routing_sends_a_missing_or_unknown_band_to_a_person(band):
    from app.workflows.return_case import decide_route

    route = decide_route(
        elig_code="eligible", band=band, returns_90d=0, ser_applies=False,
        resolution_type="refund", amount=1000,
    )
    assert route == "human_risk"


# ---- the scorer the case graph uses (services.py) -------------------------------------------

def test_graph_risk_scorer_flags_a_heuristic_score(fraud):
    from app.features.t1_fraud.routing import fraud_risk_scorer

    case = new_case("RET-NOT-IN-DATASET")
    case.reason = "item_missing"
    case.condition = "worn"
    risk = fraud_risk_scorer(fraud)(case, {"amount_inr": 40000}, 12)
    assert risk.band in ("low", "medium", "high")
    assert any("heuristic stand-in" in s for s in risk.signals)


def test_graph_risk_scorer_keeps_the_band_for_a_dataset_return(fraud, returns_rows):
    from app.features.t1_fraud.routing import fraud_risk_scorer

    row = next(r for r in returns_rows if r["fraud_band"] == "high")
    case = new_case(row["return_id"])
    case.reason = "item_missing"
    # The mock scores a dataset return by its id, so the order amount here does not change the band.
    risk = fraud_risk_scorer(fraud)(case, {"amount_inr": 1000}, int(row["customer_returns_90d"]))
    assert risk.band == "high"
    assert not any("heuristic stand-in" in s for s in risk.signals)
