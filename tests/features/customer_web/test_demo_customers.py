"""The sign-in picker's demo customers (mock_api/demo_overlay.json): each one shows its journey.

Return windows run from today, so where the outcome depends on the date, the test reads D1's
eligibility preview first and expects the matching outcome.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.clients.crm import CrmClient
from app.clients.fraud import FraudClient
from app.features.t1_fraud.routing import fraud_risk_scorer
from tests.features.conftest import KEY
from tests.features.customer_web.test_my_api import signed_in
from tests.features.customer_web.test_my_api import wired as _wired  # noqa: F401  (fixture)


@pytest.fixture
def wired(_wired):
    """As the demo runs: the mock's real CRM history and the real fraud score, not the test fakes."""
    _wired.services.crm = CrmClient(base_url=_wired.mock.url, api_key=KEY)
    _wired.services.risk = fraud_risk_scorer(FraudClient(base_url=_wired.mock.url, api_key=KEY))
    return _wired


def journey(c, order_id, chip, condition, resolution="refund"):
    r = c.post("/my/returns", json={"order_id": order_id})
    assert r.status_code == 201, r.text
    cid = r.json()["case_id"]
    assert c.post(f"/my/returns/{cid}/reason", json={"chip": chip}).status_code == 200
    assert c.post(f"/my/returns/{cid}/condition", json={"condition": condition}).status_code == 200
    preview = c.get(f"/my/returns/{cid}/eligibility").json()
    slot = c.get(f"/my/returns/{cid}/slots").json()["slots"][0]["slot_id"]
    done = c.post(f"/my/returns/{cid}/resolution", json={"type": resolution, "slot_id": slot}).json()
    return preview, done


@pytest.mark.parametrize("customer, orders", [
    ("CUST-01284", 8), ("CUST-09001", 1), ("CUST-09002", 2), ("CUST-09003", 2), ("CUST-09004", 2)])
def test_every_demo_customer_can_sign_in(wired, customer, orders):
    body = signed_in(customer).get("/my/orders").json()
    assert body["customer_id"] == customer and len(body["orders"]) == orders


def test_kabir_shoes_auto_refund(wired):
    preview, done = journey(signed_in("CUST-09001"), "ORD-010501", "size_fit", "tags_intact")
    assert done["status"] == ("approved" if preview["result"] == "yes" else "ineligible")
    wired.booker.wait()


def test_arjun_laptop_waits_for_a_supervisor(wired):
    preview, done = journey(signed_in("CUST-09002"), "ORD-010502", "defective_damaged", "opened")
    assert done["status"] == ("pending_approval" if preview["result"] == "yes" else "ineligible")


@pytest.mark.parametrize("order_id, chip, condition", [
    ("ORD-010503", "size_fit", "tags_intact"),             # an ordinary, eligible return
    ("ORD-010504", "item_missing", "unopened"),            # and a missing-item claim
])
def test_vikram_repeat_returner_always_goes_to_a_specialist(wired, order_id, chip, condition):
    """11 returns in 90 days: never auto-decided, eligible or not (risk is checked first)."""
    _, done = journey(signed_in("CUST-09003"), order_id, chip, condition)
    assert done["status"] == "pending_risk", done["status_tag"]
    assert wired.store.get(done["case_id"]).risk.band == "high"          # history alone scores high
    assert wired.mock.state()["refunds"] == 0


@pytest.mark.parametrize("order_id, chip, condition, clause_part", [
    ("ORD-010505", "changed_mind", "opened", "-"),          # opened Beauty (BEA), or the window once past it
    ("ORD-010506", "changed_mind", "unopened", "WIN-HOME"),  # delivered 9 Sep: window long closed
])
def test_neha_is_refused_with_the_clause(wired, order_id, chip, condition, clause_part):
    _, done = journey(signed_in("CUST-09004"), order_id, chip, condition)
    assert done["status"] == "ineligible"
    assert clause_part in done["eligibility"]["clause"] and done["eligibility"]["text"] in done["status_tag"]["text"]


@pytest.mark.xfail(strict=True, reason=(
    "Known bug (for O1/D2): a photo uploaded while the case is paused for evidence is lost on resume. "
    "Resume writes back the case from the LangGraph checkpoint, which predates the upload; "
    "o1_console._keep_evidence_requests keeps the evidence request but not case.photos (nor traces "
    "added while paused). Remove this mark once the resume path keeps them."))
def test_evidence_photo_survives_the_supervisors_approval(wired):
    """Request evidence (console), upload (shop), approve (console): the photo stays on the case."""
    from tests.features.customer_web.test_my_api import PNG
    keyed = TestClient(app, headers={"X-API-Key": KEY})
    me = signed_in("CUST-09003")
    _, done = journey(me, "ORD-010503", "size_fit", "tags_intact")
    cid = done["case_id"]
    assert done["status"] == "pending_risk"
    r = keyed.post(f"/console/cases/{cid}/decision",
                   json={"decision": "request_evidence", "by": "meera.nair", "reason": "Photo of the tags, please"})
    assert r.status_code == 200, r.text
    assert me.get(f"/my/returns/{cid}").json()["status"] == "evidence"
    assert me.post(f"/my/returns/{cid}/evidence", files={"photo": ("t.png", PNG, "image/png")}).status_code == 201
    r = keyed.post(f"/console/cases/{cid}/decision", json={"decision": "approve", "by": "meera.nair"})
    assert r.status_code == 200, r.text
    case = wired.store.get(cid)
    assert case.status.value == "approved"
    assert len(case.photos) == 1, "the photo added while paused was lost on resume"
    assert any(t.title == "Evidence received" for t in case.trace)
    wired.booker.wait()
