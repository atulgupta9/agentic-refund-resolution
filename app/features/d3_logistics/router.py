"""D3 endpoints (plan §5.5): slots, choose a pickup or store drop, read a pickup.

Booking is asynchronous. POST /returns/{id}/pickup returns 202 with state `pending`; the booking
is made by the worker (RabbitMQ) or the in-process booker. Poll the case or the pickup for `booked`.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict

from app.clients.base import MockApiError
from app.features.d3_logistics.booking import BookingRequest, mark_pending, mode_for_slot, record_booking_request
from app.shared.case import CaseStatus
from app.workflows.runner import CaseRunner
from app.workflows.wiring import get_runner

router = APIRouter(tags=["d3-logistics"])


class PickupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_id: str


def _api_error(e: MockApiError) -> HTTPException:
    return HTTPException(502 if e.status >= 500 else e.status, {"error": e.code, "message": e.message})


@router.get("/logistics/slots")
def list_slots(order_id: str, mode: Optional[str] = Query(default=None, pattern="^(pickup|store)$"), runner: CaseRunner = Depends(get_runner)) -> dict:
    try:
        return {"order_id": order_id, "slots": runner.services.logistics.slots(order_id, mode)}  # type: ignore[arg-type]
    except MockApiError as e:
        raise _api_error(e) from None


@router.post("/returns/{case_id}/pickup", status_code=202)
def choose_pickup(case_id: str, body: PickupRequest, response: Response, runner: CaseRunner = Depends(get_runner)) -> dict:
    """Record the customer's slot. If the return is already released, book now; else it is held."""
    s = runner.services
    try:
        mode_for_slot(body.slot_id)
    except ValueError:
        raise HTTPException(422, {"error": "slot_not_found", "message": f"unknown slot {body.slot_id}"}) from None
    case = s.store.get(case_id)
    if case is None:
        raise HTTPException(404, {"error": "case_not_found", "message": f"no case {case_id}"})
    if case.logistics and case.logistics.state is not None:
        raise HTTPException(409, {"error": "pickup_exists", "message": "a pickup or drop is already booked"})
    record_booking_request(case, body.slot_id)
    released = case.status in (CaseStatus.APPROVED, CaseStatus.REFUND_PENDING)
    if released:
        mark_pending(case)
    s.save(case)
    if released:
        s.booker.request(BookingRequest(case.id, case.id, case.order_id, body.slot_id))
    out = s.store.get(case_id)
    assert out is not None and out.logistics is not None
    return {"case_id": case_id, "held": not released, "logistics": out.logistics.model_dump(mode="json")}


@router.get("/logistics/pickups/{pickup_id}")
def get_pickup(pickup_id: str, runner: CaseRunner = Depends(get_runner)) -> dict:
    try:
        return runner.services.logistics.get_pickup(pickup_id)
    except MockApiError as e:
        raise _api_error(e) from None
