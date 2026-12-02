"""O1 supervisor console API (plan §5.5): GET /console/queue, GET /console/cases/{id},
POST /console/cases/{id}/decision, plus POST /console/demo/seed for the live demo.

The console never sends an amount and never releases money itself. Approve and reject go through
D2's CaseRunner.resume, the same path as POST /returns/{id}/approve, so the INR 5,000 check in
money.py still runs in code after the supervisor's approval (ADR-3).

request_evidence keeps the case paused at the human gate. It records the request, tells the customer
what to send, and sets the status to `evidence`. The supervisor can approve or reject later; the
graph is still waiting at the same gate.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.features.d2_resolution.router import runner_error
from app.features.o2_observability.tracing import project_name, runs_for_case, tracing_enabled
from app.shared.audit import audit
from app.shared.case import Actor, Case, CaseStatus
from app.shared.notify import notify
from app.shared.trace import add_trace
from app.workflows.runner import CaseRunner, RunnerError
from app.workflows.wiring import get_runner

router = APIRouter(tags=["o1-console"])

WAITING = (CaseStatus.PENDING_APPROVAL, CaseStatus.PENDING_RISK, CaseStatus.EVIDENCE)
DECIDED = (CaseStatus.APPROVED, CaseStatus.REJECTED, CaseStatus.CLOSED, CaseStatus.INELIGIBLE, CaseStatus.REFUND_PENDING)


def _all_cases(runner: CaseRunner) -> list[Case]:
    store = runner.services.store
    lister = getattr(store, "all", None)
    if lister is None:
        raise HTTPException(501, {"error": "store_cannot_list", "message": "this case store cannot list cases"})
    return lister()


def _amount(c: Case) -> Optional[int]:
    if c.resolution and c.resolution.amount is not None:
        return c.resolution.amount
    return c.item.price if c.item else None


def _row(c: Case) -> dict[str, Any]:
    return {
        "id": c.id,
        "customer_id": c.customer_id,
        "order_id": c.order_id,
        "status": c.status.value,
        "kind": {"pending_approval": "approval", "pending_risk": "risk review", "evidence": "waiting for evidence"}.get(c.status.value, c.status.value),
        "item": c.item.name if c.item else None,
        "category": c.item.category if c.item else None,
        "amount": _amount(c),
        "resolution": c.resolution.type if c.resolution else None,
        "risk_band": c.risk.band if c.risk else None,
        "clause": c.eligibility.clause if c.eligibility else None,
        "created_at": c.created_at.isoformat(),
        "decided_by": c.approval.by if c.approval else None,
        "decision": c.approval.decision if c.approval else None,
    }


@router.get("/console/queue")
def queue(runner: CaseRunner = Depends(get_runner)) -> dict:
    """Cases waiting for a person, recently decided cases, and the KPIs for the header."""
    cases = sorted(_all_cases(runner), key=lambda c: c.created_at)
    waiting = [c for c in cases if c.status in WAITING]
    decided = [c for c in cases if c.status in DECIDED]
    started = [c for c in cases if c.route is not None or c.status in DECIDED or c.status in WAITING]
    auto = [c for c in started if c.route == "auto" and c.status in (CaseStatus.APPROVED, CaseStatus.CLOSED, CaseStatus.REFUND_PENDING)]
    refunded = sum((c.resolution.amount or 0) for c in cases if c.status in (CaseStatus.APPROVED, CaseStatus.CLOSED) and c.resolution and c.resolution.type in ("refund", "credit"))
    return {
        "kpis": {
            "waiting": len(waiting),
            "approvals": sum(c.status == CaseStatus.PENDING_APPROVAL for c in waiting),
            "risk_reviews": sum(c.status == CaseStatus.PENDING_RISK for c in waiting),
            "evidence_requested": sum(c.status == CaseStatus.EVIDENCE for c in waiting),
            "cases": len(started),
            "auto_resolved": len(auto),
            "refund_pending": sum(c.status == CaseStatus.REFUND_PENDING for c in cases),
            "refunded_inr": refunded,
        },
        "queue": [_row(c) for c in waiting],
        "decided": [_row(c) for c in reversed(decided)][:50],
    }


@router.get("/console/cases/{case_id}")
def case_view(case_id: str, runner: CaseRunner = Depends(get_runner)) -> dict:
    """Summary, facts, policy basis, risk signals and the decision trace for one case."""
    case = runner.services.store.get(case_id)
    if case is None:
        raise HTTPException(404, {"error": "case_not_found", "message": f"no case {case_id}"})
    try:
        waiting = runner.is_waiting_for_human(case_id)
    except Exception:  # noqa: BLE001 - a case with no graph run yet is simply not waiting
        waiting = False
    return {
        "summary": _row(case),
        "waiting_for_decision": waiting,
        "facts": {
            "item": case.item.model_dump(mode="json") if case.item else None,
            "order": case.order.model_dump(mode="json") if case.order else None,
            "reason": case.reason,
            "symptom": case.symptom,
            "condition": case.condition,
            "photos": len(case.photos),
        },
        "policy": case.eligibility.model_dump(mode="json") if case.eligibility else None,
        "risk": case.risk.model_dump(mode="json") if case.risk else None,
        "route": case.route,
        "resolution": case.resolution.model_dump(mode="json") if case.resolution else None,
        "approval": case.approval.model_dump(mode="json") if case.approval else None,
        "logistics": case.logistics.model_dump(mode="json") if case.logistics else None,
        "trace": [t.model_dump(mode="json") for t in case.trace],
        "langsmith": {"enabled": tracing_enabled(), "project": project_name(), "runs": runs_for_case(case_id)},
    }


def _keep_evidence_requests(runner: CaseRunner, before: Optional[Case], after: Case) -> None:
    """An evidence request is written to the stored case while the graph is paused. On resume the
    graph saves its own copy of the case, which does not have that line, so put it back."""
    if before is None:
        return
    asked = [t for t in before.trace if t.actor == Actor.HUMAN and t.title == "Evidence requested"]
    missing = [t for t in asked if t not in after.trace]
    if not missing:
        return

    def merge(stored: Optional[Case]) -> Optional[Case]:
        if stored is None:
            return None
        stored.trace = sorted(stored.trace + [t for t in missing if t not in stored.trace], key=lambda t: t.t)
        return stored

    runner.services.store.update(after.id, merge)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no amount field, on purpose

    decision: Literal["approve", "reject", "request_evidence"]
    by: str = Field(min_length=1, description="supervisor identity")
    reason: Optional[str] = Field(default=None, description="required for reject and request_evidence; shown to the customer")


@router.post("/console/cases/{case_id}/decision")
def decide(case_id: str, body: DecisionRequest, runner: CaseRunner = Depends(get_runner)) -> dict:
    if body.decision in ("approve", "reject"):
        before = runner.services.store.get(case_id)
        try:
            case = runner.resume(case_id, {"decision": body.decision, "by": body.by, "reason": body.reason})
        except RunnerError as e:
            raise runner_error(e) from None
        _keep_evidence_requests(runner, before, case)
        return case_view(case.id, runner)

    # request_evidence: the graph stays paused at the human gate.
    if not (body.reason and body.reason.strip()):
        raise HTTPException(422, {"error": "reason_required", "message": "say what evidence the customer should send"})
    case = runner.services.store.get(case_id)
    if case is None:
        raise HTTPException(404, {"error": "case_not_found", "message": f"no case {case_id}"})
    if not runner.is_waiting_for_human(case_id):
        raise HTTPException(409, {"error": "not_waiting", "message": f"case {case_id} is not waiting for a decision"})
    reason = body.reason.strip()
    case.status = CaseStatus.EVIDENCE
    add_trace(case, Actor.HUMAN, "Evidence requested", f"{body.by.strip()} · {reason}")
    audit(case_id, "HUMAN", "Evidence requested", body.by.strip(), reason=reason)
    notify(case.customer_id, case.id, f"We need a little more to review return {case.id}: {reason}")
    runner.services.save(case)
    return case_view(case_id, runner)


# ---- demo seed --------------------------------------------------------------------------------
# Intake (C2, POST /returns) is not built yet, so the live demo needs a way to put cases in the queue.
# These are the prototype's CUST-01284 orders (eval/demo_scenarios.py). Each seed uses fresh case ids,
# so it can be pressed again after a decision without clashing with a finished case.

DEMO_ORDERS = [
    # (journey, order, reason, condition, photos, resolution)
    ("J1", "ORD-004871", "size_fit", "tags_intact", 0, "refund"),
    ("J2", "ORD-004912", "defective_damaged", "opened", 1, "refund"),
    ("J3", "ORD-004655", "item_missing", "unopened", 0, "refund"),
    ("J4", "ORD-004390", "changed_mind", "opened", 0, "refund"),
]


@router.post("/console/demo/seed")
def seed_demo(runner: CaseRunner = Depends(get_runner)) -> dict:
    store = runner.services.store
    n = 1
    while store.get(f"RET-DEMO{n}-J1") is not None:
        n += 1
    out = []
    for journey, order_id, reason, condition, photos, resolution in DEMO_ORDERS:
        cid = f"RET-DEMO{n}-{journey}"
        store.save(
            Case(
                id=cid,
                customer_id="CUST-01284",
                order_id=order_id,
                created_at=datetime.now(timezone.utc),
                reason=reason,
                condition=condition,
                photos=[f"demo-photo-{i + 1}" for i in range(photos)],
            )
        )
        try:
            case = runner.start(cid, resolution)  # type: ignore[arg-type]
            out.append({"id": cid, "journey": journey, "status": case.status.value, "route": case.route})
        except RunnerError as e:
            out.append({"id": cid, "journey": journey, "error": e.code})
    return {"seeded": out}
