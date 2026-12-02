"""C5 knowledge agent in the chat: answers a customer's follow-up question about their return.

Code states the facts (status, amount, pickup) from the case: they are never left to the model.
The OpenAI model (prompts/case_question) only adds what the policy says, and that part is shown
only if it passes every check:
- the question passed the C2 guard (injection check, PII masking) before the call;
- grounding.check_policy_quote: each quote is verbatim from a clause in force for this order, and
  each [doc version §clause] marker names a quoted clause;
- every number in the answer appears in a quoted clause or in the case facts (no invented days).
If anything fails, the reply is the facts plus "I can't confirm the policy wording" and an offer of
a person. It never guesses.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Optional

import yaml

from app.features.c2_intake.classifier import _is_reasoning_model, openai_client_from_env
from app.features.c2_intake.guard import guard_text
from app.features.c5_policy.grounding import check_policy_quote
from app.features.c5_policy.schema import PolicyChunk
from app.features.c5_policy.service import PolicyService

log = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "case_question" / "v1.yaml"
MAX_QUESTION = 500
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
FALLBACK = "I can't confirm the policy wording for that here. A team member can help: use \"Talk to a person\"."
OFF_TOPIC = "I can only help with this return and CartNova's return policy. Is there anything about your return I can help with?"


@dataclass(frozen=True)
class Answer:
    facts: str                         # from code, always shown
    policy: Optional[str] = None       # the model's grounded explanation, only if every check passed
    citations: list[str] = field(default_factory=list)
    source: str = "facts"              # "llm" when policy is set; "off_topic", "refused" or "fallback" otherwise
    reasons: list[str] = field(default_factory=list)   # why the model's text was not used (never shown)
    prompt: str = ""


def facts_line(view: dict[str, Any]) -> str:
    """The case facts in one plain line, from the customer view (never from the model)."""
    parts = [view["status_tag"]["text"]]
    lg = view.get("logistics") or {}
    if lg.get("mode"):
        parts.append(("Store drop" if lg["mode"] == "store" else "Pickup") + f": {lg.get('state') or 'pending'}.")
    return " ".join(parts)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(text)}


def numbers_are_backed(text: str, quoted: list[str], facts: str) -> bool:
    """Every number in the answer appears in a quoted clause or in the facts."""
    backed = _numbers(" ".join(quoted)) | _numbers(facts)
    marker_free = re.sub(r"\[[^\]]*\]", " ", text)           # clause ids like RP-v3-REF-01 are not claims
    return _numbers(marker_free) <= backed


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip().strip('"“”').rstrip(".").strip()


def add_missing_markers(out: dict[str, Any], clauses: list[PolicyChunk]) -> dict[str, Any]:
    """The model often cites a clause correctly but leaves the [doc version §clause] marker, or the
    quote itself, out of its text. For each citation whose quote is verbatim in a supplied clause,
    code appends the marker, and the exact quote too when the text does not already contain it, so
    the customer always sees the policy's own words. Any other citation is left as it is, for
    check_policy_quote to block."""
    text, cits = out.get("customer_text"), out.get("citations")
    if not isinstance(text, str) or not text.strip() or not isinstance(cits, list) or not cits \
            or re.search(r"\[[^\]]+§[^\]]+\]", text):
        return out
    by_id = {c.chunk_id: c for c in clauses}
    extra = []
    for cit in cits:
        chunk = by_id.get(cit.get("chunk_id")) if isinstance(cit, dict) else None
        quote = cit.get("quote") if isinstance(cit, dict) else None
        if chunk is None or not isinstance(quote, str) or not _norm(quote) or _norm(quote) not in _norm(chunk.text):
            return out                                  # not verifiable: let the grounding check block it
        marker = f"[{chunk.doc_id} {chunk.version} §{chunk.clause_id}]"
        extra.append(marker if _norm(quote) in _norm(text) else f"“{quote.strip()}” {marker}")
    return {**out, "customer_text": text.rstrip() + " " + " ".join(dict.fromkeys(extra))}


class CaseQuestionAnswerer:
    def __init__(self, client: Any = None, model: Optional[str] = None) -> None:
        raw = yaml.safe_load(PROMPT_PATH.read_text(encoding="utf-8"))
        self.client = client
        self.model = model or os.environ.get("OPENAI_MODEL") or "gpt-5-mini"
        self.prompt = f"{raw['id']} v{raw['version']}"
        self.system = raw["system"].format()
        self.user_template = raw["user_template"]
        self.params = {k: v for k, v in (raw.get("model_params") or {}).items() if k != "response_format"}

    def clauses_for(self, svc: PolicyService, order: dict[str, Any], question: str,
                    cited: Optional[str]) -> list[PolicyChunk]:
        snap = svc.index.snapshot
        args = (date.fromisoformat(order["order_date"]), order["category"], order["city_tier"], order["seller_type"])
        ranker = getattr(svc, "ranker", None)              # pgvector once C5-01 (#16) is merged, else BM25
        chunks = [h.chunk for h in snap.retrieve(question, *args, k=3, ranker=ranker.run() if ranker else None)]
        if cited:                                           # the clause the decision rests on, if in force
            hit = snap.clause(cited, *args)
            if hit and hit.chunk.chunk_id not in {c.chunk_id for c in chunks}:
                chunks.insert(0, hit.chunk)
        return chunks

    def answer(self, view: dict[str, Any], order: dict[str, Any], question: str, svc: PolicyService) -> Answer:
        facts = facts_line(view)
        g = guard_text(question.strip()[:MAX_QUESTION], "chat")
        if not g.allowed:
            return Answer(facts, source="refused", reasons=[g.blocked_by or "refused"], prompt=self.prompt)
        if self.client is None:
            return Answer(facts, source="fallback", reasons=["no OpenAI client"], prompt=self.prompt)
        e = view.get("eligibility") or {}
        clauses = self.clauses_for(svc, order, g.text, e.get("clause"))
        case = {"status": view["status"], "status_text": view["status_tag"]["text"],
                "resolution": view.get("resolution"), "logistics": view.get("logistics"),
                "eligibility": {k: e.get(k) for k in ("result", "clause", "window_days")} if e else None}
        clause_block = json.dumps([{"chunk_id": c.chunk_id, "doc_id": c.doc_id, "version": c.version,
                                    "clause_id": c.clause_id, "text": c.text} for c in clauses], ensure_ascii=False)
        params = dict(self.params)
        if not _is_reasoning_model(self.model):
            params.pop("reasoning_effort", None)
            params["temperature"] = 0
        schema = {"name": "case_question", "strict": True, "schema": {
            "type": "object", "additionalProperties": False,
            "required": ["on_topic", "customer_text", "citations", "grounded", "conflict"],
            "properties": {"on_topic": {"type": "boolean"}, "customer_text": {"type": "string"},
                           "grounded": {"type": "boolean"},
                           "conflict": {"type": "boolean"},
                           "citations": {"type": "array", "items": {
                               "type": "object", "additionalProperties": False, "required": ["chunk_id", "quote"],
                               "properties": {"chunk_id": {"type": "string"}, "quote": {"type": "string"}}}}}}}
        try:
            resp = self.client.chat.completions.create(
                model=self.model, response_format={"type": "json_schema", "json_schema": schema},
                messages=[{"role": "system", "content": self.system},
                          {"role": "user", "content": self.user_template.format(
                              case=json.dumps(case, ensure_ascii=False), clauses=clause_block, question=g.text)}],
                **params)
            out = json.loads(resp.choices[0].message.content or "")
        except Exception as ex:
            log.warning("case question failed: %s", type(ex).__name__)
            return Answer(facts, source="fallback", reasons=[f"model call failed ({type(ex).__name__})"], prompt=self.prompt)
        if out.get("on_topic") is False:                 # no clause for a question that is not about the return
            return Answer(facts, source="off_topic", reasons=["model marked the question off topic"], prompt=self.prompt)
        out = add_missing_markers(out, clauses)
        check = check_policy_quote(out, clauses)
        if check.blocked:
            return Answer(facts, source="fallback", reasons=check.reasons, prompt=self.prompt)
        quotes = [c["quote"] for c in out["citations"]]
        if not numbers_are_backed(out["customer_text"], quotes, facts):
            return Answer(facts, source="fallback", reasons=["a number in the answer is not in the clause or the case"],
                          prompt=self.prompt)
        markers = re.findall(r"\[[^\]]+§[^\]]+\]", out["customer_text"])
        return Answer(facts, policy=out["customer_text"].strip(), citations=markers, source="llm", prompt=self.prompt)


_answerer: Optional[CaseQuestionAnswerer] = None


def get_case_answerer() -> CaseQuestionAnswerer:
    global _answerer
    if _answerer is None:
        _answerer = CaseQuestionAnswerer(client=openai_client_from_env())
    return _answerer
