"""T2-04 acceptance: log output shows no card-like string.

Card numbers in these tests are standard test numbers (Luhn-valid), not real cards.
"""

import logging

import pytest

from app.shared.redaction import install_log_redaction, redact

install_log_redaction()


@pytest.mark.parametrize(
    "raw",
    [
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "4111111111111111",
        "5555555555554444",
    ],
)
def test_luhn_valid_card_numbers_are_redacted(raw):
    out = redact(f"charge card {raw} for refund")
    assert raw not in out
    assert "[REDACTED:card]" in out


def test_non_luhn_digit_runs_are_left_alone():
    # Order and amount values must stay readable in logs.
    text = "order ORD-000149 amount INR 5000 request 2025-07-15 1234567890123"
    assert redact(text) == text


def test_aadhaar_format_is_redacted():
    assert "2345 6789 0123" not in redact("id 2345 6789 0123 on file")


def test_pan_is_redacted():
    assert "ABCDE1234F" not in redact("PAN ABCDE1234F")


def test_us_ssn_format_is_redacted():
    assert "123-45-6789" not in redact("ssn 123-45-6789")


def test_api_key_header_value_is_redacted():
    out = redact("request headers X-API-Key: abc123secret")
    assert "abc123secret" not in out
    assert "X-API-Key" in out


def test_openai_style_key_is_redacted():
    out = redact("using sk-proj-AAAAbbbbCCCCddddEEEE1234")
    assert "sk-proj-AAAAbbbbCCCCddddEEEE1234" not in out


def test_configured_secret_value_is_redacted(monkeypatch):
    monkeypatch.setenv("MOCK_API_KEY", "super-secret-value-123")
    assert "super-secret-value-123" not in redact("calling mock with super-secret-value-123")


def test_short_env_values_are_not_treated_as_secrets(monkeypatch):
    monkeypatch.setenv("MOCK_API_KEY", "abc")
    assert redact("abc is a common word") == "abc is a common word"


def test_log_records_are_redacted_before_handlers(caplog):
    logger = logging.getLogger("test.t2_04.redaction")
    with caplog.at_level(logging.INFO, logger=logger.name):
        logger.warning("refund for card %s failed", "4111 1111 1111 1111")
        logger.info("message with %s", "sk-proj-AAAAbbbbCCCCddddEEEE1234")
    assert "4111" not in caplog.text
    assert "sk-proj-AAAA" not in caplog.text
    assert "[REDACTED:card]" in caplog.text


def test_exception_text_is_redacted(caplog):
    logger = logging.getLogger("test.t2_04.exc")
    with caplog.at_level(logging.ERROR, logger=logger.name):
        try:
            raise ValueError("bad card 4111 1111 1111 1111")
        except ValueError:
            logger.exception("payment step failed")
    assert "4111 1111 1111 1111" not in caplog.text
