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
from pydantic import BaseModel

from app.clients.base import MockApiError, MockClient
from app.features.c5_policy.service import STARTUP_OVERLAYS, PolicyService, get_policy_service

router = APIRouter(tags=["c4-demo"])


class MockControlClient(MockClient):
    def payments_timeout(self, armed: bool) -> dict[str, Any]:
        return self._request("POST", "/mock/control/payments-timeout", json={"armed": armed})

    def reset(self) -> dict[str, Any]:
        return self._request("POST", "/mock/reset")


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


@router.post("/demo/reset")
def reset(
    ctl: MockControlClient = Depends(get_mock_control),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    """Clear mock transactions and disarm the timeout; restore the startup policy set."""
    try:
        ctl.payments_timeout(False)
        state = ctl.reset()
    except MockApiError as e:
        raise _mock_error(e)
    policy = svc.activate(list(STARTUP_OVERLAYS))
    return {"mock_state": state, "policy": policy}
