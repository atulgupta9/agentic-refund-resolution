"""C1 endpoints (plan §5.5): GET /customers/{id}/orders, GET /orders/{id}.

Orders come from the OMS mock. Each delivered order carries its return window,
computed on the server. The payment token is removed before anything leaves.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.clients.base import MockApiError
from app.clients.oms import OmsClient
from app.features.c1_orders.window import public_order, return_window
from app.features.c5_policy.service import PolicyService, get_policy_service
from app.features.d1_eligibility.active import get_active_policy
from app.shared.deps import get_oms

router = APIRouter(tags=["c1-orders"])


def _with_window(order: dict[str, Any], today: date, svc: PolicyService) -> dict[str, Any]:
    out = public_order(order)
    out["return_window"] = return_window(order, get_active_policy(), today, svc)
    return out


def _oms_error(e: MockApiError) -> HTTPException:
    status = 404 if e.status == 404 else 502
    return HTTPException(status, {"error": e.code if status == 404 else "oms_error", "message": e.message})


@router.get("/customers/{customer_id}/orders")
def customer_orders(
    customer_id: str,
    as_of: Optional[date] = None,
    oms: OmsClient = Depends(get_oms),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    """`as_of` sets the day the window is measured from (defaults to today)."""
    try:
        orders = oms.customer_orders(customer_id)
    except MockApiError as e:
        raise _oms_error(e)
    today = as_of or date.today()
    return {"customer_id": customer_id, "orders": [_with_window(o, today, svc) for o in orders]}


@router.get("/orders/{order_id}")
def order_detail(
    order_id: str,
    as_of: Optional[date] = None,
    oms: OmsClient = Depends(get_oms),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    try:
        order = oms.order(order_id)
    except MockApiError as e:
        raise _oms_error(e)
    return _with_window(order, as_of or date.today(), svc)
