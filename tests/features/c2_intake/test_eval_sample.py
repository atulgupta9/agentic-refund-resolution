"""The C2-01 eval sample, without calling the model."""

from eval.intake.run_intake_eval import distinct_texts, stratified
from app.features.c2_intake.reasons import REASON_CODES


def test_sample_covers_every_code_and_both_indian_languages():
    rows = distinct_texts()
    assert {r["label"] for r in rows} == set(REASON_CODES)
    sample = stratified(rows, 20)
    assert len(sample) == 20 and len({r["text"] for r in sample}) == 20
    assert {r["label"] for r in sample} == set(REASON_CODES)
    assert {"en", "hi", "hinglish"} <= {r["language"] for r in sample}
    assert stratified(rows, 20) == sample                   # seeded, so the report can be rerun
