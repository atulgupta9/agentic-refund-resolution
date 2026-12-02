"""Live OpenAI check for C2-01. Runs only with C2_LIVE=1 and OPENAI_API_KEY set; skipped otherwise.

    set -a; . ./.env; set +a; C2_LIVE=1 pytest tests/features/c2_intake/test_live_openai.py
"""

import os

import pytest

from app.features.c2_intake.classifier import ReasonClassifier, openai_client_from_env

pytestmark = pytest.mark.skipif(
    os.environ.get("C2_LIVE") != "1" or not os.environ.get("OPENAI_API_KEY"),
    reason="live OpenAI test: set C2_LIVE=1 and OPENAI_API_KEY")


@pytest.mark.parametrize("text, code", [
    ("Item is defective, doesn't switch on", "defective_damaged"),
    ("size bahut chhota hai, fit nahi ho raha", "size_fit"),
    ("डिब्बा खाली था, सामान नहीं मिला", "item_missing"),
])
def test_live_model_returns_the_expected_code(text, code):
    r = ReasonClassifier(client=openai_client_from_env()).classify(text)
    assert (r.source, r.code) == ("llm", code), r.detail
