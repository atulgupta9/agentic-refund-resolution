"""C3-01 (plan §5.5): GET /returns/{id} and GET /customers/{id}/notifications.

`GET /returns/{id}` is the customer's view of a case. It leaves out everything internal: the risk
band, signals and score, the route, the audit, the approver's identity, the checkpoint id and the
trace. The server also gives the status tag (tone and text, the prototype's `statusTag()`), so the
page only renders it. The status values are the shared contract (plan §5.3); none are added here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.features.c2_intake.cases import load_case
from app.shared.case import Case, CaseStatus
from app.shared.case_store import CaseStore, get_case_store
from app.shared.notify import memory_notifications

router = APIRouter(tags=["c3-status"])


def _inr(amount: int) -> str:
    s = str(amount)
    if len(s) > 3:                                        # Indian grouping: 1,23,456
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = f"{head},{tail}"
    return f"₹{s}"


def status_tag(case: Case) -> dict[str, str]:
    amount = (case.resolution.amount if case.resolution and case.resolution.amount is not None
              else case.item.price if case.item else 0)
    rtype = case.resolution.type if case.resolution else None
    s = case.status
    if s == CaseStatus.OPEN:
        return {"tone": "info", "text": "Return started. Tell us what happened to continue."}
    if s == CaseStatus.INELIGIBLE:
        e = case.eligibility
        why = f" {e.text} {e.citation or ''}".rstrip() if e and e.text else ""
        return {"tone": "bad", "text": f"This return is not eligible.{why}"}
    if s == CaseStatus.EVIDENCE:
        return {"tone": "info", "text": "Action needed: the reviewer asked for one more photo."}
    if s == CaseStatus.PENDING_RISK:
        return {"tone": "warn", "text": "Return under review. A specialist will get back to you within 24 hours."}
    if s == CaseStatus.PENDING_APPROVAL:
        return {"tone": "warn", "text": "Return under review. Waiting for supervisor approval (refund above ₹5,000)."}
    if s == CaseStatus.REFUND_PENDING:
        return {"tone": "warn", "text": "Return approved. Refund is pending with our payments partner; "
                                        "we are retrying automatically."}
    if s == CaseStatus.APPROVED:
        if rtype == "exchange":
            return {"tone": "ok", "text": "Return approved. Exchange booked."}
        what = "Store credit" if rtype == "credit" else "Refund"
        return {"tone": "ok", "text": f"Return approved. {what} of {_inr(amount)} initiated."}
    if s == CaseStatus.REJECTED:
        why = f" Reason: {case.approval.reason}." if case.approval and case.approval.reason else ""
        return {"tone": "bad", "text": f"Return not approved after review.{why} You can ask for a second review."}
    return {"tone": "ok", "text": "Return closed."}


RETRY_NOTE = ("Our payments partner didn't respond at first. We retried automatically, and your refund "
              "went through once. Nothing was charged twice.")


def payment_retried(case: Case) -> bool:
    """A refund or credit call got no response and was retried (D2's trace), customer-safe as a yes/no."""
    return any(t.title.startswith("Payments ·") and "attempt" in t.title and t.detail.startswith("no response")
               for t in case.trace)


def customer_view(case: Case) -> dict[str, Any]:
    e, lg = case.eligibility, case.logistics
    notes = [RETRY_NOTE] if payment_retried(case) and case.status in (CaseStatus.APPROVED, CaseStatus.CLOSED) else []
    return {
        "case_id": case.id, "order_id": case.order_id, "status": case.status.value,
        "status_tag": status_tag(case), "created_at": case.created_at.isoformat(),
        "item": ({"name": case.item.name, "category": case.item.category, "price": case.item.price}
                 if case.item else None),
        "reason": case.reason, "condition": case.condition, "symptom": case.symptom,
        "photos": len(case.photos),
        "eligibility": ({"result": e.result, "clause": e.clause, "citation": e.citation, "text": e.text,
                         "window_days": e.window_days, "closes_on": str(e.closes_on) if e.closes_on else None}
                        if e else None),
        "resolution": case.resolution.model_dump() if case.resolution else None,
        "logistics": ({"mode": lg.mode, "state": lg.state, "pickup_id": lg.pickup_id, "drop_code": lg.drop_code}
                      if lg else None),
        "notes": notes,
    }


@router.get("/returns/{case_id}")
def get_return(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict:
    return customer_view(load_case(store, case_id))


@router.get("/customers/{customer_id}/notifications")
def notifications(customer_id: str) -> dict:
    items = sorted(memory_notifications(customer_id), key=lambda m: m["at"], reverse=True)
    return {"customer_id": customer_id, "unread": sum(not m["read"] for m in items), "notifications": items}
