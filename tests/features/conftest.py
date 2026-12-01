"""Shared fixtures for D1 to D3 tests: a real in-process mock API, real clients, and a case factory."""

from __future__ import annotations

import csv
import threading
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.clients.crm import CrmClient
from app.clients.fraud import FraudClient
from app.clients.logistics import LogisticsClient
from app.clients.oms import OmsClient
from app.clients.payments import PaymentsClient
from app.clients.wms import WmsClient
from app.features.d1_eligibility.active import reset_active_policy
from app.features.d3_logistics.booking import InlineBooker
from app.shared import audit as audit_mod
from app.shared import notify as notify_mod
from app.shared.case import Case, Risk
from app.shared.case_store import InMemoryCaseStore
from app.workflows.runner import CaseRunner
from app.workflows.services import Services
from mock_api.server import make_server

KEY = "test-key"
DATA = Path(__file__).resolve().parents[2] / "data_policies_synthetic" / "data"


class MockApi:
    def __init__(self, url: str):
        self.url = url

    def state(self) -> dict:
        return httpx.get(f"{self.url}/mock/state", headers={"X-API-Key": KEY}).json()

    def arm_timeout(self) -> None:
        r = httpx.post(f"{self.url}/mock/control/payments-timeout", json={"armed": True}, headers={"X-API-Key": KEY})
        assert r.status_code == 200

    def refund(self, refund_id: str) -> dict:
        return httpx.get(f"{self.url}/payments/refunds/{refund_id}", headers={"X-API-Key": KEY}).json()


@pytest.fixture
def mock(monkeypatch):
    srv = make_server(host="127.0.0.1", port=0, api_key=KEY)
    t = threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True)
    t.start()
    host, port = srv.server_address[:2]
    yield MockApi(f"http://{host}:{port}")
    srv.shutdown()
    srv.server_close()


@pytest.fixture(autouse=True)
def _clean_globals():
    reset_active_policy()
    audit_mod.clear_memory_events()
    notify_mod.clear_memory_notifications()
    yield
    reset_active_policy()


def _find_order(pred) -> dict:
    with open(DATA / "orders.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["delivery_date"] and row["status"] == "delivered" and pred(row):
                return row
    raise AssertionError("no order matches the test predicate in orders.csv")


def find_orders(pred, limit: int) -> list[dict]:
    out: list[dict] = []
    with open(DATA / "orders.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["delivery_date"] and row["status"] == "delivered" and pred(row):
                out.append(row)
                if len(out) == limit:
                    break
    return out


@pytest.fixture(scope="session")
def cheap_order() -> dict:
    """Fashion, first party, Tier 1, under INR 5,000: eligible for 3 days after delivery in any version."""
    return _find_order(
        lambda r: r["category"] == "Fashion"
        and r["seller_type"] == "first_party"
        and r["city_tier"] == "Tier1"
        and 500 <= int(r["amount_inr"]) <= 4000
    )


@pytest.fixture(scope="session")
def pricey_order() -> dict:
    """First party, above INR 5,000, not Beauty."""
    return _find_order(
        lambda r: r["seller_type"] == "first_party" and r["category"] != "Beauty" and int(r["amount_inr"]) > 5000
    )


class RecordingStore(InMemoryCaseStore):
    """Remembers every status a case was saved with, in order."""

    def __init__(self):
        super().__init__()
        self.statuses: dict[str, list[str]] = {}

    def save(self, case: Case) -> None:
        super().save(case)
        history = self.statuses.setdefault(case.id, [])
        if not history or history[-1] != case.status.value:
            history.append(case.status.value)


class FakeCrm:
    def __init__(self, returns_90d: int = 0):
        self.returns_90d = returns_90d

    def customer_profile(self, customer_id: str) -> dict:
        return {"customer_id": customer_id, "returns_last_90d": self.returns_90d}


def make_case(order: dict, case_id: str = "RET-9001", reason: str = "changed_mind", condition: str = "tags_intact", days: int = 3) -> Case:
    delivered = datetime.fromisoformat(order["delivery_date"]).date()
    created = datetime.combine(delivered + timedelta(days=days), dtime(10, 0), tzinfo=timezone.utc)
    return Case(
        id=case_id,
        customer_id=order["customer_id"],
        order_id=order["order_id"],
        created_at=created,
        reason=reason,
        condition=condition,
    )


class Env:
    """Everything a D2 or D3 test needs, wired together."""

    def __init__(self, mock: MockApi, store: RecordingStore, services: Services, runner: CaseRunner, booker: InlineBooker):
        self.mock, self.store, self.services, self.runner, self.booker = mock, store, services, runner, booker

    def add(self, case: Case) -> Case:
        self.store.save(case)
        return case


def build_env(mock: MockApi, *, returns_90d: int = 0, band: str | None = "low", payments=None, checkpointer=None) -> Env:
    store = RecordingStore()
    common = dict(base_url=mock.url, api_key=KEY)
    logistics = LogisticsClient(**common)
    booker = InlineBooker(logistics, store, poll_seconds=0.05, max_wait_seconds=10.0)
    risk = None
    if band is not None:
        risk = lambda case, order, n: Risk(band=band, score=None, signals=[f"{n} returns in the last 90 days"])  # noqa: E731
    services = Services(
        store=store,
        oms=OmsClient(**common),
        crm=FakeCrm(returns_90d),
        payments=payments or PaymentsClient(**common),
        wms=WmsClient(**common),
        logistics=logistics,
        fraud=FraudClient(**common),
        booker=booker,
        risk=risk,
        sleep=lambda s: None,
        backoff=(0.0, 0.0, 0.0),
    )
    runner = CaseRunner(services, checkpointer=checkpointer, node_retry_seconds=0.01)
    return Env(mock, store, services, runner, booker)


@pytest.fixture
def env(mock) -> Env:
    return build_env(mock)
