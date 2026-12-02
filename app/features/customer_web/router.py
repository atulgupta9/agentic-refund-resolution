"""The customer's browser API (C1 to C3): every route here takes the session cookie, never the key.

Browser access is option 3 (T2-04, #11): `POST /session` signs in a demo customer with a signed,
HttpOnly cookie. These routes wrap the keyed C1, C2, C3, D1, D2 and D3 routes for that customer:
- the customer id always comes from the session, never from the request;
- a case or order that belongs to someone else gets the same 404 as a missing one;
- replies are the customer view only (no risk band, route, approver, trace or audit);
- `as_of` is not accepted: the window is measured from today on the server.
The session check is on the router itself, so a route added here later is protected too. The keyed
routes are unchanged for the console, the eval and other services.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.clients.base import MockApiError
from app.clients.crm import CrmClient
from app.clients.oms import OmsClient
from app.features.c1_orders.router import customer_orders, session_customer
from app.features.c2_intake.cases import (ConditionRequest, OpenReturn, add_evidence, case_id_for,
                                          load_case, open_return, set_condition)
from app.features.c2_intake.classifier import ReasonClassifier, get_reason_classifier, llm_trace
from app.features.c2_intake.router import ReasonRequest, set_reason
from app.features.c3_status.handoff import HandoffRequest, Summarizer, get_crm, get_summarizer, request_handoff
from app.features.c3_status.router import customer_view, notifications
from app.features.c5_policy.answer import MAX_QUESTION, OFF_TOPIC, CaseQuestionAnswerer, get_case_answerer
from app.features.c5_policy.service import PolicyService, get_policy_service
from app.features.d1_eligibility.router import get_eligibility
from app.shared.audit import audit
from app.shared.case import Actor, Case
from app.shared.case_store import CaseStore, get_case_store
from app.shared.deps import get_oms
from app.shared.trace import add_trace
from app.workflows.runner import CaseRunner, RunnerError
from app.workflows.wiring import get_runner

router = APIRouter(prefix="/my", tags=["customer-web"], dependencies=[Depends(session_customer)])


def _missing() -> HTTPException:
    return HTTPException(404, {"error": "case_not_found", "message": "Unknown return"})


def own(store: CaseStore, case_id: str, me: str) -> Case:
    """The case, only if it is this customer's. Someone else's case looks missing."""
    try:
        case = load_case(store, case_id)
    except HTTPException:
        raise _missing() from None
    if case.customer_id != me:
        raise _missing()
    return case


@router.get("/orders")
def my_orders(me: str = Depends(session_customer), oms: OmsClient = Depends(get_oms),
              svc: PolicyService = Depends(get_policy_service),
              store: CaseStore = Depends(get_case_store)) -> dict:
    """The customer's orders with the server's return window, and the return on each, if any."""
    body = customer_orders(me, None, me, oms, svc)
    for o in body["orders"]:
        case = store.get(case_id_for(o["order_id"]))
        o["return"] = ({"case_id": case.id, "status": case.status.value,
                        "status_tag": customer_view(case)["status_tag"]}
                       if case is not None and case.customer_id == me else None)
    return body


class MyReturn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(min_length=1)


@router.post("/returns", status_code=201)
def my_open_return(body: MyReturn, me: str = Depends(session_customer),
                   store: CaseStore = Depends(get_case_store), oms: OmsClient = Depends(get_oms)) -> dict:
    """Opens a return for one of this customer's delivered orders. 409 `case_exists` gives the id."""
    return open_return(OpenReturn(customer_id=me, order_id=body.order_id), store, oms)


@router.get("/returns/{case_id}")
def my_return(case_id: str, me: str = Depends(session_customer), store: CaseStore = Depends(get_case_store)) -> dict:
    return customer_view(own(store, case_id, me))


@router.post("/returns/{case_id}/reason")
def my_reason(case_id: str, body: ReasonRequest, me: str = Depends(session_customer),
              store: CaseStore = Depends(get_case_store),
              classifier: ReasonClassifier = Depends(get_reason_classifier)) -> dict:
    own(store, case_id, me)
    r = set_reason(case_id, body, store, classifier)
    return {k: r[k] for k in ("case_id", "reason", "source", "ask_chips")}


@router.post("/returns/{case_id}/condition")
def my_condition(case_id: str, body: ConditionRequest, me: str = Depends(session_customer),
                 store: CaseStore = Depends(get_case_store)) -> dict:
    own(store, case_id, me)
    return set_condition(case_id, body, store)


