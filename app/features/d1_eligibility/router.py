"""D1 endpoint: GET /returns/{id}/eligibility (also read by the supervisor console)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.clients.base import MockApiError
from app.clients.oms import OmsClient
from app.features.d1_eligibility.service import EligibilityInputError, decide_for_case
from app.shared.case_store import CaseStore, get_case_store
from app.shared.deps import get_oms

router = APIRouter(tags=["d1-eligibility"])


@router.get("/returns/{case_id}/eligibility")
def get_eligibility(
    case_id: str,
    store: CaseStore = Depends(get_case_store),
    oms: OmsClient = Depends(get_oms),
) -> dict:
    case = store.get(case_id)
    if case is None:
        raise HTTPException(404, {"error": "case_not_found", "message": f"no case {case_id}"})
    try:
        order = oms.order(case.order_id)
    except MockApiError as e:
        raise HTTPException(502, {"error": "oms_error", "message": str(e)})
    try:
        d = decide_for_case(case, order)
    except EligibilityInputError as e:
        raise HTTPException(409, {"error": e.code, "message": str(e)})
    return {
        "case_id": case.id,
        "code": d.code,
        "result": "yes" if d.eligible else "no",
        "clause": d.clause,
        "policy_version": d.policy_version,
        "window_days": d.window_days,
        "days_since_delivery": d.days_since_delivery,
        "closes_on": d.closes_on.isoformat(),
        "text": d.text,
        "overlay_id": d.overlay_id,
    }
