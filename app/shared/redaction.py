"""Redact PII and secrets from log output (T2-04, plan §6 Atul, org data-handling rules).

Installed once, at app start, as a log-record factory. Every record from every logger is
redacted before any handler sees it, so the redaction does not depend on handler setup.

Covered: card numbers (Luhn-valid, 13 to 19 digits), Aadhaar-format numbers, PAN, US SSN format,
API-key headers and OpenAI-style keys, and the literal values of configured secret env vars.

Limits: phone numbers and free-text names are not redacted. Keep those out of log calls.
"""

from __future__ import annotations

import logging
import os
import re

_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_AADHAAR = re.compile(r"(?<!\d)\d{4}[ -]\d{4}[ -]\d{4}(?!\d)")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_API_KEY_HEADER = re.compile(r"(?i)(x-api-key['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+")
_OPENAI_STYLE_KEY = re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}")

# Env vars whose literal values must never appear in logs.
_SECRET_ENV_VARS = (
    "APP_API_KEY",
    "MOCK_API_KEY",
    "OPENAI_API_KEY",
    "LANGSMITH_API_KEY",
    "DATABASE_URL",
)
_MIN_SECRET_LEN = 8


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _redact_cards(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            return "[REDACTED:card]"
        return match.group(0)

    return _CARD_CANDIDATE.sub(repl, text)


def redact(text: str) -> str:
    out = _redact_cards(text)
    out = _AADHAAR.sub("[REDACTED:aadhaar]", out)
    out = _PAN.sub("[REDACTED:pan]", out)
    out = _SSN.sub("[REDACTED:ssn]", out)
    out = _API_KEY_HEADER.sub(r"\1[REDACTED:secret]", out)
    out = _OPENAI_STYLE_KEY.sub("[REDACTED:secret]", out)
    for name in _SECRET_ENV_VARS:
        value = os.environ.get(name, "")
        if len(value) >= _MIN_SECRET_LEN and value in out:
            out = out.replace(value, "[REDACTED:secret]")
    return out


_installed = False


def install_log_redaction() -> None:
    """Wrap the log-record factory so every record is redacted. Safe to call more than once."""
    global _installed
    if _installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:  # a bad format string must not leak its raw arguments
            message = str(record.msg)
        record.msg = redact(message)
        record.args = ()
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
        return record

    logging.setLogRecordFactory(factory)
    _installed = True
