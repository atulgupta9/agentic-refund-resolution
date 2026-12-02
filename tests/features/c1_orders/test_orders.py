"""C1-01: orders from the OMS mock; the return window comes from the server, not the browser."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.features.c1_orders.window import return_window
from app.features.c5_policy.service import PolicyService, get_policy_service
from app.features.d1_eligibility.active import get_active_policy
from app.main import app
from app.shared.deps import get_oms
from tests.features.conftest import _find_order

CUST = "CUST-01284"   # the prototype's demo customer (mock demo overlay)
OTHER = "CUST-00001"  # another demo customer, for the ownership checks
AS_OF = "2026-11-30"  # the prototype's "today"
SECRET = "test-session-secret"


@pytest.fixture
def client(env, tmp_path):
    previous_secret = app.state.session_secret
    app.state.session_secret = SECRET
    svc = PolicyService(runtime_dir=tmp_path / "policies")
    app.dependency_overrides[get_policy_service] = lambda: svc
    app.dependency_overrides[get_oms] = lambda: env.services.oms
    c = TestClient(app)
    assert c.post("/session", json={"customer_id": CUST}).status_code == 201   # browser sign-in
    yield c
    app.dependency_overrides.clear()
    app.state.session_secret = previous_secret


def orders_by_id(client, as_of=AS_OF):
    r = client.get(f"/customers/{CUST}/orders", params={"as_of": as_of})
    assert r.status_code == 200
    return {o["order_id"]: o for o in r.json()["orders"]}


def test_demo_customer_orders_match_the_mock(client, env):
    orders = orders_by_id(client)
    assert len(orders) == 8                               # 5 demo-overlay orders + 3 from the CSV
    assert {"ORD-004998", "ORD-004912", "ORD-004871", "ORD-004655", "ORD-004390"} <= set(orders)
    dates = [o["order_date"] for o in orders.values()]
    assert dates == sorted(dates, reverse=True)           # newest first, as the OMS returns them


def test_payment_token_never_reaches_the_browser(client):
    for o in orders_by_id(client).values():
        assert "payment_token" not in o
    assert "payment_token" not in client.get("/orders/ORD-004912").json()


def test_undelivered_order_has_no_window(client):
    assert orders_by_id(client)["ORD-004998"]["return_window"] is None


@pytest.mark.parametrize("order_id, days, closes, clause", [
    ("ORD-004871", 30, "2026-12-18", "RP-v3-WIN-FASH-FP"),   # Fashion, delivered 18 Nov
    ("ORD-004912", 7, "2026-12-03", "RP-v3-WIN-ELEC-FP"),    # Electronics, delivered 26 Nov
    ("ORD-004655", 15, "2026-12-05", "RP-v3-WIN-HOME-FP"),   # Home, delivered 20 Nov
    ("ORD-004390", 7, "2026-12-02", "RP-v3-WIN-BEAU-FP"),    # Beauty, delivered 25 Nov
])
def test_window_is_computed_from_the_policy(client, order_id, days, closes, clause):
    w = orders_by_id(client)[order_id]["return_window"]
    assert (w["window_days"], w["closes_on"], w["clause"]) == (days, closes, clause)
    assert w["open"] and w["policy_version"] == "v3"
    assert w["citation"] == f"[return_policy v3 §{clause}]"
    assert w["defect_window_days"] == 30


def test_window_closes_after_its_last_day(client):
    w = client.get("/orders/ORD-004912", params={"as_of": "2026-12-04"}).json()["return_window"]
    assert not w["open"] and w["days_left"] == -1
    w = client.get("/orders/ORD-004912", params={"as_of": "2026-12-03"}).json()["return_window"]
    assert w["open"] and w["days_left"] == 0


def test_tier_extension_and_not_returnable_come_from_the_rules():
    tier3 = _find_order(lambda r: r["category"] == "Fashion" and r["seller_type"] == "first_party"
                        and r["city_tier"] == "Tier3" and "2026-07-01" <= r["order_date"] < "2026-10-20")
    w = return_window(tier3, get_active_policy(), date(2026, 12, 1))
    assert w["window_days"] == 33                         # v3: 30 days + 3 for Tier 3
    beauty_mp = _find_order(lambda r: r["category"] == "Beauty" and r["seller_type"] == "marketplace")
    w = return_window(beauty_mp, get_active_policy(), date(2026, 12, 1))
    assert not w["returnable"] and not w["open"] and w["window_days"] == 0


def test_diwali_order_shows_the_sale_window():
    o = _find_order(lambda r: r["category"] == "Fashion" and r["seller_type"] == "first_party"
                    and "2026-10-20" <= r["order_date"] <= "2026-10-26")
    w = return_window(o, get_active_policy(), date(2026, 12, 1))
    assert (w["window_days"], w["overlay_id"], w["clause"]) == (45, "DIWALI-2026-FASHION",
                                                              "OV-DIWALI-2026-FASHION")


def test_unknown_customer_and_order_are_404(client):
    assert client.post("/session", json={"customer_id": "CUST-NOPE"}).status_code == 404
    assert client.get("/orders/ORD-NOPE").status_code == 404


def test_orders_need_a_session_not_the_api_key():
    c = TestClient(app)
    assert c.get(f"/customers/{CUST}/orders").status_code == 401
    assert c.get("/orders/ORD-004912").status_code == 401


def test_session_cookie_is_httponly_and_signed(env):
    previous = app.state.session_secret
    app.state.session_secret = SECRET
    app.dependency_overrides[get_oms] = lambda: env.services.oms
    try:
        r = TestClient(app).post("/session", json={"customer_id": CUST})
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        tampered = "x" + r.cookies["cn_session"][1:]
        assert TestClient(app, cookies={"cn_session": tampered}).get(f"/customers/{CUST}/orders").status_code == 401
    finally:
        app.dependency_overrides.clear()
        app.state.session_secret = previous


def test_session_is_refused_without_a_secret(env):
    previous = app.state.session_secret
    app.state.session_secret = None
    app.dependency_overrides[get_oms] = lambda: env.services.oms
    try:
        assert TestClient(app).post("/session", json={"customer_id": CUST}).status_code == 503
        assert TestClient(app).get(f"/customers/{CUST}/orders").status_code == 401
    finally:
        app.dependency_overrides.clear()
        app.state.session_secret = previous


def test_a_customer_cannot_read_another_customers_orders(client):
    assert client.get(f"/customers/{OTHER}/orders").status_code == 404
    other_order = _find_order(lambda r: r["customer_id"] == OTHER)["order_id"]
    assert client.get(f"/orders/{other_order}").status_code == 404   # same 404 as a missing order


def test_sign_out_clears_the_session(client):
    assert client.delete("/session").status_code == 204
    client.cookies.clear()
    assert client.get(f"/customers/{CUST}/orders").status_code == 401
