"""C2 endpoint (plan §5.5): POST /returns/{id}/reason.

Send either `text` (the customer's own words, classified by C2-01) or `chip` (a reason code the
customer tapped). If the text gives no code (refused, model failed, no key), the reply says
`ask_chips: true` and the case is unchanged, so the UI shows the chips. The reason can only be
set before eligibility is decided.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.features.c2_intake.classifier import MAX_TEXT, ReasonClassifier, get_reason_classifier, llm_trace
from app.shared.audit import audit
from app.shared.case import Actor
from app.shared.case_store import CaseStore, get_case_store
from app.shared.trace import add_trace

router = APIRouter(tags=["c2-intake"])

ReasonCode = Literal["size_fit", "defective_damaged", "not_as_described", "changed_mind",
                     "wrong_item", "late_delivery", "item_missing", "other"]


class ReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Optional[str] = Field(default=None, max_length=MAX_TEXT)
    chip: Optional[ReasonCode] = None

    @model_validator(mode="after")
    def one_of(self) -> "ReasonRequest":
        if (self.text is None) == (self.chip is None):
            raise ValueError("send exactly one of text or chip")
        return self


@router.post("/returns/{case_id}/reason")
def set_reason(case_id: str, body: ReasonRequest,
               store: CaseStore = Depends(get_case_store),
               classifier: ReasonClassifier = Depends(get_reason_classifier)) -> dict:
    case = store.get(case_id)
    if case is None:
        raise HTTPException(404, {"error": "case_not_found", "message": f"no case {case_id}"})
    if case.eligibility is not None:
        raise HTTPException(409, {"error": "reason_locked",
                                  "message": "eligibility is already decided for this case"})

    if body.chip is not None:
        case.reason = body.chip
        add_trace(case, Actor.RULES, "Reason chosen", f"{body.chip} · chip")
        audit(case.id, "RULES", "Reason chosen", body.chip, source="chip")
        store.save(case)
        return {"case_id": case.id, "reason": case.reason, "source": "chip", "ask_chips": False}

    with llm_trace(case.id, "intake_reason"):
        r = classifier.classify(body.text or "")
    if r.code is not None:
        case.reason = r.code
        add_trace(case, Actor.LLM, "Reason classified", f"{r.code} · prompt {r.prompt} · model {r.model}")
        audit(case.id, "LLM", "Reason classified", r.code, prompt=r.prompt, model=r.model, masked=r.masked)
    elif r.source == "refused":
        add_trace(case, Actor.CODE, "Reason text refused", f"injection check: {', '.join(r.flags)} · chips shown")
        audit(case.id, "CODE", "Reason text refused", ",".join(r.flags), prompt=r.prompt)
    else:
        add_trace(case, Actor.CODE, "Reason not classified", f"{r.detail} · chips shown")
        audit(case.id, "CODE", "Reason not classified", r.detail, prompt=r.prompt, model=r.model)
    store.save(case)
    return {"case_id": case.id, "reason": case.reason if r.code else None, "source": r.source,
            "ask_chips": r.ask_chips, "flags": list(r.flags), "prompt": r.prompt, "model": r.model}
