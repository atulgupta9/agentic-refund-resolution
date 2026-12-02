"""One guard for every piece of customer text (ADR-1, C2-02): before an OpenAI call and before storing.

Order: the T2 injection check refuses the text; then `redact()` masks cards (Luhn), Aadhaar, PAN
and secret values; then Presidio masks phone numbers (India), emails, Indian IDs and person names.

Presidio's general NER labels (PERSON, LOCATION, ORGANIZATION, DATE_TIME) misfire on Hinglish and
Hindi: on returns.csv it tags "hai" as a location and "nahi ho" as a person. Masking those would
destroy the reason before the model sees it. So only identifiers are masked, and a PERSON span is
masked only when every word is a capitalised Latin word and it is not a lone first word
("Priya Sharma" is masked; "Size XL", "nahi ho" and a sentence-initial "Product" are not).

Fail closed: if Presidio cannot load or errors, the text is not allowed, so it is never sent.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, Optional

from app.features.t2_guardrails.injection import Source, check_injection
from app.shared.redaction import redact

log = logging.getLogger(__name__)

SPACY_MODEL = "en_core_web_sm"
ID_ENTITIES = ("PHONE_NUMBER", "EMAIL_ADDRESS", "CREDIT_CARD", "IBAN_CODE", "IP_ADDRESS",
               "IN_PAN", "IN_AADHAAR", "IN_PASSPORT", "IN_VOTER")
ENTITIES = ID_ENTITIES + ("PERSON",)
_NAME_WORD = re.compile(r"^[A-Z][a-z]+$")
# Presidio's Indian ID recognizers have catch-all patterns scored 0.01 that match order ids, SKUs and
# model numbers (ORD-004912, WH-1000XM5). Real hits score far higher: a PAN 0.45, a phone 0.4 or more,
# a card or email 1.0. redact() catches the exact PAN, Aadhaar and card formats first anyway.
MIN_SCORE = 0.3
_SPACY_LABELS_IGNORED = ("CARDINAL", "DATE", "EVENT", "FAC", "GPE", "LANGUAGE", "LAW", "LOC", "MONEY", "NORP",
                         "ORDINAL", "ORG", "PERCENT", "PRODUCT", "QUANTITY", "TIME", "WORK_OF_ART")


@dataclass(frozen=True)
class Guarded:
    allowed: bool
    text: str = ""                                   # the masked text; empty when not allowed
    flags: tuple[str, ...] = ()                      # injection flags when refused
    masked: bool = False                             # masking changed the text
    blocked_by: Optional[Literal["injection", "masking_unavailable"]] = None


@lru_cache(maxsize=1)
def _engines():
    from presidio_analyzer import AnalyzerEngine, PatternRecognizer, Pattern, RecognizerRegistry
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_analyzer.predefined_recognizers import (
        InAadhaarRecognizer, InPanRecognizer, InPassportRecognizer, InVoterRecognizer, PhoneRecognizer)
    from presidio_anonymizer import AnonymizerEngine

    nlp = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": SPACY_MODEL}],
        # Only names come from spaCy; every other label is ignored (and not logged on each call).
        "ner_model_configuration": {"model_to_presidio_entity_mapping": {"PERSON": "PERSON"},
                                    "labels_to_ignore": list(_SPACY_LABELS_IGNORED)}}).create_engine()
    reg = RecognizerRegistry(supported_languages=["en"])
    reg.load_predefined_recognizers(languages=["en"], nlp_engine=nlp)
    reg.remove_recognizer("PhoneRecognizer")
    reg.add_recognizer(PhoneRecognizer(supported_regions=("IN", "US", "GB")))
    for r in (InPanRecognizer(), InAadhaarRecognizer(), InPassportRecognizer(), InVoterRecognizer()):
        reg.add_recognizer(r)
    # Indian mobile numbers written without +91, e.g. 98765 43210, which the library may score low.
    reg.add_recognizer(PatternRecognizer(supported_entity="PHONE_NUMBER", name="InMobileRecognizer",
                                         patterns=[Pattern("in_mobile", r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)", 0.6)]))
    return AnalyzerEngine(nlp_engine=nlp, registry=reg, supported_languages=["en"]), AnonymizerEngine()


def _keep(text: str, r) -> bool:
    if r.entity_type != "PERSON":
        return True
    words = text[r.start:r.end].split()
    if not words or not all(_NAME_WORD.match(w) for w in words):
        return False
    return len(words) >= 2 or r.start > 0


def mask_text(text: str) -> str:
    """Mask personal data. Raises if Presidio is unavailable (callers fail closed)."""
    from presidio_anonymizer.entities import OperatorConfig

    out = redact(text)
    analyzer, anonymizer = _engines()
    results = [r for r in analyzer.analyze(out, language="en", entities=list(ENTITIES), score_threshold=MIN_SCORE)
               if _keep(out, r)]
    if not results:
        return out
    ops = {e: OperatorConfig("replace", {"new_value": f"[REDACTED:{e.lower()}]"}) for e in ENTITIES}
    return anonymizer.anonymize(text=out, analyzer_results=results, operators=ops).text


def guard_text(text: str, source: Source = "chat") -> Guarded:
    check = check_injection(text, source)
    if not check.allowed:
        return Guarded(False, flags=check.flags, blocked_by="injection")
    try:
        masked = mask_text(text)
    except Exception as e:  # masking must run before anything leaves; without it, nothing does
        log.error("PII masking unavailable: %s", type(e).__name__)
        return Guarded(False, blocked_by="masking_unavailable")
    return Guarded(True, masked, masked=masked != text)
