"""O2-03 and O3-04: the alert checker and the drift check run and say something sensible.

    pytest eval/test_ops_checks.py -q
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

from eval import check_alerts, drift_check

RULES = {"ReturnsApiErrorRateHigh", "ReturnsApiLatencyP95High", "CostPerConversationSpike", "PolicyFeedStale"}


def test_every_rule_has_a_threshold():
    th = check_alerts.load_thresholds()
    assert set(th) == RULES
    assert all(v > 0 for v in th.values())


def test_check_alerts_offline_prints_one_line_per_rule(capsys):
    check_alerts.main([])
    out = capsys.readouterr().out
    for rule in RULES:
        assert rule in out
    for line in out.splitlines()[:-1]:
        assert line.split()[0] in ("OK", "FIRING", "NO")  # "NO DATA"
    assert "CostPerConversationSpike" in out and "NO DATA" in out  # no cost data: never reported as OK


def test_policy_check_fires_when_stale_or_out_of_sync():
    th = check_alerts.load_thresholds()
    now = datetime.now(timezone.utc)
    fresh = {"snapshot_id": "x", "loaded_at": now.isoformat(), "in_sync_with_d1": True}
    assert check_alerts.policy_check(fresh, th, "t", now).status == "OK"
    old = {**fresh, "loaded_at": (now - timedelta(hours=25)).isoformat()}
    assert check_alerts.policy_check(old, th, "t", now).status == "FIRING"
    assert check_alerts.policy_check({**fresh, "in_sync_with_d1": False}, th, "t", now).status == "FIRING"


def test_drift_check_writes_a_report(tmp_path, capsys):
    out = tmp_path / "report.md"
    assert drift_check.main(["--out", str(out)]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert first.startswith(("DRIFT", "NO DRIFT")) and "PSI" in first
    text = out.read_text(encoding="utf-8")
    assert "| Reason |" in text and "Verdict" in text


def test_drift_check_flags_a_real_shift(tmp_path, capsys):
    # Baseline: even split. This month: almost all size_fit. Must be DRIFT.
    data = tmp_path / "returns.csv"
    with data.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["request_date", "reason_label_gt"])
        for i in range(400):
            w.writerow(["2026-09-15", ["size_fit", "wrong_item", "changed_mind", "other"][i % 4]])
        for i in range(100):
            w.writerow(["2026-10-15", "size_fit" if i < 90 else "other"])
    drift_check.main(["--data", str(data), "--out", str(tmp_path / "r.md")])
    assert capsys.readouterr().out.startswith("DRIFT")
