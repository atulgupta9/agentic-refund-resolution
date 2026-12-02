"""O3-03: Locust load test for the returns API at 5x normal volume.

Target (plan §1): p95 response time < 4 s at 5x normal load. The plan gives no baseline volume; the
problem-framing deck (docs/G2_Retail_ProblemFraming.pptx, slide 17) puts 5x at ~4,300 conversations
an hour, so 1x is ~860 an hour.

One Locust task = one simulated conversation on a fresh case (each case can be started only once):
    GET  /returns/{id}/eligibility
    POST /returns/{id}/resolution   body {"type": <requested resolution from returns.csv>}
    POST /returns/{id}/approve      only if the case came back pending_approval (supervisor)
Requests are named by route template so stats group. Each conversation is also recorded as one
"CONV conversation" entry (wall time of all its calls), so per-conversation percentiles are in the CSV.

Pacing: every user runs at LOAD_RATE_PER_HOUR / users conversations per second, so the total rate is
LOAD_RATE_PER_HOUR whatever -u is. LOAD_RATE_PER_HOUR=0 means unpaced (find the capacity).
Run ONE Locust process (no --processes): the pool of unused case ids lives in this module. When the
pool is empty the run stops. Restart the server before each run: it re-seeds all 1,800 cases.

Reproduce (from the repo root, venv active; nothing is read from .env):
    export LOAD_API_KEY=$(python -c 'import secrets; print(secrets.token_urlsafe(24))')
    export LANGSMITH_TRACING=false
    python -m eval.load_server --port 18765 &          # wait for "load server ready"
    mkdir -p eval/results/load_test
    # 5x: 4,300 conversations/hour for 5 minutes
    LOAD_RATE_PER_HOUR=4300 PYTHONPATH=. locust -f eval/locustfile.py --host http://127.0.0.1:18765 \
        --headless -u 50 -r 10 -t 5m --stop-timeout 15 --only-summary \
        --csv eval/results/load_test/x5 --html eval/results/load_test/x5.html
    # restart the server, then 1x (860/hour, 3 minutes): same command with LOAD_RATE_PER_HOUR=860 -u 10 -r 5 -t 3m, prefix x1
    # restart the server, then capacity (unpaced, burns all 1,800 cases):
    #   LOAD_RATE_PER_HOUR=0 ... -u 20 -r 20 -t 3m --csv eval/results/load_test/capacity --html eval/results/load_test/capacity.html
"""

from __future__ import annotations

import csv
import os
import random
import time
from pathlib import Path

import gevent
from locust import HttpUser, events, task
from locust.exception import StopUser

ROOT = Path(__file__).resolve().parents[1]
RETURNS_CSV = ROOT / "data_policies_synthetic" / "data" / "returns.csv"
RESOLUTION_MAP = {"refund": "refund", "exchange": "exchange", "store_credit": "credit"}  # as eval/harness.py
SUPERVISOR = "LOAD-SUPERVISOR"

RATE_PER_HOUR = float(os.environ.get("LOAD_RATE_PER_HOUR", "4300"))
API_KEY = os.environ.get("LOAD_API_KEY", "")


def _load_pool() -> list[tuple[str, str]]:
    with open(RETURNS_CSV, encoding="utf-8") as f:
        rows = [(r["return_id"], RESOLUTION_MAP[r["requested_resolution"]]) for r in csv.DictReader(f)]
    random.Random(42).shuffle(rows)  # fixed seed: approvals are spread through the run, and runs repeat
    return rows


POOL = _load_pool()
_next = 0


def take_case() -> tuple[str, str] | None:
    global _next  # gevent: no preemption between these lines, so no lock needed
    if _next >= len(POOL):
        return None
    c = POOL[_next]
    _next += 1
    return c


@events.test_start.add_listener
def _check(environment, **_):
    if not API_KEY:
        raise SystemExit("set LOAD_API_KEY (the same value the load server uses)")


class Conversation(HttpUser):
    def _interval(self) -> float:
        users = max(1, self.environment.runner.target_user_count or 1)
        return users * 3600.0 / RATE_PER_HOUR  # seconds between this user's conversations

    def wait_time(self):
        if RATE_PER_HOUR <= 0:
            return 0
        # constant throughput: wait out the rest of this user's interval
        return max(0.0, self._interval() - (time.perf_counter() - self._started))

    def on_start(self):
        self.client.headers["X-API-Key"] = API_KEY
        self._started = time.perf_counter()
        if RATE_PER_HOUR > 0:
            # random phase per user, so arrivals are spread evenly instead of in spawn-time bursts
            gevent.sleep(random.uniform(0, self._interval()))

    @task
    def conversation(self):
        self._started = time.perf_counter()
        c = take_case()
        if c is None:
            self.environment.runner.quit()  # every case used: stop the run cleanly
            raise StopUser()
        cid, rtype = c
        t0 = time.perf_counter()
        ok = True
        with self.client.get(f"/returns/{cid}/eligibility", name="/returns/{id}/eligibility", catch_response=True) as r:
            if r.status_code != 200:
                ok = False
                r.failure(f"HTTP {r.status_code}")
        with self.client.post(
            f"/returns/{cid}/resolution", json={"type": rtype}, name="/returns/{id}/resolution", catch_response=True
        ) as r:
            status = None
            if r.status_code == 200:
                status = r.json().get("status")
            else:
                ok = False
                r.failure(f"HTTP {r.status_code}")
        kind = "conversation"
        if status == "pending_approval":
            kind = "conversation (with approval)"
            with self.client.post(
                f"/returns/{cid}/approve",
                json={"by": SUPERVISOR, "reason": "load test approval"},
                name="/returns/{id}/approve",
                catch_response=True,
            ) as r:
                if r.status_code != 200:
                    ok = False
                    r.failure(f"HTTP {r.status_code}")
        ms = (time.perf_counter() - t0) * 1000
        for name in ("conversation (all)", kind) if kind != "conversation" else ("conversation (all)",):
            events.request.fire(
                request_type="CONV",
                name=name,
                response_time=ms,
                response_length=0,
                exception=None if ok else RuntimeError("a call in the conversation failed"),
                context={},
            )
