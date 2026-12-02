"""One guard for every piece of customer text (ADR-1): before an OpenAI call, and before storing it.

`guard_text` runs the T2 injection check, then masks personal data. Refused text is never sent or
stored. Masking is the secret and ID redaction in app/shared/redaction.py.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.features.t2_guardrails.injection import Source, check_injection
from app.shared.redaction import redact


@dataclass(frozen=True)
class Guarded:
    allowed: bool
    text: str = ""                 # the masked text; empty when refused
    flags: tuple[str, ...] = ()    # injection flags when refused
    masked: bool = False           # masking changed the text


def mask_text(text: str) -> str:
    return redact(text)


def guard_text(text: str, source: Source = "chat") -> Guarded:
    check = check_injection(text, source)
    if not check.allowed:
        return Guarded(False, flags=check.flags)
    masked = mask_text(text)
    return Guarded(True, masked, masked=masked != text)
