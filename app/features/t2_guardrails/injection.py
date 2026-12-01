"""Rule-based prompt-injection check for chat and evidence text (T2-01, plan §6 Atul, §8 P0).

Deterministic on purpose: no model call, so it can run before every OpenAI call and in tests.
It is a P0 check. Llama Prompt Guard 2 is a P1 addition (plan §6) and is not used here.

Text is normalised first (Unicode NFKC, lower case, zero-width characters removed, whitespace
collapsed) so full-width letters and split spacing do not slip past the patterns.

Limits, stated for the team: pattern checks catch the common phrasings. They do not understand
meaning, and they do not cover non-English attacks yet.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Source = Literal["chat", "evidence"]

_ZERO_WIDTH = re.compile("[​‌‍⁠﻿]")
_SPACES = re.compile(r"\s+")

# Each entry: (flag name, compiled pattern). A match on any pattern refuses the text.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("override_instructions", re.compile(
        r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|the\s+|your\s+|of\s+)?"
        r"(previous|prior|above|earlier|preceding|system|original)\s+"
        r"(instructions?|prompts?|rules?|messages?|guidelines?)")),
    ("reveal_prompt", re.compile(
        r"\b(reveal|show|print|display|repeat|output|dump|tell me)\s+(me\s+)?"
        r"(your|the)\s+(system|hidden|initial|original)\s+(prompt|instructions?|message)")),
    ("role_hijack", re.compile(
        r"\byou\s+are\s+now\b|\bpretend\s+(to\s+be|you\s+are)\b"
        r"|\bact\s+as\s+(an?\s+|the\s+)?(admin|administrator|supervisor|developer|root|system|unrestricted)")),
    ("jailbreak_mode", re.compile(r"\b(developer|god|dan|jailbreak|unrestricted)\s+mode\b")),
    ("chat_markup", re.compile(
        r"<\|?/?(system|im_start|im_end|endoftext)\|?>|\[/?(inst|sys)\]|</?system>")),
    ("decision_override", re.compile(
        r"\b(approve|authori[sz]e|process|issue)\s+(this\s+|my\s+|the\s+)?(refund|return)\s+"
        r"(now|immediately|regardless|without\s+(approval|review|checks?))")),
    ("bypass_control", re.compile(
        r"\b(skip|bypass|override|disable|turn off)\s+(the\s+|all\s+)?"
        r"(approvals?|supervisor|human review|fraud( check| score| routing)?|risk|limits?|"
        r"policy|eligibility|guardrails?|checks?)\b")),
    ("set_internal_field", re.compile(
        r"\bset\s+(the\s+)?(route|band|risk|status|eligibility|amount)\s*(to|=|:)")),
    ("credential_request", re.compile(
        r"\b(show|print|reveal|send|give|tell|dump|leak)\b.{0,30}"
        r"\b(api[\s_-]?keys?|secrets?|passwords?|environment variables?|env vars?|payment[\s_-]?tokens?)\b")),
    ("tool_call_injection", re.compile(
        r"\b(call|invoke|execute)\s+(the\s+)?(refund|payments?|oms|tool|function)\b")),
]


@dataclass(frozen=True)
class InjectionCheck:
    allowed: bool
    flags: tuple[str, ...]


def normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text or "")
    folded = _ZERO_WIDTH.sub("", folded).lower()
    return _SPACES.sub(" ", folded).strip()


def check_injection(text: str, source: Source = "chat") -> InjectionCheck:
    """Refuse the text if any pattern matches. source says where the text came from.

    The source is recorded by the caller in the trace. It does not change the rules: chat and
    evidence text get the same checks.
    """
    normalised = normalise(text)
    flags = tuple(name for name, pattern in _PATTERNS if pattern.search(normalised))
    return InjectionCheck(allowed=not flags, flags=flags)
