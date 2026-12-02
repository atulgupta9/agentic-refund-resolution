"""C2 case intake (plan §5.5): POST /returns, POST /returns/{id}/condition, POST /returns/{id}/evidence.

A return is opened for one delivered order of one customer. There is one case per order
(`RET-<order number>`), as in the prototype; asking again returns the existing case with 409.
Condition and symptom can only change before eligibility is decided. Symptom text goes through
the same guard as the chat: refused if it carries an injection, masked before it is stored.
Photos are stored as files under EVIDENCE_DIR; the case keeps references, never bytes.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.clients.base import MockApiError
from app.clients.oms import OmsClient
from app.features.c2_intake.guard import guard_text
from app.features.t1_fraud.routing import rescore_after_evidence
from app.shared.audit import audit
from app.shared.case import Actor, Case, CaseStatus, Item, OrderDates
from app.shared.case_store import CaseStore, get_case_store
from app.shared.deps import get_oms
from app.shared.trace import add_trace
from app.workflows.runner import CaseRunner
from app.workflows.wiring import get_runner

router = APIRouter(tags=["c2-intake"])

Condition = Literal["unopened", "tags_intact", "tags_removed", "opened", "used_worn", "damaged_in_transit"]

MAX_SYMPTOM = 500
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTOS = 5
# Evidence cannot be added once the case is finished.
EVIDENCE_CLOSED = {CaseStatus.APPROVED, CaseStatus.REJECTED, CaseStatus.CLOSED, CaseStatus.INELIGIBLE}


def evidence_dir() -> Path:
    return Path(os.environ.get("EVIDENCE_DIR") or Path(__file__).resolve().parents[3] / "var" / "evidence")


def case_id_for(order_id: str) -> str:
    return "RET-" + order_id.removeprefix("ORD-")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"error": code, "message": message})


def load_case(store: CaseStore, case_id: str) -> Case:
    case = store.get(case_id)
    if case is None:
        raise _error(404, "case_not_found", f"no case {case_id}")
    return case


class OpenReturn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(min_length=1)
    order_id: str = Field(min_length=1)


@router.post("/returns", status_code=201)
def open_return(body: OpenReturn, store: CaseStore = Depends(get_case_store),
                oms: OmsClient = Depends(get_oms)) -> dict:
    try:
        order = oms.order(body.order_id)
    except MockApiError as e:
        if e.status == 404:
            raise _error(404, "order_not_found", "Unknown order") from None
        raise _error(502, "oms_error", e.message) from None
    if order.get("customer_id") != body.customer_id:
        raise _error(404, "order_not_found", "Unknown order")   # same as missing: ids cannot be probed
    if not order.get("delivery_date"):
        raise _error(409, "not_delivered", "The order has not been delivered yet, so no return can start")
    case_id = case_id_for(body.order_id)
    existing = store.get(case_id)
    if existing is not None:
        raise HTTPException(409, {"error": "case_exists", "message": "A return is already open for this order",
                                  "case_id": existing.id})
    case = Case(
        id=case_id, customer_id=body.customer_id, order_id=body.order_id,
        created_at=datetime.now(timezone.utc),
        item=Item(sku=order["sku"], name=order["product_name"], category=order["category"],
                  price=int(order["amount_inr"]), seller_type=order["seller_type"]),
        order=OrderDates(placed=order["order_date"], delivered=order["delivery_date"]),
    )
    add_trace(case, Actor.API, "Order lookup", f"GET /oms/orders/{body.order_id} · 200 · payment token not kept")
    audit(case.id, "CODE", "Return opened", body.order_id, customer_id=body.customer_id)
    store.save(case)
    return {"case_id": case.id, "status": case.status.value, "order_id": case.order_id,
            "item": case.item.model_dump(), "delivered": str(case.order.delivered)}


class ConditionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    condition: Condition
    symptom: Optional[str] = Field(default=None, max_length=MAX_SYMPTOM)


@router.post("/returns/{case_id}/condition")
def set_condition(case_id: str, body: ConditionRequest, store: CaseStore = Depends(get_case_store)) -> dict:
    case = load_case(store, case_id)
    if case.eligibility is not None:
        raise _error(409, "condition_locked", "eligibility is already decided for this case")
    symptom = None
    if body.symptom and body.symptom.strip():
        g = guard_text(body.symptom.strip(), "evidence")
        if g.blocked_by == "masking_unavailable":
            raise HTTPException(503, {"error": "masking_unavailable",
                                      "message": "The symptom cannot be saved right now; please try again"})
        if not g.allowed:
            add_trace(case, Actor.CODE, "Symptom refused", f"injection check: {', '.join(g.flags)}")
            audit(case.id, "CODE", "Symptom refused", ",".join(g.flags))
            store.save(case)
            raise HTTPException(422, {"error": "symptom_refused", "message": "Please describe the problem again",
                                      "flags": list(g.flags)})
        symptom = g.text
    case.condition = body.condition
    if symptom is not None:
        case.symptom = symptom
    add_trace(case, Actor.CODE, "Condition recorded",
              body.condition + (" · symptom noted" if symptom else ""))
    audit(case.id, "CODE", "Condition recorded", body.condition, symptom=symptom is not None)
    store.save(case)
    return {"case_id": case.id, "condition": case.condition, "symptom": case.symptom}


_SIGNATURES = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"))


def _image_type(head: bytes) -> Optional[str]:
    for sig, ext in _SIGNATURES:
        if head.startswith(sig):
            return ext
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def _rescore(case: Case, runner: CaseRunner) -> None:
    """Re-score a case that already has a score (T1-02). A CRM or fraud outage keeps the old score, traced."""
    try:
        profile = runner.services.crm.customer_profile(case.customer_id) or {}
        returns_90d = int(profile.get("returns_last_90d") or 0)
        assert runner.services.risk is not None
        rescore_after_evidence(case, runner.services.risk, returns_90d)
    except (MockApiError, httpx.HTTPError):
        add_trace(case, Actor.ML, "Re-score skipped", "scoring service unavailable; previous score kept")
        audit(case.id, "ML", "Re-score skipped", "service unavailable")


@router.post("/returns/{case_id}/evidence", status_code=201)
async def add_evidence(case_id: str, photo: UploadFile = File(...),
                       store: CaseStore = Depends(get_case_store),
                       runner: CaseRunner = Depends(get_runner)) -> dict:
    case = load_case(store, case_id)
    if case.status in EVIDENCE_CLOSED:
        raise _error(409, "case_closed", f"the case is {case.status.value}; no more evidence can be added")
    if len(case.photos) >= MAX_PHOTOS:
        raise _error(409, "too_many_photos", f"at most {MAX_PHOTOS} photos per case")
    data = await photo.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise _error(413, "photo_too_large", "photos must be 5 MB or less")
    ext = _image_type(data[:12])
    if ext is None:
        raise _error(415, "not_an_image", "send a JPEG, PNG or WebP photo")
    ref = f"evidence/{case.id}/{uuid.uuid4().hex}.{ext}"     # never the client's file name
    path = evidence_dir() / case.id / ref.rsplit("/", 1)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    case.photos.append(ref)
    add_trace(case, Actor.CODE, "Evidence received", f"photo {len(case.photos)} · {ext} · {len(data):,} bytes")
    audit(case.id, "CODE", "Evidence received", ref, bytes=len(data))
    if case.risk is not None:
        _rescore(case, runner)
    store.save(case)
    return {"case_id": case.id, "photos": case.photos}
