"""Output grounding check for the policy-quote prompt (C5; feeds T2-02).

Runs in code on every policy_quote response before anything reaches the
customer. Implements the `post_checks` in prompts/policy_quote/v1.yaml plus:
- malformed or non-JSON output is treated as ungrounded;
- non-empty customer_text must carry at least one citation;
- every `[doc_id version §clause_id]` marker in customer_text must name a
  clause that was actually supplied to the model, and one the answer quotes
  (so a window quote cannot be cited as the defect clause).

"Verbatim" means: the quote is a substring of the cited chunk's text after
collapsing runs of whitespace on both sides. Case and punctuation must match
exactly. This allows for line-wrap differences only.

Any failure gives `blocked=True, route_to_human=True` and `safe_text=None`.
The caller must not show the model's text and must hand off with the case
summary.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Union

from app.features.c5_policy.schema import PolicyChunk

_MARKER = re.compile(r"\[([^\s\[\]]+) ([^\s\[\]]+) §([^\]]+)\]")
_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


@dataclass(frozen=True)
class GroundingResult:
    blocked: bool
    route_to_human: bool
    reasons: list[str] = field(default_factory=list)
    safe_text: Optional[str] = None   # only set when the answer passed


def check_policy_quote(output: Union[str, dict],
                       supplied: Iterable[PolicyChunk]) -> GroundingResult:
    by_id = {c.chunk_id: c for c in supplied}
    by_marker = {(c.doc_id, c.version, c.clause_id) for c in by_id.values()}

    def fail(*reasons: str) -> GroundingResult:
        return GroundingResult(True, True, list(reasons))

    if isinstance(output, str):
        try:
            data = json.loads(output)
        except ValueError:
            return fail("output is not valid JSON")
    else:
        data = output
    if not isinstance(data, dict):
        return fail("output is not a JSON object")

    text = data.get("customer_text")
    citations = data.get("citations")
    grounded = data.get("grounded")
    conflict = data.get("conflict")
    if not isinstance(text, str) or not isinstance(citations, list) \
            or not isinstance(grounded, bool) or not isinstance(conflict, bool):
        return fail("output does not match the policy_quote schema")

    if conflict:
        return fail("model reported a conflict with the rules-engine decision")
    if not grounded:
        return fail("model reported it could not ground the answer")
    if not text.strip():
        return fail("empty customer_text")
    if not citations:
        return fail("customer_text has no citations")

    reasons = []
    quoted = set()
    for i, cit in enumerate(citations):
        if not isinstance(cit, dict):
            reasons.append(f"citation {i} is not an object")
            continue
        cid, quote = cit.get("chunk_id"), cit.get("quote")
        chunk = by_id.get(cid)
        if chunk is None:
            reasons.append(f"citation {i}: chunk {cid!r} was not supplied")
        elif not isinstance(quote, str) or not _norm(quote):
            reasons.append(f"citation {i}: empty quote")
        elif _norm(quote) not in _norm(chunk.text):
            reasons.append(f"citation {i}: quote is not verbatim from {cid}")
        else:
            quoted.add((chunk.doc_id, chunk.version, chunk.clause_id))

    markers = _MARKER.findall(text)
    if not markers:
        reasons.append("customer_text has no [doc_id version §clause] marker")
    for doc_id, version, clause in markers:
        key = (doc_id, version, clause.strip())
        if key not in by_marker:
            reasons.append(f"marker [{doc_id} {version} §{clause}] does not "
                           "match a supplied clause")
        elif key not in quoted:
            reasons.append(f"marker [{doc_id} {version} §{clause}] names a "
                           "clause the answer does not quote")

    if reasons:
        return fail(*reasons)
    return GroundingResult(False, False, [], safe_text=text)
