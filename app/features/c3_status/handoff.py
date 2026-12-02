"""C3-02 "Talk to a person": hand-off with a case summary from the Escalation agent (plan §192).

The summary is built from the case object and the CRM profile, not from the chat transcript.
Code always builds a plain summary from the case fields. The OpenAI model can add a written note
(prompts/escalation_summary), after the same guard as intake. If the model is unavailable or its
answer is unusable, the hand-off still succeeds with the code-built summary: a customer asking
for a person never gets an error.

The summary is for staff: it includes the risk band, so the customer's reply never carries it.
The console reads it from GET /returns/{id}/handoffs. Hand-offs are kept in memory for the demo
and also written to the audit log (T3), which survives a restart when DATABASE_URL is set.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.clients.base import MockApiError
from app.clients.crm import CrmClient
from app.features.c2_intake.cases import load_case
from app.features.c2_intake.classifier import _is_reasoning_model, llm_trace, openai_client_from_env
from app.features.c2_intake.guard import guard_text
from app.shared.audit import audit
from app.shared.case import Actor, Case
from app.shared.case_store import CaseStore, get_case_store
from app.shared.notify import notify
from app.shared.trace import add_trace

log = logging.getLogger(__name__)
router = APIRouter(tags=["c3-handoff"])

PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "escalation_summary" / "v1.yaml"
MAX_SUMMARY = 900
CUSTOMER_TEXT_FIELDS = ("symptom",)   # free text from the customer inside the facts
CUSTOMER_MESSAGE = ("I've shared the full case summary with a team member, so you won't need to repeat "
                    "anything. They'll join this chat shortly.")

_lock = threading.Lock()
_handoffs: dict[str, list[dict]] = {}


def case_facts(case: Case, profile: Optional[dict]) -> dict[str, Any]:
    e, r = case.eligibility, case.risk
    return {
        "case_id": case.id, "order_id": case.order_id, "status": case.status.value,
        "item": case.item.model_dump() if case.item else None,
        "delivered": str(case.order.delivered) if case.order and case.order.delivered else None,
        "reason": case.reason, "condition": case.condition, "symptom": case.symptom, "photos": len(case.photos),
        "eligibility": ({"result": e.result, "clause": e.clause, "citation": e.citation, "policy_version": e.policy_version,
                         "window_days": e.window_days, "days_since_delivery": e.days_since_delivery} if e else None),
        "risk_band": r.band if r else None, "risk_signals": list(r.signals) if r else [],
        "route": case.route,
        "resolution": case.resolution.type if case.resolution else None,
        "customer_returns_90d": (profile or {}).get("returns_last_90d"),
        "recent_steps": [t.title for t in case.trace[-6:]],
    }


def plain_summary(f: dict[str, Any]) -> str:
    item = f["item"] or {}
    parts = [f"{f['case_id']} for order {f['order_id']}: {item.get('name', 'item')} "
             f"({item.get('category', '?')}, ₹{item.get('price', '?')}), delivered {f['delivered'] or 'not yet'}."]
    parts.append(f"Reason: {f['reason'] or 'not given yet'}; condition: {f['condition'] or 'not given yet'}"
                 + (f"; symptom: {f['symptom']}" if f["symptom"] else "") + f"; photos: {f['photos']}.")
    e = f["eligibility"]
    parts.append(f"Eligibility: {e['result']} under {e['clause']} {e['citation'] or '(no citation: policy conflict)'}, "
                 f"day {e['days_since_delivery']} of {e['window_days']}." if e else "Eligibility: not decided yet.")
    parts.append(f"Risk band: {f['risk_band'] or 'not scored yet'}"
                 + (f" ({', '.join(f['risk_signals'])})" if f["risk_signals"] else "")
                 + (f"; returns in the last 90 days: {f['customer_returns_90d']}" if f["customer_returns_90d"] is not None else "")
                 + ".")
    parts.append(f"Status: {f['status']}" + (f", route {f['route']}" if f["route"] else "")
                 + (f", resolution asked: {f['resolution']}" if f["resolution"] else "") + ".")
    return " ".join(parts)


class Summarizer:
    """Writes the staff note with the OpenAI model. Returns None whenever it cannot be trusted."""

    def __init__(self, client: Any = None, model: Optional[str] = None):
        import os
        raw = yaml.safe_load(PROMPT_PATH.read_text(encoding="utf-8"))
        self.client = client
        self.model = model or os.environ.get("OPENAI_MODEL") or "gpt-5-mini"
        self.prompt = f"{raw['id']} v{raw['version']}"
        self.system = raw["system"].format()
        self.user_template = raw["user_template"]
        self.params = {k: v for k, v in (raw.get("model_params") or {}).items() if k != "response_format"}

    def write(self, facts: dict[str, Any]) -> Optional[dict[str, Any]]:
        if self.client is None:
            return None
        # Only the customer's own words are guarded and masked. The other facts are made by code
        # (ids, clause, SKU); masking them would garble them (Presidio reads ORD-000006 as a PAN).
        facts = dict(facts)
        for key in CUSTOMER_TEXT_FIELDS:
            if facts.get(key):
                g = guard_text(str(facts[key]), "evidence")
                if g.blocked_by == "masking_unavailable":
                    log.warning("escalation summary not sent: masking unavailable")
                    return None
                facts[key] = g.text if g.allowed else "[withheld: failed the injection check]"
        params = dict(self.params)
        if not _is_reasoning_model(self.model):
            params.pop("reasoning_effort", None)
            params["temperature"] = 0
        schema = {"name": "escalation_summary", "strict": True, "schema": {
            "type": "object", "additionalProperties": False, "required": ["summary", "open_questions"],
            "properties": {"summary": {"type": "string"},
                           "open_questions": {"type": "array", "items": {"type": "string"}}}}}
        try:
            resp = self.client.chat.completions.create(
                model=self.model, response_format={"type": "json_schema", "json_schema": schema},
                messages=[{"role": "system", "content": self.system},
                          {"role": "user", "content": self.user_template.format(
                              facts=json.dumps(facts, ensure_ascii=False))}], **params)
            out = json.loads(resp.choices[0].message.content or "")
        except Exception as e:
            log.warning("escalation summary failed: %s", type(e).__name__)
            return None
        summary, questions = out.get("summary"), out.get("open_questions")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_SUMMARY \
                or not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
            return None
        return {"summary": summary.strip(), "open_questions": [q.strip() for q in questions[:3] if q.strip()],
                "prompt": self.prompt, "model": self.model}


@lru_cache(maxsize=1)
def get_summarizer() -> Summarizer:
    return Summarizer(client=openai_client_from_env())


@lru_cache(maxsize=1)
def get_crm() -> CrmClient:
    return CrmClient()


class HandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Optional[str] = Field(default=None, max_length=500, description="what the customer typed, if anything")


@router.post("/returns/{case_id}/handoff", status_code=201)
def request_handoff(case_id: str, body: Optional[HandoffRequest] = None,
                    store: CaseStore = Depends(get_case_store),
                    crm: CrmClient = Depends(get_crm),
                    summarizer: Summarizer = Depends(get_summarizer)) -> dict:
    case = load_case(store, case_id)
    try:
        profile = crm.customer_profile(case.customer_id)
    except (MockApiError, Exception) as e:          # the hand-off must not fail on the CRM
        log.warning("CRM profile unavailable for hand-off: %s", type(e).__name__)
        profile = None
    facts = case_facts(case, profile)
    note = None
    if body and body.note and body.note.strip():
        g = guard_text(body.note.strip(), "chat")
        note = g.text if g.allowed else f"[customer note withheld: {g.blocked_by}]"
    with llm_trace(case.id, "escalation_summary"):
        ai = summarizer.write(facts)
    record = {
        "handoff_id": "HO-" + uuid.uuid4().hex[:10].upper(), "case_id": case.id,
        "at": datetime.now(timezone.utc).isoformat(),
        "summary": plain_summary(facts), "ai_summary": ai, "customer_note": note, "facts": facts,
    }
    with _lock:
        _handoffs.setdefault(case.id, []).append(record)
    add_trace(case, Actor.HUMAN, "Agent hand-off requested",
              "case summary attached · " + (f"note by {ai['prompt']} · model {ai['model']}" if ai else "code-built summary"))
    audit(case.id, "HUMAN", "Hand-off requested", record["handoff_id"], summary=record["summary"],
          ai_summary=(ai or {}).get("summary"), prompt=(ai or {}).get("prompt"))
    notify(case.customer_id, case.id, f"A team member will join your chat about {case.id} shortly.")
    store.save(case)
    return {"handoff_id": record["handoff_id"], "case_id": case.id, "message": CUSTOMER_MESSAGE}


@router.get("/returns/{case_id}/handoffs")
def list_handoffs(case_id: str, store: CaseStore = Depends(get_case_store)) -> dict:
    """For staff (the console). Carries the risk band, so it is never a customer route."""
    load_case(store, case_id)
    with _lock:
        return {"case_id": case_id, "handoffs": list(_handoffs.get(case_id, []))}


def clear_handoffs_for_tests() -> None:
    with _lock:
        _handoffs.clear()


def clear_handoffs(case_id: str) -> None:
    """One case's hand-offs (C4 demo reset)."""
    with _lock:
        _handoffs.pop(case_id, None)
