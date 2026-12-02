"""C1 endpoints (plan §5.5): GET /customers/{id}/orders, GET /orders/{id}, and the browser session.

Orders come from the OMS mock. Each delivered order carries its return window,
computed on the server. The payment token is removed before anything leaves.

Browser access (option 3): POST /session names a customer and sets a signed HttpOnly cookie.
The order routes accept only that session and answer only for its customer. Anything that
belongs to another customer gets the same 404 as a missing one, so ids cannot be probed.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from app.clients.base import MockApiError
from app.clients.oms import OmsClient
from app.features.c1_orders import session as sess
from app.features.c1_orders.window import public_order, return_window
from app.features.c5_policy.service import PolicyService, get_policy_service
from app.features.d1_eligibility.active import get_active_policy
from app.shared.deps import get_oms

router = APIRouter(tags=["c1-orders"])


class SessionRequest(BaseModel):
    customer_id: str


def session_customer(request: Request) -> str:
    """The customer named by the session cookie. 401 when there is no valid session."""
    secret = getattr(request.app.state, "session_secret", None)
    cid = sess.read(request.cookies.get(sess.COOKIE), secret)
    if cid is None:
        raise HTTPException(401, {"error": "no_session", "message": "Sign in as a customer first"})
    return cid


def _with_window(order: dict[str, Any], today: date, svc: PolicyService) -> dict[str, Any]:
    out = public_order(order)
    out["return_window"] = return_window(order, get_active_policy(), today, svc)
    return out


def _oms_error(e: MockApiError) -> HTTPException:
    status = 404 if e.status == 404 else 502
    return HTTPException(status, {"error": e.code if status == 404 else "oms_error", "message": e.message})


def _not_found(what: str) -> HTTPException:
    return HTTPException(404, {"error": f"{what}_not_found", "message": f"Unknown {what}"})


@router.post("/session", status_code=201)
def start_session(
    req: SessionRequest,
    request: Request,
    response: Response,
    oms: OmsClient = Depends(get_oms),
) -> dict:
    """Sign in as a demo customer. The customer must exist in the OMS."""
    try:
        oms.customer_orders(req.customer_id)
    except MockApiError as e:
        raise _oms_error(e)
    secret = getattr(request.app.state, "session_secret", None)
    if not secret:
        raise HTTPException(503, {"error": "session_not_configured", "message": "APP_SESSION_SECRET is not set"})
    response.set_cookie(sess.COOKIE, sess.issue(req.customer_id, secret), max_age=sess.TTL_SECONDS,
                        httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/")
    return {"customer_id": req.customer_id, "expires_in": sess.TTL_SECONDS}


@router.delete("/session", status_code=204)
def end_session(response: Response) -> None:
    response.delete_cookie(sess.COOKIE, path="/", samesite="strict")


@router.get("/customers/{customer_id}/orders")
def customer_orders(
    customer_id: str,
    as_of: Optional[date] = None,
    me: str = Depends(session_customer),
    oms: OmsClient = Depends(get_oms),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    """`as_of` sets the day the window is measured from (defaults to today)."""
    if customer_id != me:
        raise _not_found("customer")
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
    me: str = Depends(session_customer),
    oms: OmsClient = Depends(get_oms),
    svc: PolicyService = Depends(get_policy_service),
) -> dict:
    try:
        order = oms.order(order_id)
    except MockApiError as e:
        raise _oms_error(e)
    if order.get("customer_id") != me:
        raise _not_found("order")
    return _with_window(order, as_of or date.today(), svc)
