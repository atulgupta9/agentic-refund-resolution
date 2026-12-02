"""C4 demo controls (plan §5.5): POST /demo/inject-payment-timeout, POST /demo/reset.

Both go to the mock API's control endpoints, so the failure the demo shows is
real: with the timeout armed, the next refund call fails on the server and D2's
retry with the same idempotency key handles it. Reset also puts the policy back
to the startup set (base versions plus Diwali), in C5 and D1, so a curveball
rehearsal can be run again from a clean state.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import logging
import shutil

from app.clients.base import MockApiError, MockClient
from app.features.c2_intake.cases import evidence_dir
from app.features.c3_status.handoff import clear_handoffs
from app.shared.case_store import CaseStore, get_case_store
from app.shared.notify import clear_memory_notifications
from app.workflows.runner import CaseRunner
from app.workflows.wiring import get_runner
from app.features.c5_policy.service import (
    STARTUP_OVERLAYS,
    PolicyRejected,
    PolicyService,
    UnknownOverlay,
    get_policy_service,
)

router = APIRouter(tags=["c4-demo"])
log = logging.getLogger(__name__)

# The sign-in picker's demo customers (mock_api/demo_overlay.json). Reset clears only their returns,
# so a shared database never loses anyone else's cases.
DEMO_CUSTOMERS = ("CUST-01284", "CUST-09001", "CUST-09002", "CUST-09003", "CUST-09004")


def clear_demo_returns(store: CaseStore, runner: CaseRunner) -> list[str]:
    """Delete the demo customers' cases with their graph checkpoints, notifications, hand-offs and photos."""
    cleared = []
    for case in store.all():  # type: ignore[attr-defined]
        if case.customer_id not in DEMO_CUSTOMERS:
            continue
        checkpointer = runner.graph.checkpointer
        if checkpointer is not None:
            checkpointer.delete_thread(case.id)   # else the graph would say "already started"
        clear_handoffs(case.id)
        shutil.rmtree(evidence_dir() / case.id, ignore_errors=True)
        store.delete(case.id)                     # type: ignore[attr-defined]
        cleared.append(case.id)
    for cid in DEMO_CUSTOMERS:
        clear_memory_notifications(cid)
    return sorted(cleared)


class MockControlClient(MockClient):
    def payments_timeout(self, armed: bool) -> dict[str, Any]:
        return self._request("POST", "/mock/control/payments-timeout", json={"armed": armed})

    def reset(self) -> dict[str, Any]:
        return self._request("POST", "/mock/reset")

    def state(self) -> dict[str, Any]:
        return self._request("GET", "/mock/state")


@lru_cache(maxsize=1)
def get_mock_control() -> MockControlClient:
    return MockControlClient()


class TimeoutRequest(BaseModel):
    armed: bool = True


def _mock_error(e: MockApiError) -> HTTPException:
    return HTTPException(502, {"error": "mock_error", "message": e.message})


@router.post("/demo/inject-payment-timeout")
def inject_payment_timeout(req: TimeoutRequest, ctl: MockControlClient = Depends(get_mock_control)) -> dict:
    """Arm (or disarm) a one-shot timeout on the next refund call."""
    try:
        state = ctl.payments_timeout(req.armed)
    except MockApiError as e:
        raise _mock_error(e)
    return {"payments_timeout_armed": req.armed, "mock_state": state}


@router.get("/demo/state")
def demo_state(ctl: MockControlClient = Depends(get_mock_control)) -> dict:
    """Whether the one-shot payments timeout is still armed (it disarms itself once used)."""
    try:
        state = ctl.state()
    except MockApiError as e:
        raise _mock_error(e)
    return {"payments_timeout_armed": bool(state.get("payments_timeout_armed"))}


@router.post("/demo/reset")
def reset(
    ctl: MockControlClient = Depends(get_mock_control),
    svc: PolicyService = Depends(get_policy_service),
    store: CaseStore = Depends(get_case_store),
    runner: CaseRunner = Depends(get_runner),
):
    """Clear mock transactions and disarm the timeout; restore the startup policy set; clear the
    demo customers' returns so a rehearsal can run again on the same orders.

    The mock is reset first. If the policy part then fails, the reply is a 500 that says the mock
    was reset and why the policy was not, and C5 and D1 keep the set they had.
    """
    try:
        ctl.payments_timeout(False)
        state = ctl.reset()
    except MockApiError as e:
        raise _mock_error(e)
    try:
        returns: dict = {"cleared": clear_demo_returns(store, runner)}
    except Exception as e:  # the rest of the reset still stands; say what did not happen
        log.warning("demo returns not cleared: %s", type(e).__name__)
        returns = {"cleared": [], "error": f"{type(e).__name__}: {e}"[:200]}
    try:
        policy = svc.activate(list(STARTUP_OVERLAYS))
    except (PolicyRejected, UnknownOverlay) as e:
        errors = getattr(e, "errors", None) or [str(e)]
        return JSONResponse(status_code=500, content={
            "error": "policy_reset_failed",
            "message": "mock reset, but the startup policy set could not be restored",
            "mock_state": state, "returns": returns,
            "policy": {"errors": errors, "active": svc.active()},
        })
    return {"mock_state": state, "returns": returns, "policy": policy}
