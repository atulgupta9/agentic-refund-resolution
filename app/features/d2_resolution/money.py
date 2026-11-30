"""D2 money movement. The only place a refund or store credit is released.

Safety rules, all enforced here in code (ADR-3). Nothing upstream, including the LLM or the graph's
routing, can bypass them:

1. The amount comes from the OMS order read inside this module. It is never taken from the request,
   the case, or a model.
2. A refund or store credit above AUTH_LIMIT needs a valid supervisor approval on the case. Without
   one, release raises ApprovalRequired before any payment call is made.
3. The idempotency key is stable for a case and resolution, not per attempt. A retry after a timeout
   reuses it, so the payments partner returns the first refund and never creates a second.
4. The payment token is read from the OMS order only to build the call. It is not stored on the case,
   in graph state, or in trace or audit text.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Literal, Optional

import httpx

from app.clients.base import MockApiError
from app.clients.oms import OmsClient
from app.clients.payments import PaymentsClient
from app.features.d2_resolution import messages
from app.shared.audit import audit
from app.shared.case import Actor, Approval, Case, CaseStatus, Resolution
from app.shared.constants import AUTH_LIMIT
from app.shared.notify import notify
from app.shared.trace import add_trace

DEFAULT_BACKOFF: tuple[float, ...] = (2.0, 4.0, 8.0)  # seconds between attempts; len + 1 attempts


class ApprovalRequired(Exception):
    """Raised when money above the authority limit would move without a supervisor approval."""


def approval_is_valid(approval: Optional[Approval]) -> bool:
    """An approval counts only if it is an approve decision naming a supervisor and a time.

    It is written only by the resume path of the human gate. A rejection never counts.
    """
    return bool(
        approval
        and approval.required
        and approval.decision == "approve"
        and approval.by
        and approval.by.strip()
        and approval.at
    )


def needs_approval(resolution_type: str, amount: int) -> bool:
    """Refund or store credit above the limit is gated. An exchange moves no money."""
    return resolution_type in ("refund", "credit") and amount > AUTH_LIMIT


def assert_within_authority(resolution_type: str, amount: int, approval: Optional[Approval]) -> None:
    if needs_approval(resolution_type, amount) and not approval_is_valid(approval):
        raise ApprovalRequired(
            f"{resolution_type} of ₹{amount:,} is above the ₹{AUTH_LIMIT:,} limit and has no supervisor approval"
        )


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    return isinstance(exc, MockApiError) and exc.status >= 500


@dataclass
class MoneyResult:
    state: Literal["issued", "pending"]
    kind: Literal["refund", "credit"]
    amount: int
    reference: Optional[str]  # refund_id or credit_id once known
    attempts: int


def _set_pending(case: Case, save: Callable[[Case], None], first: bool) -> None:
    case.status = CaseStatus.REFUND_PENDING
    if first:
        add_trace(case, Actor.CODE, "Refund pending", "payments partner did not respond; retrying with the same key")
        notify(case.customer_id, case.id, messages.pending_notification(case.id))
    save(case)


def release_money(
    case: Case,
    kind: Literal["refund", "credit"],
    oms: OmsClient,
    payments: PaymentsClient,
    save: Callable[[Case], None],
    sleep: Callable[[float], None] = time.sleep,
    backoff: tuple[float, ...] = DEFAULT_BACKOFF,
) -> MoneyResult:
    """Release a refund or store credit for this case, with the limit check and safe retries."""
    order = oms.order(case.order_id)  # amount and token come from the OMS, nowhere else
    amount = int(order["amount_inr"])
    assert_within_authority(kind, amount, case.approval)  # raises before any payment call

    case.resolution = Resolution(type=kind, amount=amount)
    add_trace(case, Actor.CODE, "Amount from OMS", f"{kind} ₹{amount:,} (not taken from the request)")

    key = f"{case.id}-{kind}"  # stable across retries on purpose
    attempts = 0
    pending_announced = False
    while True:
        attempts += 1
        try:
            if kind == "refund":
                out = payments.create_refund(key, case.order_id, amount, order["payment_token"])
                reference = out["refund_id"]
            else:
                out = payments.create_credit(key, case.order_id, amount)
                reference = out["credit_id"]
        except Exception as exc:  # noqa: BLE001 - classified below; non-retryable errors are re-raised
            if not _retryable(exc):
                raise
            add_trace(
                case,
                Actor.API,
                f"Payments · {kind} attempt {attempts}",
                f"no response · Idempotency-Key {key}",
            )
            audit(case.id, "API", f"Payments {kind} attempt {attempts} timed out", f"key {key}")
            _set_pending(case, save, first=not pending_announced)
            pending_announced = True
            if attempts > len(backoff):
                add_trace(case, Actor.CODE, "Retries used up", "case stays refund_pending for a later retry")
                save(case)
                return MoneyResult("pending", kind, amount, None, attempts)
            sleep(backoff[attempts - 1])
            continue

        add_trace(
            case,
            Actor.API,
            f"Payments · {kind}" + (f" attempt {attempts}" if attempts > 1 else ""),
            f"{reference} · ₹{amount:,} · Idempotency-Key {key}",
        )
        audit(case.id, "API", f"{kind} issued", f"{reference} ₹{amount}", attempts=attempts)
        case.status = CaseStatus.APPROVED
        if pending_announced:
            notify(case.customer_id, case.id, messages.refund_confirmed_notification(case.id, amount))
        save(case)
        return MoneyResult("issued", kind, amount, reference, attempts)


def record_decision(case: Case, decision: Literal["approve", "reject"], by: str, reason: Optional[str]) -> None:
    case.approval = Approval(
        required=True, decision=decision, by=by.strip(), at=datetime.now(timezone.utc), reason=reason
    )
