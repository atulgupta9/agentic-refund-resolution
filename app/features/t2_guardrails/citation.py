"""Citation check at sentence level (T2-02, plan §6 Atul, §8 P0).

C5's `check_policy_quote` already blocks an answer with no clause marker, and blocks any marker
that does not name a supplied clause that the answer quotes verbatim. That check is per answer.
T2-02 asks for per claim: each policy sentence must carry its own clause ID. This module adds that
rule on top of C5's check, so one uncited policy sentence blocks the whole answer.

Rules:
1. The customer text is split into sentences on full stops, question marks and exclamation marks
   followed by whitespace. A closing quote or bracket after the stop does not stop the split.
2. A marker at the start of a fragment (for example `[return_policy v3 §RP-v3-WIN-ELEC-FP]` after a
   full stop) cites the sentence before it.
3. A sentence is cited only if it has a marker and nothing but punctuation or spaces after its last
   marker. So the marker goes at the end of the claim it cites.
4. Every sentence must be cited. One uncited sentence blocks the whole answer, even when the
   other sentences are cited.

Limits, stated for the team: a non-policy greeting also needs a marker, so keep policy wording apart
from greetings in the customer-facing text. Abbreviations such as "e.g. " split early, which can only
make the check stricter, never looser.
"""

from __future__ import annotations

import json
import re
from typing import Iterable, Union

from app.features.c5_policy.grounding import _MARKER, GroundingResult, check_policy_quote
from app.features.c5_policy.schema import PolicyChunk

# Boundary after . ! ? , optionally after a closing quote or bracket. Each alternative has a
# fixed-width lookbehind, which Python's re requires.
_BOUNDARY = re.compile(r"(?<=[.!?][\"”’)\]])\s+|(?<=[.!?])\s+")
_LEAD_MARKER = re.compile(r"^(\[[^\s\[\]]+ [^\s\[\]]+ §[^\]]+\])\s*")


def split_sentences(text: str) -> list[str]:
    """Split on sentence boundaries. A marker at the start of a fragment cites the sentence before it."""
    parts = [p.strip() for p in _BOUNDARY.split(text or "") if p.strip()]
    sentences: list[str] = []
    for part in parts:
        lead = _LEAD_MARKER.match(part)
        if lead and sentences:
            sentences[-1] = f"{sentences[-1]} {lead.group(1)}"
            part = part[lead.end():].strip()
        if part:
            sentences.append(part)
    return sentences


def is_cited(sentence: str) -> bool:
    """A marker exists, and only punctuation or spaces follow the last one."""
    last = None
    for last in _MARKER.finditer(sentence):
        pass
    if last is None:
        return False
    return not any(ch.isalnum() for ch in sentence[last.end():])


def check_cited_answer(output: Union[str, dict], supplied: Iterable[PolicyChunk]) -> GroundingResult:
    """C5's grounding check first, then the per-sentence rule. Blocked answers have no safe_text."""
    supplied = list(supplied)
    base = check_policy_quote(output, supplied)
    if base.blocked:
        return base

    data = json.loads(output) if isinstance(output, str) else output
    text = data["customer_text"]
    uncited = [s for s in split_sentences(text) if not is_cited(s)]
    if uncited:
        return GroundingResult(True, True, [f"sentence has no clause ID: {s!r}" for s in uncited])
    return GroundingResult(False, False, [], safe_text=text)
