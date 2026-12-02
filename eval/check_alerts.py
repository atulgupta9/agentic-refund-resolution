"""O2-03: evaluate the alert rules in infra/alerts/rules.yml against real data we have now.

    python -m eval.check_alerts                              # offline: eval results + in-process app
    python -m eval.check_alerts --api-url http://localhost:8000   # policy check against a running API
                                                             # (reads APP_API_KEY; the key is never printed)

Prometheus is not deployed, so the rules cannot run where they are meant to. This script reads the
same thresholds from rules.yml and checks them against:

* ReturnsApiErrorRateHigh, ReturnsApiLatencyP95High: eval/results/full_graph/metrics.json (in-process
  eval, mock APIs on localhost, not a load test) and eval/results/load_test/ if it exists.
* CostPerConversationSpike: no LLM call is in the case path today (reason codes come from labels), so
  there is no cost to measure. Printed as NO DATA, never as OK.
* PolicyFeedStale: GET /policies/active (snapshot_id, loaded_at, in_sync_with_d1). Offline, the app is
  built in this process, so loaded_at is always "just now": only the sync half is meaningful there.

One line per rule and source: OK, FIRING or NO DATA, with the value. Exit 1 if any rule fires.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import secrets
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yaml

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "infra" / "alerts" / "rules.yml"
FULL_GRAPH = ROOT / "eval" / "results" / "full_graph" / "metrics.json"
LOAD_TEST = ROOT / "eval" / "results" / "load_test"


@dataclass
class Check:
    rule: str
    status: str  # OK, FIRING, NO DATA
    value: str
    source: str

    def line(self) -> str:
        return f"{self.status:<8} {self.rule:<26} {self.value}  [{self.source}]"


def load_thresholds(path: Path = RULES) -> dict[str, float]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    out: dict[str, float] = {}
    for group in doc["groups"]:
        for rule in group["rules"]:
            out[rule["alert"]] = float(rule["annotations"]["threshold"])
    return out


def _status(value: float, threshold: float) -> str:
    return "FIRING" if value > threshold else "OK"


# ---- error rate and latency ------------------------------------------------------------------

def from_eval_metrics(path: Path, th: dict[str, float]) -> list[Check]:
    src = f"{path.relative_to(ROOT)} (in-process eval, not a load test)"
    if not path.exists():
        return [Check("ReturnsApiErrorRateHigh", "NO DATA", "file missing", src),
                Check("ReturnsApiLatencyP95High", "NO DATA", "file missing", src)]
    m = json.loads(path.read_text(encoding="utf-8"))
    n = int(m.get("n_cases") or 0)
    errors = len(m.get("errors") or [])
    checks = []
    if n:
        rate = errors / n
        checks.append(Check("ReturnsApiErrorRateHigh", _status(rate, th["ReturnsApiErrorRateHigh"]),
                            f"error rate {rate:.2%} ({errors}/{n} cases) vs > {th['ReturnsApiErrorRateHigh']:.0%}", src))
    else:
        checks.append(Check("ReturnsApiErrorRateHigh", "NO DATA", "n_cases missing", src))
    p95_ms = (m.get("latency_ms") or {}).get("p95")
    if p95_ms is not None:
        p95_s = float(p95_ms) / 1000
        checks.append(Check("ReturnsApiLatencyP95High", _status(p95_s, th["ReturnsApiLatencyP95High"]),
                            f"p95 {p95_s:.3f} s vs > {th['ReturnsApiLatencyP95High']:g} s", src))
    else:
        checks.append(Check("ReturnsApiLatencyP95High", "NO DATA", "latency_ms.p95 missing", src))
    return checks


def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _metrics_json_numbers(mj: Path) -> tuple[Optional[float], Optional[float]]:
    """(p95 seconds, error rate) from a load-test metrics.json: latency_ms.p95 or p95_ms; error_rate,
    or failures/requests counts. Unknown keys give None."""
    m = json.loads(mj.read_text(encoding="utf-8"))
    lat = m.get("latency_ms") if isinstance(m.get("latency_ms"), dict) else {}
    p95_ms = _num(lat.get("p95")) if lat else None
    if p95_ms is None:
        p95_ms = _num(m.get("p95_ms"))
    err = _num(m.get("error_rate"))
    if err is None:
        reqs = _num(m.get("requests") or m.get("num_requests") or m.get("n_requests"))
        fails = _num(m.get("failures") or m.get("num_failures") or m.get("n_failures"))
        if fails is None and isinstance(m.get("errors"), list):
            fails = float(len(m["errors"]))
        if reqs and fails is not None:
            err = fails / reqs
    return (p95_ms / 1000 if p95_ms is not None else None), err


def _locust_numbers(f: Path) -> tuple[Optional[float], Optional[float]]:
    """(p95 seconds, error rate) from a locust *_stats.csv.

    Error rate from real HTTP rows only: CONV rows are whole conversations timed by the locustfile,
    and locust's Aggregated row counts them again as requests. p95 is the worst row (endpoint or
    conversation), so no slow path hides in an average.
    """
    with f.open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("Name") != "Aggregated"]
    http = [r for r in rows if r.get("Type") != "CONV"]
    reqs = sum(_num(r.get("Request Count")) or 0 for r in http)
    fails = sum(_num(r.get("Failure Count")) or 0 for r in http)
    p95s = [p for p in (_num(r.get("95%")) for r in rows) if p is not None]
    return ((max(p95s) / 1000) if p95s else None), (fails / reqs if reqs else None)


def from_load_test(folder: Path, th: dict[str, float]) -> list[Check]:
    """One error-rate and one latency line per load-test result file (x1, x5, ...)."""
    base = str(folder.relative_to(ROOT))
    files = [folder / "metrics.json"] if (folder / "metrics.json").exists() else []
    files += sorted(folder.glob("*_stats.csv")) if folder.exists() else []
    if not files:
        return [Check("ReturnsApiLatencyP95High", "NO DATA", "no load test results yet", base)]
    out = []
    for f in files:
        src = f"{base}/{f.name}"
        csv_file = f.suffix == ".csv"
        p95_s, err = _locust_numbers(f) if csv_file else _metrics_json_numbers(f)
        if err is None:
            out.append(Check("ReturnsApiErrorRateHigh", "NO DATA", "no error count found", src))
        else:
            out.append(Check("ReturnsApiErrorRateHigh", _status(err, th["ReturnsApiErrorRateHigh"]),
                             f"error rate {err:.2%} vs > {th['ReturnsApiErrorRateHigh']:.0%}", src))
        if p95_s is None:
            out.append(Check("ReturnsApiLatencyP95High", "NO DATA", "no p95 found", src))
        else:
            note = " (worst endpoint or conversation)" if csv_file else ""
            out.append(Check("ReturnsApiLatencyP95High", _status(p95_s, th["ReturnsApiLatencyP95High"]),
                             f"p95 {p95_s:.3f} s{note} vs > {th['ReturnsApiLatencyP95High']:g} s", src))
    return out


# ---- cost ------------------------------------------------------------------------------------

def cost_check(th: dict[str, float]) -> Check:
    return Check("CostPerConversationSpike", "NO DATA",
                 f"no LLM call in the case path yet, so no cost recorded (threshold > ${th['CostPerConversationSpike']:.2f}/conversation)",
                 "LangSmith usage, once the LLM intake is wired")


# ---- policy feed -----------------------------------------------------------------------------

def fetch_policy_in_process() -> dict[str, Any]:
    from fastapi.testclient import TestClient

    from app.main import build_app

    key = secrets.token_hex(16)  # throwaway key for this in-process app only
    with TestClient(build_app(key)) as client:
        r = client.get("/policies/active", headers={"X-API-Key": key})
    r.raise_for_status()
    return r.json()


def fetch_policy_http(api_url: str) -> dict[str, Any]:
    import httpx

    key = os.environ.get("APP_API_KEY", "")
    r = httpx.get(f"{api_url.rstrip('/')}/policies/active", headers={"X-API-Key": key}, timeout=10.0)
    if r.status_code == 401:
        raise RuntimeError("401 from /policies/active: set APP_API_KEY to the API's key")
    r.raise_for_status()
    return r.json()


def policy_check(active: dict[str, Any], th: dict[str, float], source: str, now: Optional[datetime] = None) -> Check:
    now = now or datetime.now(timezone.utc)
    loaded = datetime.fromisoformat(active["loaded_at"])
    age_h = (now - loaded).total_seconds() / 3600
    in_sync = bool(active.get("in_sync_with_d1"))
    firing = age_h > th["PolicyFeedStale"] or not in_sync
    value = (f"snapshot {active.get('snapshot_id')} loaded {age_h:.2f} h ago (> {th['PolicyFeedStale']:g} h fires); "
             f"in_sync_with_d1={in_sync}; live={active.get('live_overlays')} d1={active.get('d1_overlays')}")
    return Check("PolicyFeedStale", "FIRING" if firing else "OK", value, source)


# ---- main ------------------------------------------------------------------------------------

def run(api_url: Optional[str] = None) -> list[Check]:
    th = load_thresholds()
    checks = from_eval_metrics(FULL_GRAPH, th) + from_load_test(LOAD_TEST, th) + [cost_check(th)]
    if api_url:
        src = f"GET {api_url.rstrip('/')}/policies/active"
        try:
            checks.append(policy_check(fetch_policy_http(api_url), th, src))
        except Exception as e:  # noqa: BLE001 - an unreachable API is reported, not raised
            checks.append(Check("PolicyFeedStale", "NO DATA", f"policy check failed: {type(e).__name__}: {e}", src))
    else:
        src = "GET /policies/active, in-process app (loaded_at is always fresh here; the sync half is the real check)"
        checks.append(policy_check(fetch_policy_in_process(), th, src))
    return checks


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--api-url", help="check a running API (uses APP_API_KEY); default builds the app in-process")
    args = ap.parse_args(argv)
    checks = run(args.api_url)
    for c in checks:
        print(c.line())
    firing = [c for c in checks if c.status == "FIRING"]
    print(f"{len(firing)} firing, {sum(c.status == 'NO DATA' for c in checks)} no data, "
          f"{sum(c.status == 'OK' for c in checks)} ok")
    return 1 if firing else 0


if __name__ == "__main__":
    sys.exit(main())