@router.post("/returns/{case_id}/evidence", status_code=201)
async def my_evidence(case_id: str, photo: UploadFile = File(...), me: str = Depends(session_customer),
                      store: CaseStore = Depends(get_case_store)) -> dict:
    own(store, case_id, me)                       # before anything is read or written
    r = await add_evidence(case_id, photo, store)
    return {"case_id": r["case_id"], "photos": len(r["photos"])}


@router.get("/returns/{case_id}/eligibility")
def my_eligibility(case_id: str, me: str = Depends(session_customer),
                   store: CaseStore = Depends(get_case_store), oms: OmsClient = Depends(get_oms)) -> dict:
    """D1's preview: what the rules say now, with the clause. It decides nothing and saves nothing."""
    own(store, case_id, me)
    return get_eligibility(case_id, store, oms)


@router.get("/returns/{case_id}/slots")
def my_slots(case_id: str, mode: Optional[str] = Query(default=None, pattern="^(pickup|store)$"),
             me: str = Depends(session_customer), store: CaseStore = Depends(get_case_store),
             runner: CaseRunner = Depends(get_runner)) -> dict:
    case = own(store, case_id, me)
    try:
        return {"slots": runner.services.logistics.slots(case.order_id, mode)}  # type: ignore[arg-type]
    except MockApiError as e:
        raise HTTPException(502, {"error": "logistics_error", "message": e.message}) from None


class MyResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no amount: money comes from the OMS

    type: Literal["refund", "exchange", "credit"]
    slot_id: Optional[str] = None


@router.post("/returns/{case_id}/resolution")
def my_resolution(case_id: str, body: MyResolution, me: str = Depends(session_customer),
                  store: CaseStore = Depends(get_case_store), runner: CaseRunner = Depends(get_runner)) -> dict:
    """Runs the case graph (D1, C5, T1, routing, D2, D3) and answers with the customer view."""
    own(store, case_id, me)
    try:
        case = runner.start(case_id, body.type, body.slot_id)
    except RunnerError as e:
        raise HTTPException(e.status, {"error": e.code, "message": str(e)}) from None
    return customer_view(case)


@router.post("/returns/{case_id}/handoff", status_code=201)
def my_handoff(case_id: str, body: Optional[HandoffRequest] = None, me: str = Depends(session_customer),
               store: CaseStore = Depends(get_case_store), crm: CrmClient = Depends(get_crm),
               summarizer: Summarizer = Depends(get_summarizer)) -> dict:
    own(store, case_id, me)
    return request_handoff(case_id, body, store, crm, summarizer)   # the reply never carries the summary


@router.get("/notifications")
def my_notifications(me: str = Depends(session_customer)) -> dict:
    return notifications(me)


class MyQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=MAX_QUESTION)


@router.post("/returns/{case_id}/ask")
def my_ask(case_id: str, body: MyQuestion, me: str = Depends(session_customer),
           store: CaseStore = Depends(get_case_store), oms: OmsClient = Depends(get_oms),
           svc: PolicyService = Depends(get_policy_service),
           answerer: CaseQuestionAnswerer = Depends(get_case_answerer)) -> dict:
    """A follow-up question in the chat. Facts come from the case; the policy part only if grounded."""
    case = own(store, case_id, me)
    try:
        order = oms.order(case.order_id)
    except MockApiError as e:
        raise HTTPException(502, {"error": "oms_error", "message": e.message}) from None
    with llm_trace(case.id, "case_question"):
        a = answerer.answer(customer_view(case), order, body.question, svc)
    add_trace(case, Actor.LLM if a.source == "llm" else Actor.CODE, "Customer question answered",
              f"{a.source} · prompt {a.prompt}" + (f" · {', '.join(a.citations)}" if a.citations else ""))
    audit(case.id, "LLM" if a.source == "llm" else "CODE", "Customer question answered", a.source,
          prompt=a.prompt, citations=a.citations, blocked_reasons=a.reasons[:3])
    store.save(case)
    return {"case_id": case.id, "facts": a.facts, "policy": a.policy, "citations": a.citations,
            "source": a.source, "offer_person": a.source not in ("llm", "off_topic"),
            "message": OFF_TOPIC if a.source == "off_topic" else None}
