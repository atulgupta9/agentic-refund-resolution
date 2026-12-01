"""D2-01, D2-02, D2-03 acceptance: the human gate, the limit in code, and safe retries."""

import httpx
import pytest

from app.clients.payments import PaymentsClient
from app.features.d2_resolution.money import ApprovalRequired, release_money
from app.shared.case import Approval, CaseStatus, Resolution
from app.shared.constants import AUTH_LIMIT
from app.shared.notify import memory_notifications
from app.workflows.return_case import decide_route, parse_decision
from app.workflows.runner import RunnerError
from tests.features.conftest import KEY, build_env, make_case

SUP = {"decision": "approve", "by": "Meera Nair"}


# ---- D2-01: refund above the limit pauses at the interrupt and calls no payment -------------


def test_refund_above_limit_pauses_and_calls_no_payment(env, pricey_order):
    assert int(pricey_order["amount_inr"]) > AUTH_LIMIT
    env.add(make_case(pricey_order))
    case = env.runner.start("RET-9001", "refund")
    assert case.status == CaseStatus.PENDING_APPROVAL
    assert case.route == "approval"
    assert env.runner.is_waiting_for_human("RET-9001")
    assert env.mock.state()["refunds"] == 0  # nothing reached the payments partner


def test_pending_case_tells_the_customer_it_is_awaiting_approval(env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    texts = [m["text"] for m in memory_notifications(pricey_order["customer_id"])]
    assert any("awaiting approval" in t for t in texts)


def test_store_credit_above_limit_is_also_gated(env, pricey_order):
    env.add(make_case(pricey_order))
    case = env.runner.start("RET-9001", "credit")
    assert case.status == CaseStatus.PENDING_APPROVAL
    assert env.mock.state()["credits"] == 0


def test_store_credit_under_limit_is_issued_through_the_credits_endpoint(env, cheap_order):
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "credit")
    assert case.status == CaseStatus.APPROVED
    assert case.resolution.type == "credit" and case.resolution.amount == int(cheap_order["amount_inr"])
    assert env.mock.state()["credits"] == 1 and env.mock.state()["refunds"] == 0


def test_store_credit_above_limit_is_issued_after_approval(env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "credit")
    case = env.runner.resume("RET-9001", SUP)
    assert case.status == CaseStatus.APPROVED
    assert env.mock.state()["credits"] == 1


def test_exchange_is_never_gated(env, pricey_order):
    env.add(make_case(pricey_order))
    case = env.runner.start("RET-9001", "exchange")
    assert case.status == CaseStatus.APPROVED
    assert case.resolution.type == "exchange" and case.resolution.amount == 0
    assert env.mock.state()["exchanges"] == 1 and env.mock.state()["refunds"] == 0


# ---- the limit holds even if everything upstream is wrong -----------------------------------


def _unapproved_case(env, order, approval=None):
    case = env.add(make_case(order))
    case.approval = approval
    case.resolution = Resolution(type="refund", amount=1)
    return case


@pytest.mark.parametrize(
    "approval",
    [
        None,
        Approval(),  # empty record
        Approval(required=True, by="Meera", decision=None),  # no decision
        Approval(required=True, by="Meera", decision="reject"),  # a rejection is not an approval
        Approval(required=True, by="   ", decision="approve"),  # blank identity
        Approval(required=True, by="Meera", decision="approve"),  # no timestamp
    ],
)
def test_release_money_refuses_above_limit_without_a_valid_approval(env, pricey_order, approval):
    case = _unapproved_case(env, pricey_order, approval)
    with pytest.raises(ApprovalRequired):
        release_money(case, "refund", env.services.oms, env.services.payments, env.services.save)
    assert env.mock.state()["refunds"] == 0


def test_amount_comes_from_the_oms_not_the_case(env, pricey_order):
    from app.features.d2_resolution.money import record_decision

    case = _unapproved_case(env, pricey_order)
    record_decision(case, "approve", "Meera Nair", None)
    result = release_money(case, "refund", env.services.oms, env.services.payments, env.services.save)
    assert result.amount == int(pricey_order["amount_inr"]) != 1
    assert env.mock.refund(result.reference)["amount_inr"] == int(pricey_order["amount_inr"])


