"""The LangGraph case graph for one return (ADR-2, ADR-3).

    evaluate -> knowledge -> risk -> route -+-> (not eligible)  END
                                            +-> announce_gate -> human_gate -+-> (rejected) END
                                            |                                +-> resolve
                                            +-> resolve -> logistics -> restock -> END

* `evaluate` is D1, pure code. `risk` is T1's score (band is the contract).
* `knowledge` is C5: it fetches the clause D1 cited from the live policy set and quotes it word
  for word. If that clause is not in force for the order, the case goes to a person, even when
  D1 said "not eligible": a refusal must quote a clause the live policy set backs.
* Routing is plain code. The model never decides eligibility, risk handling or money.
* `human_gate` is a LangGraph interrupt. The case pauses, checkpointed, until a supervisor resumes
  it through approve or reject. Only that resume path writes an approval onto the case.
* `resolve` is the only node that moves money. It re-checks the limit itself (money.py), so even a
  wrong edge here cannot release a refund above INR 5,000 without an approval.
"""

from __future__ import annotations

from typing import Any, Literal, Optional, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy, interrupt

from app.clients.base import MockApiError
from app.features.c5_policy.knowledge import apply_basis, policy_basis
from app.features.d1_eligibility.service import decide_for_case
from app.features.d2_resolution import messages
from app.features.d2_resolution.money import (
    needs_approval,
    record_decision,
    release_money,
)
from app.features.d3_logistics.booking import BookingRequest, mark_pending
from app.features.d3_logistics.restock import send_restock_grade
from app.shared.audit import audit
from app.shared.case import Actor, Case, CaseStatus, Item, OrderDates, Resolution
from app.shared.constants import RETURNS_90D_HUMAN_THRESHOLD
from app.shared.notify import notify
from app.shared.trace import add_trace
from app.workflows.services import Services

# Low on purpose: a looping graph must stop quickly with a safe outcome (T2-03 tests this).
RECURSION_LIMIT = 25

Route = Literal["human_risk", "reject", "approval", "auto"]


class CaseState(TypedDict, total=False):
    case: dict[str, Any]  # the Case object as JSON (never holds a payment token)
    returns_90d: int
    elig_code: str
    route: Route
    gate: str  # "approve" or "reject", set by the human gate
    policy_conflict: bool  # C5 could not find D1's clause in the live policy set


# ---- pure routing --------------------------------------------------------------------------


def decide_route(
    *,
    elig_code: str,
    band: Optional[str],
    returns_90d: int,
    ser_applies: bool,
    resolution_type: str,
    amount: int,
    policy_conflict: bool = False,
) -> Route:
    """Order matters. Risk first, so a high-risk case is never auto-decided, even a refusal.

    Checked against returns.csv `expected_route`: 1,793 of 1,800 match. The 7 that differ are store
    credit above the limit, which the plan gates and the labels do not (documented decision).
    """
    # C5: a decision on a clause the live policy set does not back is never auto-decided. This
    # comes before the reject check on purpose: a refusal must quote a clause that is in force, so
    # an ineligible case with a conflict waits for a person instead of being refused.
    if policy_conflict:
        return "human_risk"
    # Fail closed (T1-01): only a low or medium band can auto-decide. Missing or unknown bands go to a person.
    if band not in ("low", "medium") or (ser_applies and returns_90d >= RETURNS_90D_HUMAN_THRESHOLD):
        return "human_risk"
    if elig_code != "eligible":
        return "reject"
    if needs_approval(resolution_type, amount):
        return "approval"
    return "auto"


# ---- human decision payload ----------------------------------------------------------------


def parse_decision(value: Any) -> tuple[Literal["approve", "reject"], str, Optional[str]]:
    """Validate what a supervisor sends. Raises ValueError so a bad resume never changes the case."""
    if not isinstance(value, dict):
        raise ValueError("decision must be an object")
    decision = value.get("decision")
    by = value.get("by")
    reason = value.get("reason")
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be 'approve' or 'reject'")
    if not isinstance(by, str) or not by.strip():
        raise ValueError("a supervisor identity ('by') is required")
    if decision == "reject" and not (isinstance(reason, str) and reason.strip()):
        raise ValueError("a reason is required when rejecting")
    return decision, by.strip(), (reason.strip() if isinstance(reason, str) and reason.strip() else None)


# ---- graph ---------------------------------------------------------------------------------


def _load(state: CaseState) -> Case:
    return Case.model_validate(state["case"])


