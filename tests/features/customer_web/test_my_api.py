"""The customer's browser API (/my): session cookie only, own cases only, customer view only."""

import pytest
from fastapi.testclient import TestClient

from app.features.c2_intake.classifier import ReasonClassifier, get_reason_classifier
from app.features.c3_status import handoff as ho
from app.features.c5_policy.service import PolicyService, get_policy_service
from app.main import app
from app.shared.case_store import get_case_store
from app.shared.deps import get_oms
from app.workflows.wiring import get_runner
from tests.features.c2_intake.test_classifier import FakeOpenAI
from tests.features.conftest import KEY, make_case

SECRET = "test-session-secret"
ME = "CUST-01284"                 # demo customer; ORD-004871 is their shirt, delivered
SHIRT = "ORD-004871"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
INTERNAL = ("risk", "route", "approval", "audit", "trace", "thread_id", "band", "signals")


@pytest.fixture
def wired(env, tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    prev_key, prev_secret = app.state.api_key, app.state.session_secret
    app.state.api_key, app.state.session_secret = KEY, SECRET
    svc = PolicyService(runtime_dir=tmp_path / "policies")
    app.dependency_overrides.update({
        get_case_store: lambda: env.store, get_oms: lambda: env.services.oms, get_runner: lambda: env.runner,
        get_policy_service: lambda: svc, ho.get_crm: lambda: env.services.crm,
        ho.get_summarizer: lambda: ho.Summarizer(client=None),
        get_reason_classifier: lambda: ReasonClassifier(client=FakeOpenAI({"reason_code": "size_fit"}), model="gpt-5-mini"),
    })
    yield env
    app.dependency_overrides.clear()
    app.state.api_key, app.state.session_secret = prev_key, prev_secret


def signed_in(customer=ME):
    c = TestClient(app)                                   # no API key: a browser
    assert c.post("/session", json={"customer_id": customer}).status_code == 201
    return c


@pytest.fixture
def me(wired):
    return signed_in()


def open_shirt(me):
    r = me.post("/my/returns", json={"order_id": SHIRT})
    assert r.status_code == 201, r.text
    return r.json()["case_id"]


def test_orders_carry_the_window_and_the_return_status(me):
    orders = {o["order_id"]: o for o in me.get("/my/orders").json()["orders"]}
    assert orders[SHIRT]["return_window"]["window_days"] and orders[SHIRT]["return"] is None
    assert all("payment_token" not in o for o in orders.values())
    cid = open_shirt(me)
    orders = {o["order_id"]: o for o in me.get("/my/orders").json()["orders"]}
    assert orders[SHIRT]["return"]["case_id"] == cid and orders[SHIRT]["return"]["status_tag"]["text"]


def test_full_journey_through_the_browser_api(me, wired):
    cid = open_shirt(me)
    assert me.post(f"/my/returns/{cid}/reason", json={"text": "Ordered M but it is way too loose"}).json() == {
        "case_id": cid, "reason": "size_fit", "source": "llm", "ask_chips": False}
    assert me.post(f"/my/returns/{cid}/condition", json={"condition": "tags_intact"}).status_code == 200
    assert me.post(f"/my/returns/{cid}/evidence", files={"photo": ("a.png", PNG, "image/png")}).json() == {
        "case_id": cid, "photos": 1}
    e = me.get(f"/my/returns/{cid}/eligibility").json()
    assert e["result"] in ("yes", "no") and e["clause"] and e["text"]
    slots = me.get(f"/my/returns/{cid}/slots").json()["slots"]
    assert slots
    body = me.post(f"/my/returns/{cid}/resolution", json={"type": "refund", "slot_id": slots[0]["slot_id"]}).json()
    assert body["case_id"] == cid and body["status"] != "open" and body["status_tag"]["text"]
    for key in INTERNAL:
        assert key not in body, key
    assert me.get(f"/my/returns/{cid}").json()["status"] == body["status"]
    h = me.post(f"/my/returns/{cid}/handoff", json={}).json()
    assert set(h) == {"handoff_id", "case_id", "message"}
    assert me.get("/my/notifications").json()["notifications"]
    wired.booker.wait()                                   # the pickup is booked on a background thread


def test_reopening_gives_the_existing_case(me):
    cid = open_shirt(me)
    r = me.post("/my/returns", json={"order_id": SHIRT})
    assert r.status_code == 409 and r.json()["detail"]["case_id"] == cid


def test_resolution_takes_no_amount(me):
    cid = open_shirt(me)
    assert me.post(f"/my/returns/{cid}/resolution", json={"type": "refund", "amount": 1}).status_code == 422


@pytest.mark.parametrize("method, path", [
    ("get", "/my/orders"), ("get", "/my/notifications"), ("post", "/my/returns"),
    ("get", "/my/returns/RET-004871"), ("post", "/my/returns/RET-004871/reason"),
    ("post", "/my/returns/RET-004871/condition"), ("post", "/my/returns/RET-004871/evidence"),
    ("get", "/my/returns/RET-004871/eligibility"), ("get", "/my/returns/RET-004871/slots"),
    ("post", "/my/returns/RET-004871/resolution"), ("post", "/my/returns/RET-004871/handoff"),
    ("post", "/my/returns/RET-004871/ask"),
])
def test_every_customer_route_needs_a_session_and_the_key_is_not_enough(wired, method, path):
    assert getattr(TestClient(app), method)(path).status_code == 401
    assert getattr(TestClient(app, headers={"X-API-Key": KEY}), method)(path).status_code == 401


def test_another_customers_case_looks_missing(me, wired, cheap_order):
    wired.add(make_case(cheap_order, case_id="RET-OTHER"))      # someone else's case
    assert cheap_order["customer_id"] != ME
    for method, path, kw in [("get", "/my/returns/RET-OTHER", {}),
                             ("post", "/my/returns/RET-OTHER/reason", {"json": {"chip": "other"}}),
                             ("post", "/my/returns/RET-OTHER/condition", {"json": {"condition": "opened"}}),
                             ("get", "/my/returns/RET-OTHER/eligibility", {}),
                             ("get", "/my/returns/RET-OTHER/slots", {}),
                             ("post", "/my/returns/RET-OTHER/resolution", {"json": {"type": "refund"}}),
                             ("post", "/my/returns/RET-OTHER/handoff", {"json": {}})]:
        r = getattr(me, method)(path, **kw)
        assert r.status_code == 404 and r.json()["detail"]["error"] == "case_not_found", path
    assert wired.store.get("RET-OTHER").reason == "changed_mind"   # untouched
    # another customer's order cannot be opened either
    assert me.post("/my/returns", json={"order_id": cheap_order["order_id"]}).status_code == 404


def test_photo_for_someone_elses_case_is_refused_before_any_file_is_written(me, wired, cheap_order, tmp_path):
    wired.add(make_case(cheap_order, case_id="RET-OTHER"))
    r = me.post("/my/returns/RET-OTHER/evidence", files={"photo": ("a.png", PNG, "image/png")})
    assert r.status_code == 404
    assert not (tmp_path / "evidence").exists()


def test_keyed_routes_are_unchanged(wired):
    keyed = TestClient(app, headers={"X-API-Key": KEY})
    assert keyed.post("/returns", json={"customer_id": ME, "order_id": SHIRT}).status_code == 201
    assert keyed.get("/returns/RET-004871").status_code == 200
    assert TestClient(app).get("/returns/RET-004871").status_code == 401   # still keyed for the browser


def test_web_pages_are_served_without_a_key(wired):
    c = TestClient(app)
    assert c.get("/web/").status_code == 200 and "CartNova" in c.get("/web/").text
    assert c.get("/web/shared/base.css").status_code == 200


def test_ask_answers_with_the_facts_and_needs_a_session(me, wired):
    from app.features.c5_policy.answer import CaseQuestionAnswerer, get_case_answerer
    app.dependency_overrides[get_case_answerer] = lambda: CaseQuestionAnswerer(client=None)
    cid = open_shirt(me)
    body = me.post(f"/my/returns/{cid}/ask", json={"question": "when will I get the refund?"}).json()
    assert body["facts"].startswith("Return started") and body["policy"] is None and body["offer_person"]
    assert TestClient(app).post(f"/my/returns/{cid}/ask", json={"question": "x"}).status_code == 401
    assert me.post(f"/my/returns/{cid}/ask", json={"question": ""}).status_code == 422


def test_side_by_side_view_and_policy_controls_are_served(wired):
    c = TestClient(app)
    page = c.get("/web/demo/")
    assert page.status_code == 200 and 'src="/web/shop/"' in page.text and 'src="/console-ui/"' in page.text
    shop = c.get("/web/shop/").text
    assert 'data-policy="sale-on"' in shop and 'data-policy="bad"' in shop and 'id="inject"' in shop
