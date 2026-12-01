"""C5 endpoints (plan §5.5): GET /policies/active, POST /policies/search,
POST /admin/policies/ingest, POST /admin/policies/activate."""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.clients.base import MockApiError
from app.clients.oms import OmsClient
from app.features.c5_policy.service import (
    PolicyRejected,
    PolicyService,
    UnknownOverlay,
    get_policy_service,
)
from app.shared.deps import get_oms

router = APIRouter(tags=["c5-policy"])


class SearchRequest(BaseModel):
    order_id: str
    question: str = ""
    k: int = Field(3, ge=1, le=10)
    clause_id: Optional[str] = Field(None, description="Clause D1 cited; checked against the live set")
    order_date: Optional[date] = Field(None, description="Override the order date (curveball tests)")


class IngestRequest(BaseModel):
    file: str = Field(..., description="Overlay PDF path relative to data_policies_synthetic/policies/")


class ActivateRequest(BaseModel):
    overlay_ids: list[str] = Field(..., description="The full set to make live; [] rolls back")


@router.get("/policies/active")
def get_active(svc: PolicyService = Depends(get_policy_service)) -> dict:
    return svc.active()


@router.post("/policies/search")
def search(
    req: SearchRequest,
    svc: PolicyService = Depends(get_policy_service),
    oms: OmsClient = Depends(get_oms),
) -> dict:
    try:
        order = oms.order(req.order_id)
    except MockApiError as e:
        raise HTTPException(502, {"error": "oms_error", "message": str(e)})
    return svc.search(order, req.question, k=req.k, clause_id=req.clause_id, order_date=req.order_date)


@router.post("/admin/policies/ingest")
def ingest(req: IngestRequest, svc: PolicyService = Depends(get_policy_service)) -> dict:
    try:
        return svc.ingest(req.file)
    except PolicyRejected as e:
        raise HTTPException(
            422,
            {"error": "policy_rejected", "overlay_id": e.overlay_id, "errors": e.errors,
             "message": "file rejected; the live policy set is unchanged"},
        )


@router.post("/admin/policies/activate")
def activate(req: ActivateRequest, svc: PolicyService = Depends(get_policy_service)) -> dict:
    try:
        return svc.activate(req.overlay_ids)
    except UnknownOverlay as e:
        raise HTTPException(404, {"error": "overlay_not_ingested", "overlay_ids": e.overlay_ids,
                                  "message": "ingest the overlay file first"})
    except PolicyRejected as e:
        raise HTTPException(422, {"error": "policy_rejected", "errors": e.errors,
                                  "message": "reload failed; the previous policy set keeps serving"})