def _dump(case: Case) -> dict[str, Any]:
    return case.model_dump(mode="json")


def _transient(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
        return True
    return isinstance(exc, MockApiError) and exc.status >= 500


def build_graph(services: Services, checkpointer=None, node_retry_seconds: float = 0.5):
    s = services
    node_retry = RetryPolicy(max_attempts=3, initial_interval=node_retry_seconds, retry_on=_transient)

    def evaluate(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        order = s.oms.order(case.order_id)
        case.item = Item(
            sku=order["sku"],
            name=order["product_name"],
            category=order["category"],
            price=int(order["amount_inr"]),
            seller_type=order["seller_type"],
        )
        case.order = OrderDates(placed=order["order_date"], delivered=order.get("delivery_date") or None)
        policy = s.policy()
        decision = decide_for_case(case, order, policy)
        case.eligibility = decision.to_case_eligibility()
        add_trace(
            case,
            Actor.RULES,
            "Eligibility",
            f"{decision.code} · {decision.clause} · policy {decision.policy_version} · "
            f"day {decision.days_since_delivery} of {decision.window_days}",
        )
        audit(case.id, "RULES", "Eligibility decided", decision.clause, code=decision.code, policy=decision.policy_version)
        profile = s.crm.customer_profile(case.customer_id)
        s.save(case)
        return {
            "case": _dump(case),
            "elig_code": decision.code,
            "returns_90d": int(profile.get("returns_last_90d") or 0),
        }

    def knowledge(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        order = s.oms.order(case.order_id)
        basis = policy_basis(case, order, s.policies())
        apply_basis(case, basis)
        if basis.conflict:
            add_trace(case, Actor.CODE, "Policy conflict",
                      f"{basis.clause_id} is not in force in policy set {basis.policy_set}: sent to a person")
        else:
            add_trace(case, Actor.CODE, "Policy clause", f"{basis.citation} · policy set {basis.policy_set}")
        audit(case.id, "CODE", "Policy clause", basis.clause_id, citation=basis.citation,
              policy_set=basis.policy_set, conflict=basis.conflict)
        s.save(case)
        return {"case": _dump(case), "policy_conflict": basis.conflict}

    def risk(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        order = s.oms.order(case.order_id)
        assert s.risk is not None
        case.risk = s.risk(case, order, state["returns_90d"])
        add_trace(case, Actor.ML, "Fraud score", f"band {case.risk.band} · {', '.join(case.risk.signals)}")
        audit(case.id, "ML", "Risk band", str(case.risk.band))
        s.save(case)
        return {"case": _dump(case)}

    def route(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        assert case.item and case.order and case.risk and case.eligibility
        rtype = case.resolution.type if case.resolution and case.resolution.type else "refund"
        r = decide_route(
            elig_code=state["elig_code"],
            band=case.risk.band,
            returns_90d=state["returns_90d"],
            ser_applies=s.policy().for_order_date(case.order.placed).ser_applies,
            resolution_type=rtype,
            amount=case.item.price,
            policy_conflict=state.get("policy_conflict", False),
        )
        if r == "reject":
            case.status = CaseStatus.INELIGIBLE
            case.route = None
            add_trace(case, Actor.RULES, "Decision", f"not eligible · {case.eligibility.clause} quoted to the customer")
            notify(case.customer_id, case.id, f"Return {case.id} is not eligible: {case.eligibility.clause}")
        else:
            case.route = {"human_risk": "human_risk", "approval": "approval", "auto": "auto"}[r]
            add_trace(case, Actor.RULES, "Routing", f"route {r}")
        audit(case.id, "RULES", "Routed", r)
        s.save(case)
        return {"case": _dump(case), "route": r}

    def after_route(state: CaseState) -> str:
        return {"reject": END, "auto": "resolve"}.get(state["route"], "announce_gate")

    def announce_gate(state: CaseState) -> dict[str, Any]:
        # Side effects live here, not in human_gate: that node re-runs on resume.
        case = _load(state)
        assert case.item
        if state["route"] == "human_risk":
            case.status = CaseStatus.PENDING_RISK
            why = ("The policy set does not back the cited clause" if state.get("policy_conflict")
                   else "High-risk band or repeat returns")
            add_trace(case, Actor.RULES, "Routing", f"{why}: never auto-decided, sent to a person")
            notify(case.customer_id, case.id, messages.awaiting_review_notification(case.id))
        else:
            case.status = CaseStatus.PENDING_APPROVAL
            add_trace(case, Actor.RULES, "Routing", f"₹{case.item.price:,} is above the authority limit: waiting for a supervisor")
            notify(case.customer_id, case.id, messages.awaiting_approval_notification(case.id))
        if case.logistics and case.logistics.slot_id:
            add_trace(case, Actor.CODE, "Pickup held", "booking waits for the supervisor's decision")
        audit(case.id, "RULES", "Sent to human gate", state["route"])
        s.save(case)
        return {"case": _dump(case)}

    def human_gate(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        # Pauses here. The case is checkpointed. The value passed to Command(resume=...) comes back.
        value = interrupt(
            {
                "case_id": case.id,
                "kind": state["route"],
                "amount": case.item.price if case.item else None,
                "risk_band": case.risk.band if case.risk else None,
            }
        )
        decision, by, reason = parse_decision(value)
        record_decision(case, decision, by, reason)
        add_trace(case, Actor.HUMAN, f"Supervisor {decision}d" if decision == "approve" else "Supervisor rejected", f"{by}" + (f" · {reason}" if reason else ""))
        audit(case.id, "HUMAN", f"Supervisor {decision}", by, reason=reason)
        if decision == "reject":
            case.status = CaseStatus.REJECTED
            notify(case.customer_id, case.id, messages.rejected_notification(case.id, reason or ""))
        else:
            notify(case.customer_id, case.id, messages.approved_notification(case.id))
        s.save(case)
        return {"case": _dump(case), "gate": decision}

    def after_gate(state: CaseState) -> str:
        return "resolve" if state.get("gate") == "approve" else END

    def resolve(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        rtype = case.resolution.type if case.resolution and case.resolution.type else "refund"
        if rtype == "exchange":
            ex = s.oms.create_exchange(case.id, case.order_id)
            case.resolution = Resolution(type="exchange", amount=0)
            case.status = CaseStatus.APPROVED
            add_trace(case, Actor.API, "Exchange order created", f"POST /oms/exchanges · {ex['exchange_id']}")
            audit(case.id, "API", "Exchange created", ex["exchange_id"])
            s.save(case)
        else:
            kind: Literal["refund", "credit"] = "refund" if rtype == "refund" else "credit"
            release_money(case, kind, s.oms, s.payments, s.save, sleep=s.sleep, backoff=s.backoff)
        return {"case": _dump(case)}

    def logistics(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        if case.logistics and case.logistics.slot_id and case.logistics.state is None:
            mark_pending(case)
            s.save(case)  # durable before the booker reads it
            s.booker.request(BookingRequest(case.id, case.id, case.order_id, case.logistics.slot_id))
            audit(case.id, "CODE", "Pickup booking requested", case.logistics.slot_id)
        else:
            audit(case.id, "CODE", "Pickup step skipped", "no slot to book, or already requested")
        return {"case": _dump(case)}

    def restock(state: CaseState) -> dict[str, Any]:
        case = _load(state)
        grade = send_restock_grade(case, s.wms)  # every resolved return gets a grade
        audit(case.id, "API", "Restock grade sent", grade)
        s.save(case)
        return {"case": _dump(case)}

    g = StateGraph(CaseState)
    g.add_node("evaluate", evaluate)
    g.add_node("knowledge", knowledge, retry_policy=node_retry)
    g.add_node("risk", risk)
    g.add_node("route", route)
    g.add_node("announce_gate", announce_gate)
    g.add_node("human_gate", human_gate)
    g.add_node("resolve", resolve)  # no node retry: money.py retries with an idempotency key
    g.add_node("logistics", logistics, retry_policy=node_retry)
    g.add_node("restock", restock, retry_policy=node_retry)
    g.add_edge(START, "evaluate")
    g.add_edge("evaluate", "knowledge")
    g.add_edge("knowledge", "risk")
    g.add_edge("risk", "route")
    g.add_conditional_edges("route", after_route, ["announce_gate", "resolve", END])
    g.add_edge("announce_gate", "human_gate")
    g.add_conditional_edges("human_gate", after_gate, ["resolve", END])
    g.add_edge("resolve", "logistics")
    g.add_edge("logistics", "restock")
    g.add_edge("restock", END)
    return g.compile(checkpointer=checkpointer)


__all__ = ["build_graph", "decide_route", "parse_decision", "CaseState", "RECURSION_LIMIT", "Command"]
