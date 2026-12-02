"""Small payment-failure drill (20 cases, 2 injected timeouts, plus the retries-exhausted cases).

The full 100-case run is `python -m eval.failure_drill`; this keeps the same checks fast for CI.
"""

from __future__ import annotations

from eval.failure_drill import run_drill


def test_failure_drill_small(tmp_path):
    s = run_drill(n=20, every=10, out_dir=tmp_path, quiet=True)
    failed = [c for c in s["checks"] if not c["pass"]]
    assert not failed, failed
    assert s["main"]["mock_refunds_delta"] == 20  # exactly one refund per case, timeouts included
    assert s["attempts_histogram"] == {1: 18, 2: 2}
    for x in s["exhausted"]:
        assert x["parked_status"] == "refund_pending"
        assert x["mock_refunds_after_retry"] == 1
    assert (tmp_path / "report.md").exists() and (tmp_path / "results.json").exists()
