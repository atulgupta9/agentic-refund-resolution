"""Client tests against the mock enterprise APIs (S-06 acceptance).

Each test starts a fresh in-process copy of mock_api/ on an ephemeral port, so the tests do not
need port 8080 and do not share state. The mock is the real server code, not a stub.
"""

import csv
import threading
from pathlib import Path

import httpx
import pytest

from app.clients.base import MockApiError
from app.clients.crm import CrmClient
from app.clients.fraud import FraudClient
from app.clients.logistics import LogisticsClient
from app.clients.oms import OmsClient
from app.clients.payments import PaymentsClient
from app.clients.wms import WmsClient
from mock_api.server import make_server

KEY = "test-key"
DEMO_CUSTOMER = "CUST-01284"  # prototype customer; the mock overlay gives eight orders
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
def first_order(mock_url):
    with OmsClient(base_url=mock_url, api_key=KEY) as oms:
        return oms.customer_orders(DEMO_CUSTOMER)[0]


def _dataset_return_id() -> str:
    with RETURNS_CSV.open(newline="", encoding="utf-8") as f:
        return next(csv.DictReader(f))["return_id"]


def _mock_state(mock_url: str) -> dict:
    return httpx.get(f"{mock_url}/mock/state", headers={"X-API-Key": KEY}).json()


# ---- OMS -------------------------------------------------------------------

def test_oms_lists_eight_orders_for_demo_customer(mock_url):
    with OmsClient(base_url=mock_url, api_key=KEY) as oms:
        assert len(oms.customer_orders(DEMO_CUSTOMER)) == 8


def test_oms_order_detail_includes_payment_token(mock_url, first_order):
    with OmsClient(base_url=mock_url, api_key=KEY) as oms:
        detail = oms.order(first_order["order_id"])
    assert detail["order_id"] == first_order["order_id"]
    assert detail["payment_token"]


def test_oms_unknown_order_raises_mock_api_error(mock_url):
    with OmsClient(base_url=mock_url, api_key=KEY) as oms, pytest.raises(MockApiError) as err:
        oms.order("ORD-DOES-NOT-EXIST")
    assert err.value.status == 404


def test_wrong_api_key_is_rejected_with_401(mock_url):
    with OmsClient(base_url=mock_url, api_key="wrong-key") as oms, pytest.raises(MockApiError) as err:
        oms.customer_orders(DEMO_CUSTOMER)
    assert err.value.status == 401


def test_base_url_and_key_come_from_environment(monkeypatch):
    monkeypatch.setenv("MOCK_BASE_URL", "http://mock.example:9999")
    monkeypatch.setenv("MOCK_API_KEY", "env-key")
    with OmsClient() as oms:
        assert str(oms._http.base_url).rstrip("/") == "http://mock.example:9999"
        assert oms._http.headers["X-API-Key"] == "env-key"


# ---- CRM -------------------------------------------------------------------

def test_crm_profile_has_return_counts(mock_url):
    with CrmClient(base_url=mock_url, api_key=KEY) as crm:
        profile = crm.customer_profile(DEMO_CUSTOMER)
    assert profile["customer_id"] == DEMO_CUSTOMER
    assert "returns_last_90d" in profile


# ---- Fraud -----------------------------------------------------------------

def test_fraud_dataset_score_returns_band_contract(mock_url):
    with FraudClient(base_url=mock_url, api_key=KEY) as fraud:
        result = fraud.score(return_id=_dataset_return_id())
    assert result.source == "dataset"
    assert result.band in {"low", "medium", "high"}


def test_fraud_heuristic_score_for_unknown_return_is_labelled_heuristic(mock_url):
    with FraudClient(base_url=mock_url, api_key=KEY) as fraud:
        result = fraud.score(return_id="RET-NOT-IN-DATASET", amount_inr=6200, returns_90d=1)
    assert result.source == "heuristic"
    assert result.band in {"low", "medium", "high"}


def test_fraud_unknown_return_without_amount_is_rejected(mock_url):
    with FraudClient(base_url=mock_url, api_key=KEY) as fraud, pytest.raises(MockApiError) as err:
        fraud.score(return_id="RET-NOT-IN-DATASET")
    assert err.value.status == 422


# ---- Payments --------------------------------------------------------------

def test_refund_replay_with_same_key_creates_one_refund(mock_url, first_order):
    key = "idem-replay-1"
    args = dict(order_id=first_order["order_id"], amount_inr=100, payment_token=first_order["payment_token"])
    with PaymentsClient(base_url=mock_url, api_key=KEY) as pay:
        first = pay.create_refund(key, **args)
        second = pay.create_refund(key, **args)
    assert first["refund_id"] == second["refund_id"]
    assert _mock_state(mock_url)["refunds"] == 1


def test_refund_timeout_then_retry_with_same_key_is_not_duplicated(mock_url, first_order):
    """The failure drill at client level: 504 once, then the retry replays the first refund."""
    key = "idem-timeout-1"
    args = dict(order_id=first_order["order_id"], amount_inr=100, payment_token=first_order["payment_token"])
    httpx.post(f"{mock_url}/mock/control/payments-timeout", json={"armed": True},
               headers={"X-API-Key": KEY})
    with PaymentsClient(base_url=mock_url, api_key=KEY) as pay:
        with pytest.raises(MockApiError) as err:
            pay.create_refund(key, **args)
        assert err.value.status == 504
        assert err.value.code == "gateway_timeout"
        retry = pay.create_refund(key, **args)
    assert retry["refund_id"]
    assert _mock_state(mock_url)["refunds"] == 1


def test_store_credit_replay_with_same_key_is_idempotent(mock_url, first_order):
    key = "idem-credit-1"
    with PaymentsClient(base_url=mock_url, api_key=KEY) as pay:
        first = pay.create_credit(key, first_order["order_id"], 100)
        second = pay.create_credit(key, first_order["order_id"], 100)
    assert first == second


def test_refund_get_returns_refund_by_id(mock_url, first_order):
    with PaymentsClient(base_url=mock_url, api_key=KEY) as pay:
        refund = pay.create_refund(
            "idem-get-1", first_order["order_id"], 100, first_order["payment_token"]
        )
        fetched = pay.get_refund(refund["refund_id"])
    assert fetched["refund_id"] == refund["refund_id"]


# ---- WMS -------------------------------------------------------------------

def test_restock_grade_liquidate_is_accepted(mock_url):
    with WmsClient(base_url=mock_url, api_key=KEY) as wms:
        record = wms.post_restock_grade("RET-TEST-LIQ-1", "liquidate", sku="SKU-1")
    assert record["grade"] == "liquidate"
    assert record["return_id"] == "RET-TEST-LIQ-1"


# ---- Logistics -------------------------------------------------------------

def test_logistics_returns_three_slots(mock_url, first_order):
    with LogisticsClient(base_url=mock_url, api_key=KEY) as log:
        slots = log.slots(first_order["order_id"])
    assert len(slots) == 3


def test_pickup_is_pending_then_pollable(mock_url, first_order):
    with LogisticsClient(base_url=mock_url, api_key=KEY) as log:
        created = log.create_pickup("RET-TEST-PU-1", first_order["order_id"], "PU-1")
        assert created["status"] == "pending"
        polled = log.get_pickup(created["pickup_id"])
    assert polled["pickup_id"] == created["pickup_id"]
    assert polled["status"] in {"pending", "booked"}