def test_payment_token_never_lands_on_the_case_or_trace(env, cheap_order):
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    assert cheap_order["payment_token"] not in case.model_dump_json()


# ---- D2-03: approve and reject resume the paused graph --------------------------------------


def test_approve_completes_the_refund(env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    case = env.runner.resume("RET-9001", SUP)
    assert case.status == CaseStatus.APPROVED
    assert case.approval.decision == "approve" and case.approval.by == "Meera Nair" and case.approval.at
    assert env.mock.state()["refunds"] == 1
    assert not env.runner.is_waiting_for_human("RET-9001")


def test_reject_sets_rejected_and_records_the_reason(env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    case = env.runner.resume("RET-9001", {"decision": "reject", "by": "Meera Nair", "reason": "Photo does not match"})
    assert case.status == CaseStatus.REJECTED
    assert case.approval.decision == "reject" and case.approval.reason == "Photo does not match"
    assert env.mock.state()["refunds"] == 0
    assert any("not approved" in m["text"] for m in memory_notifications(pricey_order["customer_id"]))


@pytest.mark.parametrize(
    "payload",
    [
        {"decision": "approve", "by": ""},
        {"decision": "approve"},
        {"decision": "maybe", "by": "Meera"},
        {"decision": "reject", "by": "Meera"},  # reject needs a reason
        "approve",
    ],
)
def test_invalid_decision_is_refused_and_the_case_keeps_waiting(env, pricey_order, payload):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    with pytest.raises(RunnerError) as err:
        env.runner.resume("RET-9001", payload)
    assert err.value.status == 422
    assert env.runner.is_waiting_for_human("RET-9001")
    assert env.mock.state()["refunds"] == 0


def test_cannot_approve_a_case_that_is_not_waiting(env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    with pytest.raises(RunnerError) as err:
        env.runner.resume("RET-9001", SUP)
    assert err.value.code == "not_waiting" and err.value.status == 409
    assert env.mock.state()["refunds"] == 1  # the auto refund stays single


def test_approving_twice_does_not_refund_twice(env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund")
    env.runner.resume("RET-9001", SUP)
    with pytest.raises(RunnerError):
        env.runner.resume("RET-9001", SUP)
    assert env.mock.state()["refunds"] == 1


def test_paused_case_resumes_on_a_new_graph_instance_sharing_the_checkpointer(mock, pricey_order):
    """Restart stand-in: a fresh graph and runner pick the case up from the checkpoint alone."""
    from langgraph.checkpoint.memory import InMemorySaver

    saver = InMemorySaver()
    first = build_env(mock, checkpointer=saver)
    first.add(make_case(pricey_order))
    first.runner.start("RET-9001", "refund")
    second = build_env(mock, checkpointer=saver)
    second.store.save(first.store.get("RET-9001"))  # the case table survives a restart too
    case = second.runner.resume("RET-9001", SUP)
    assert case.status == CaseStatus.APPROVED
    assert mock.state()["refunds"] == 1


# ---- D2-02: a timed-out refund is retried with the same key and never duplicated -------------


def test_timeout_then_retry_gives_exactly_one_refund(mock, cheap_order):
    env = build_env(mock)
    env.add(make_case(cheap_order))
    mock.arm_timeout()
    case = env.runner.start("RET-9001", "refund")
    assert case.status == CaseStatus.APPROVED
    assert mock.state()["refunds"] == 1  # the lost response was replayed, not repeated
    seen = env.store.statuses["RET-9001"]
    assert "refund_pending" in seen and seen.index("refund_pending") < seen.index("approved")
    assert any("attempt 1" in e.title for e in case.trace) and any("attempt 2" in e.title for e in case.trace)


def test_pending_message_never_says_failed(mock, cheap_order):
    env = build_env(mock)
    env.add(make_case(cheap_order))
    mock.arm_timeout()
    env.runner.start("RET-9001", "refund")
    texts = " ".join(m["text"] for m in memory_notifications(cheap_order["customer_id"])).lower()
    assert "pending" in texts and "confirmed" in texts
    assert "fail" not in texts
    from app.features.d2_resolution import messages

    assert "fail" not in (messages.REFUND_PENDING_BODY + messages.REFUND_PENDING_WHEN).lower()


class AlwaysTimesOut(PaymentsClient):
    """A payments partner that never answers."""

    def create_refund(self, *a, **k):
        raise httpx.ReadTimeout("no response")


def test_retries_run_out_then_case_stays_pending_and_redrive_issues_one_refund(mock, cheap_order):
    env = build_env(mock, payments=AlwaysTimesOut(base_url=mock.url, api_key=KEY))
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    assert case.status == CaseStatus.REFUND_PENDING
    assert mock.state()["refunds"] == 0
    env.services.payments = PaymentsClient(base_url=mock.url, api_key=KEY)  # partner recovers
    case = env.runner.retry_money("RET-9001")
    assert case.status == CaseStatus.APPROVED
    assert mock.state()["refunds"] == 1


def test_retry_money_refuses_a_case_that_is_not_pending(env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    with pytest.raises(RunnerError) as err:
        env.runner.retry_money("RET-9001")
    assert err.value.code == "not_pending"


# ---- routing -------------------------------------------------------------------------------


def _route(**kw):
    base = dict(elig_code="eligible", band="low", returns_90d=0, ser_applies=True, resolution_type="refund", amount=1000)
    base.update(kw)
    return decide_route(**base)


def test_route_table():
    assert _route() == "auto"
    assert _route(amount=AUTH_LIMIT) == "auto"  # the limit itself is allowed
    assert _route(amount=AUTH_LIMIT + 1) == "approval"
    assert _route(amount=AUTH_LIMIT + 1, resolution_type="exchange") == "auto"
    assert _route(band="high") == "human_risk"
    assert _route(band="medium") == "auto"
    assert _route(elig_code="not_eligible_window") == "reject"
    assert _route(elig_code="warranty_route") == "reject"


def test_high_risk_is_never_auto_rejected_or_auto_approved():
    assert _route(band="high", elig_code="not_eligible_window") == "human_risk"
    assert _route(band="high", amount=100) == "human_risk"


def test_five_returns_in_90_days_goes_to_a_person_except_under_v1():
    assert _route(returns_90d=5) == "human_risk"
    assert _route(returns_90d=4) == "auto"
    assert _route(returns_90d=9, ser_applies=False) == "auto"  # v1 has no repeat-returns clause


def test_high_band_case_waits_for_a_person_then_resolves_on_approval(mock, cheap_order):
    env = build_env(mock, band="high")
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    assert case.status == CaseStatus.PENDING_RISK and case.route == "human_risk"
    assert mock.state()["refunds"] == 0
    case = env.runner.resume("RET-9001", SUP)
    assert case.status == CaseStatus.APPROVED and mock.state()["refunds"] == 1


def test_ineligible_return_is_refused_with_its_clause_and_no_money_moves(env, cheap_order):
    env.add(make_case(cheap_order, days=400))
    case = env.runner.start("RET-9001", "refund")
    assert case.status == CaseStatus.INELIGIBLE
    assert case.eligibility.result == "no" and case.eligibility.clause.startswith("RP-")
    assert env.mock.state()["refunds"] == 0


def test_parse_decision_accepts_only_valid_payloads():
    assert parse_decision({"decision": "approve", "by": " Meera "}) == ("approve", "Meera", None)
    assert parse_decision({"decision": "reject", "by": "M", "reason": " no "}) == ("reject", "M", "no")
    with pytest.raises(ValueError):
        parse_decision({"decision": "approve", "by": None})


def test_start_twice_is_refused(env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    with pytest.raises(RunnerError) as err:
        env.runner.start("RET-9001", "refund")
    assert err.value.code == "already_started"
    assert env.mock.state()["refunds"] == 1


def test_start_needs_a_reason(env, cheap_order):
    case = make_case(cheap_order)
    case.reason = None
    env.add(case)
    with pytest.raises(RunnerError) as err:
        env.runner.start("RET-9001", "refund")
    assert err.value.code == "reason_missing"
