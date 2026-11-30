"""D2 endpoints (plan §5.5): start a resolution, approve, reject, retry a pending refund.

approve and reject are what the supervisor console (O1) calls. They resume the paused case graph.
The caller never sends an amount: money comes from the OMS inside the graph.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.workflows.runner import CaseRunner, RunnerError
from app.workflows.wiring import get_runner

router = APIRouter(tags=["d2-resolution"])


class ResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an `amount` field is refused, on purpose

    type: Literal["refund", "exchange", "credit"]
    slot_id: Optional[str] = Field(default=None, description="PU-1, PU-2 or ST-1")


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by: str = Field(min_length=1, description="supervisor identity")
    reason: Optional[str] = None


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by: str = Field(min_length=1)
    reason: str = Field(min_length=1, description="shown to the customer")


def runner_error(e: RunnerError) -> HTTPException:
    return HTTPException(e.status, {"error": e.code, "message": str(e)})


@router.post("/returns/{case_id}/resolution")
def start_resolution(case_id: str, body: ResolutionRequest, runner: CaseRunner = Depends(get_runner)) -> dict:
    try:
        case = runner.start(case_id, body.type, body.slot_id)
    except RunnerError as e:
        raise runner_error(e) from None
    return case.model_dump(mode="json")


@router.post("/returns/{case_id}/approve")
def approve(case_id: str, body: ApproveRequest, runner: CaseRunner = Depends(get_runner)) -> dict:
    try:
        case = runner.resume(case_id, {"decision": "approve", "by": body.by, "reason": body.reason})
    except RunnerError as e:
        raise runner_error(e) from None
    return case.model_dump(mode="json")


@router.post("/returns/{case_id}/reject")
def reject(case_id: str, body: RejectRequest, runner: CaseRunner = Depends(get_runner)) -> dict:
    try:
        case = runner.resume(case_id, {"decision": "reject", "by": body.by, "reason": body.reason})
    except RunnerError as e:
        raise runner_error(e) from None
    return case.model_dump(mode="json")


@router.post("/returns/{case_id}/retry-refund")
def retry_refund(case_id: str, runner: CaseRunner = Depends(get_runner)) -> dict:
    try:
        case = runner.retry_money(case_id)
    except RunnerError as e:
        raise runner_error(e) from None
    return case.model_dump(mode="json")
