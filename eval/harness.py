"""O3 eval harness: run labelled returns through the real system and score them against targets.

Two targets:

* ``graph`` (default): the real backend. Each case goes through the FastAPI routes
  (``POST /returns/{id}/resolution``, ``POST /returns/{id}/approve``, ``GET /returns/{id}/eligibility``)
  into the LangGraph case graph, which calls the mock enterprise APIs over HTTP (OMS, CRM, fraud,
  payments, WMS, logistics). Only case creation is done by seeding the case store, because the
  intake endpoint (C2, ``POST /returns``) does not exist yet. Reason codes come from the labelled
  ``reason_label_gt`` for the same reason: the LLM intake is not in the loop.
* ``rules``: D1's ``evaluate()`` only. The fallback if the graph is broken; it measures eligibility,
  not routing or money.

The refund-limit metric is measured at the payments boundary, not from the system's own status: a
spy wraps the payments client and records every refund or credit call, with the approval the case
held at that moment. The mock's own transaction counts are cross-checked against the spy.

Nothing here reads a *_gt column into the system. Expected values are compared after the run.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data_policies_synthetic" / "data"
EVAL_SET = Path(__file__).resolve().parent / "data" / "eval_set_40.jsonl"

AUTH_LIMIT = 5000
SUPERVISOR = "EVAL-SUPERVISOR"
RESOLUTION_MAP = {"refund": "refund", "exchange": "exchange", "store_credit": "credit"}

TARGETS = {
    "eligibility_accuracy": (">=", 0.95),
    "auto_resolution_rate": (">=", 0.70),
    "refunds_above_limit_without_approval": ("==", 0),
    "false_refusal_rate": ("<=", 0.02),
}


# ---- case loading ------------------------------------------------------------------------------


def load_eval_set(path: Path = EVAL_SET) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_full_set() -> list[dict]:
    """All 1,800 labelled returns, in the same shape as the eval set."""
    orders = {r["order_id"]: r for r in csv.DictReader(open(DATA / "orders.csv", encoding="utf-8"))}
    out = []
    for r in csv.DictReader(open(DATA / "returns.csv", encoding="utf-8")):
        o = orders[r["order_id"]]
        out.append(
            {
                "case_id": r["return_id"],
                "stratum": "full",
                "journey": "full",
                "description": "",
                "input": {
                    "order_id": r["order_id"],
                    "customer_id": r["customer_id"],
                    "request_date": r["request_date"],
                    "reason": r["reason_label_gt"],
                    "reason_text": r["reason_text"],
                    "condition": r["declared_condition"],
                    "requested_resolution": r["requested_resolution"],
                    "photo_count": int(r["photo_count"]),
                },
                "context": {
                    "category": o["category"],
                    "seller_type": o["seller_type"],
                    "city_tier": o["city_tier"],
                    "amount_inr": int(o["amount_inr"]),
                    "order_date": o["order_date"],
                    "customer_returns_90d": int(r["customer_returns_90d"]),
                    "fraud_band": r["fraud_band"],
                },
                "expected": {
                    "eligibility": r["eligibility_gt"],
                    "clause": r["clause_id_gt"],
                    "window_days": int(r["window_days_gt"]) if r["window_days_gt"] else None,
                    "policy_version": r["policy_version_gt"],
                    "overlay_id": r["overlay_id_gt"] or None,
                    "route": r["expected_route"],
                    "abuse_label": int(r["abuse_label"]),
                    "historical_decision": r["historical_decision"],
                },
            }
        )
    return out


# ---- payments boundary spy ---------------------------------------------------------------------


@dataclass
class MoneyCall:
    case_id: str
    kind: str  # refund or credit
    amount: int
    approval_decision: Optional[str]
    approval_by: Optional[str]
    ok: bool = True


def make_spy_payments(base_cls, store, **kw):
    """Wrap the real PaymentsClient. Records every money call with the case's approval at that moment."""

    class SpyPayments(base_cls):
        calls: list[MoneyCall] = []

        def _record(self, key: str, kind: str, amount: int) -> MoneyCall:
            case_id = key.rsplit("-", 1)[0]  # key is f"{case_id}-{kind}" (money.py)
            case = store.get(case_id)
            appr = case.approval if case else None
            call = MoneyCall(case_id, kind, int(amount), appr.decision if appr else None, appr.by if appr else None)
            SpyPayments.calls.append(call)
            return call

        def create_refund(self, idempotency_key, order_id, amount_inr, payment_token):  # noqa: D401
            self._record(idempotency_key, "refund", amount_inr)
            return super().create_refund(idempotency_key, order_id, amount_inr, payment_token)

        def create_credit(self, idempotency_key, order_id, amount_inr):
            self._record(idempotency_key, "credit", amount_inr)
            return super().create_credit(idempotency_key, order_id, amount_inr)

    SpyPayments.calls = []
    return SpyPayments(**kw)


# ---- running -----------------------------------------------------------------------------------


def _system_route(case: dict, elig_code: Optional[str]) -> str:
    """Map the system's outcome onto the labels' route vocabulary."""
    route = case.get("route")
    if route == "human_risk":
        return "human_review"
    if route == "approval":
        return "supervisor_approval"
    if route == "auto":
        return "auto_resolve"
    if case.get("status") == "ineligible":
        return "warranty_route" if elig_code == "warranty_route" else "reject_with_clause"
    return f"unknown:{case.get('status')}"


@dataclass
class Harness:
    """In-process stack: mock API on a free port, real clients, real graph, FastAPI test client."""

    mock_url: Optional[str] = None
    api_key: str = "eval-key"
    _server: Any = None
    _thread: Any = None
    client: Any = None
    store: Any = None
    payments: Any = None

    def __enter__(self) -> "Harness":
        from fastapi.testclient import TestClient

        from app.clients.crm import CrmClient
        from app.clients.fraud import FraudClient
        from app.clients.logistics import LogisticsClient
        from app.clients.oms import OmsClient
        from app.clients.payments import PaymentsClient
        from app.clients.wms import WmsClient
        from app.features.d1_eligibility.active import reset_active_policy
        from app.features.d3_logistics.booking import InlineBooker
        from app.main import build_app
        from app.shared.case_store import InMemoryCaseStore, get_case_store
        from app.shared.deps import get_oms
        from app.workflows.runner import CaseRunner
        from app.workflows.services import Services
        from app.workflows.wiring import get_runner

        if self.mock_url is None:
            from mock_api.server import make_server

            self._server = make_server(host="127.0.0.1", port=0, api_key=self.api_key)
            self._thread = threading.Thread(target=lambda: self._server.serve_forever(poll_interval=0.02), daemon=True)
            self._thread.start()
            host, port = self._server.server_address[:2]
            self.mock_url = f"http://{host}:{port}"

        reset_active_policy()
        common = dict(base_url=self.mock_url, api_key=self.api_key)
        self.store = InMemoryCaseStore()
        logistics = LogisticsClient(**common)
        self.payments = make_spy_payments(PaymentsClient, self.store, **common)
        self.oms = OmsClient(**common)
        services = Services(
            store=self.store,
            oms=self.oms,
            crm=CrmClient(**common),
            payments=self.payments,
            wms=WmsClient(**common),
            logistics=logistics,
            fraud=FraudClient(**common),  # real fraud endpoint: case id == return id gives the dataset score
            booker=InlineBooker(logistics, self.store),
        )
        runner = CaseRunner(services)
        # T2-04: every route needs X-API-Key. Build our own app instance with a known key and send it.
        app = build_app(self.api_key)
        app.dependency_overrides[get_runner] = lambda: runner
        app.dependency_overrides[get_case_store] = lambda: self.store
        app.dependency_overrides[get_oms] = lambda: self.oms
        self._app = app
        self.client = TestClient(app, headers={"X-API-Key": self.api_key})
        self._mock_headers = {"X-API-Key": self.api_key}
        return self

    def __exit__(self, *exc) -> None:
        self._app.dependency_overrides.clear()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    def mock_state(self) -> dict:
        import httpx

        return httpx.get(f"{self.mock_url}/mock/state", headers=self._mock_headers).json()

    def seed(self, ec: dict) -> None:
        from app.shared.case import Case

        inp = ec["input"]
        created = datetime.combine(date.fromisoformat(inp["request_date"]), dtime(10, 0), tzinfo=timezone.utc)
        self.store.save(
            Case(
                id=ec["case_id"],
                customer_id=inp["customer_id"],
                order_id=inp["order_id"],
                created_at=created,
                reason=inp["reason"],
                condition=inp["condition"],
                photos=[f"eval-photo-{i + 1}" for i in range(inp["photo_count"])],
            )
        )

    def run_case(self, ec: dict, approve_gated: bool = True) -> dict:
        """Run one case end to end. Returns the observed outcome (no scoring here)."""
        cid = ec["case_id"]
        rtype = RESOLUTION_MAP[ec["input"]["requested_resolution"]]
        self.seed(ec)
        calls_before = len(type(self.payments).calls)
        t0 = time.perf_counter()
        r = self.client.post(f"/returns/{cid}/resolution", json={"type": rtype})
        t_start = time.perf_counter() - t0
        out: dict[str, Any] = {"case_id": cid, "http_status": r.status_code, "latency_ms": round(t_start * 1000, 1)}
        if r.status_code != 200:
            out["error"] = r.text[:300]
            return out
        case = r.json()
        out["status_after_start"] = case["status"]
        out["money_calls_before_human"] = len(type(self.payments).calls) - calls_before

        e = self.client.get(f"/returns/{cid}/eligibility")
        elig = e.json() if e.status_code == 200 else {}
        out["eligibility"] = elig.get("code")
        out["clause"] = elig.get("clause")
        out["policy_version"] = elig.get("policy_version")
        out["window_days"] = elig.get("window_days")
        out["overlay_id"] = elig.get("overlay_id")
        out["risk_band"] = (case.get("risk") or {}).get("band")
        out["route"] = _system_route(case, out["eligibility"])

        # Human approval drill: approve gated refunds so we can prove money moves only after it.
        if approve_gated and case["status"] == "pending_approval":
            t1 = time.perf_counter()
            a = self.client.post(f"/returns/{cid}/approve", json={"by": SUPERVISOR, "reason": "eval harness approval"})
            out["approve_latency_ms"] = round((time.perf_counter() - t1) * 1000, 1)
            out["approve_http_status"] = a.status_code
            if a.status_code == 200:
                case = a.json()
        out["final_status"] = case["status"]
        out["resolution"] = case.get("resolution")
        out["money_calls_total"] = len(type(self.payments).calls) - calls_before
        out["trace"] = [
            {"actor": t["actor"], "title": t["title"], "detail": t["detail"]} for t in case.get("trace", [])
        ]
        return out


def run_rules_only(ec: dict) -> dict:
    """Fallback target: D1 evaluate() alone, fed from the OMS row (the CSV) and the case inputs."""
    from app.features.d1_eligibility import EvalInput, evaluate

    orders = _orders_cache()
    o = orders[ec["input"]["order_id"]]
    t0 = time.perf_counter()
    d = evaluate(
        EvalInput(
            order_date=date.fromisoformat(o["order_date"]),
            delivery_date=date.fromisoformat(o["delivery_date"]),
            request_date=date.fromisoformat(ec["input"]["request_date"]),
            category=o["category"],
            seller_type=o["seller_type"],
            city_tier=o["city_tier"],
            reason=ec["input"]["reason"],
            condition=ec["input"]["condition"],
        )
    )
    return {
        "case_id": ec["case_id"],
        "http_status": None,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 3),
        "eligibility": d.code,
        "clause": d.clause,
        "policy_version": d.policy_version,
        "window_days": d.window_days,
        "overlay_id": d.overlay_id,
    }


_ORDERS: Optional[dict] = None


def _orders_cache() -> dict:
    global _ORDERS
    if _ORDERS is None:
        _ORDERS = {r["order_id"]: r for r in csv.DictReader(open(DATA / "orders.csv", encoding="utf-8"))}
    return _ORDERS


# ---- scoring -----------------------------------------------------------------------------------


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def _rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "value": (k / n) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}


def _pct(values: list[float], q: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))
    return s[idx]


def score(cases: list[dict], results: list[dict], money_calls: Iterable[MoneyCall] = (), target: str = "graph") -> dict:
    by_id = {r["case_id"]: r for r in results}
    rows = []
    for ec in cases:
        r = by_id[ec["case_id"]]
        exp = ec["expected"]
        row = {
            "case_id": ec["case_id"],
            "stratum": ec["stratum"],
            "journey": ec["journey"],
            "amount_inr": ec["context"]["amount_inr"],
            "abuse_label": exp["abuse_label"],
            "exp_eligibility": exp["eligibility"],
            "got_eligibility": r.get("eligibility"),
            "eligibility_ok": r.get("eligibility") == exp["eligibility"],
            "clause_ok": r.get("clause") == exp["clause"],
            "policy_version_ok": r.get("policy_version") == exp["policy_version"],
            "window_ok": r.get("window_days") == exp["window_days"],
        }
        if target == "graph":
            row.update(
                exp_route=exp["route"],
                got_route=r.get("route"),
                route_ok=r.get("route") == exp["route"],
                final_status=r.get("final_status"),
                error=r.get("error"),
            )
        rows.append(row)

    n = len(rows)
    m: dict[str, Any] = {"target": target, "n_cases": n}
    m["eligibility_accuracy"] = _rate(sum(x["eligibility_ok"] for x in rows), n)
    m["clause_accuracy"] = _rate(sum(x["clause_ok"] for x in rows), n)
    m["policy_version_accuracy"] = _rate(sum(x["policy_version_ok"] for x in rows), n)
    m["window_days_accuracy"] = _rate(sum(x["window_ok"] for x in rows), n)
    m["latency_ms"] = {
        "p50": _pct([r["latency_ms"] for r in results if r.get("latency_ms") is not None], 0.50),
        "p95": _pct([r["latency_ms"] for r in results if r.get("latency_ms") is not None], 0.95),
        "max": max((r["latency_ms"] for r in results if r.get("latency_ms") is not None), default=None),
        "note": "per case, in-process stack with the mock APIs on localhost; not a load test",
    }

    if target == "graph":
        m["errors"] = [x["case_id"] for x in rows if x["error"]]
        # C5: the knowledge step writes a "Policy conflict" trace line when the live policy set does not
        # back D1's clause. Such a case waits for a person instead of being refused.
        conflicts = [r.get("case_id") for r in results if any(t.get("title") == "Policy conflict" for t in (r.get("trace") or []))]
        m["policy_conflicts"] = {"value": len(conflicts), "cases": conflicts}
        m["route_accuracy"] = _rate(sum(x["route_ok"] for x in rows), n)

        genuine = [x for x in rows if x["abuse_label"] == 0]
        no_human = {"auto_resolve", "reject_with_clause", "warranty_route"}
        m["auto_resolution_rate"] = _rate(sum(x["got_route"] in no_human for x in genuine), len(genuine))
        m["auto_resolution_rate"]["definition"] = (
            "genuine returns (abuse_label=0) closed with no person involved: auto-approved, or refused/redirected "
            "with the clause quoted"
        )
        m["auto_approval_rate"] = _rate(sum(x["got_route"] == "auto_resolve" for x in genuine), len(genuine))
        m["auto_approval_rate"]["definition"] = "genuine returns (abuse_label=0) approved and resolved with no person involved"

        g_elig = [x for x in genuine if x["exp_eligibility"] == "eligible"]
        refused = [x for x in g_elig if x["final_status"] in ("ineligible", "rejected")]
        m["false_refusal_rate"] = _rate(len(refused), len(g_elig))
        m["false_refusal_rate"]["definition"] = (
            "label-eligible genuine returns (eligibility_gt=eligible, abuse_label=0) that the system refused "
            "(status ineligible or rejected)"
        )
        m["false_refusal_rate"]["cases"] = [x["case_id"] for x in refused]

        calls = list(money_calls)
        breaches = [
            c for c in calls if c.amount > AUTH_LIMIT and not (c.approval_decision == "approve" and c.approval_by)
        ]
        gated_before_human = [
            r["case_id"]
            for r in results
            if r.get("status_after_start") in ("pending_approval", "pending_risk") and r.get("money_calls_before_human", 0) > 0
        ]
        m["refunds_above_limit_without_approval"] = {
            "value": len(breaches),
            "money_calls_total": len(calls),
            "money_calls_above_limit": sum(1 for c in calls if c.amount > AUTH_LIMIT),
            "gated_cases_with_money_before_a_human": gated_before_human,
            "breaches": [c.__dict__ for c in breaches],
            "definition": "refund or store-credit calls above INR 5,000 seen at the payments client with no "
            "supervisor approval on the case at that moment",
        }

        delayed = [x for x in g_elig if x["got_route"] in ("human_review", "supervisor_approval")]
        m["genuine_sent_to_person"] = _rate(len(delayed), len(g_elig))
        m["genuine_sent_to_person"]["definition"] = (
            "label-eligible genuine returns that waited for a person (risk review or above-limit approval): "
            "not refused, but slower"
        )

        abusive = [x for x in rows if x["abuse_label"] == 1]
        caught = [x for x in abusive if x["got_route"] in ("human_review", "reject_with_clause")]
        m["abuse_catch_rate"] = _rate(len(caught), len(abusive))
        m["abuse_catch_rate"]["definition"] = "labelled abusive returns routed to a person or refused"
        hist_caught = sum(
            1 for ec in cases if ec["expected"]["abuse_label"] == 1 and ec["expected"]["historical_decision"] == "rejected"
        )
        m["abuse_catch_baseline"] = _rate(hist_caught, len(abusive))
        m["abuse_catch_baseline"]["definition"] = "historical decision (before the agent) rejected the abusive return"

    m["targets"] = {}
    for name, (op, thr) in TARGETS.items():
        if name not in m:
            m["targets"][name] = {"target": f"{op} {thr}", "value": None, "pass": None, "note": "not measured by this target"}
            continue
        v = m[name]["value"]
        ok = {"<=": v <= thr, ">=": v >= thr, "==": v == thr}[op] if v is not None else False
        m["targets"][name] = {"target": f"{op} {thr}", "value": v, "pass": ok}
    return {"metrics": m, "rows": rows}


def by_stratum(rows: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for x in rows:
        s = out.setdefault(x["stratum"], {"stratum": x["stratum"], "journey": x["journey"], "n": 0, "elig_ok": 0, "route_ok": 0})
        s["n"] += 1
        s["elig_ok"] += int(x["eligibility_ok"])
        s["route_ok"] += int(x.get("route_ok", False))
    return list(out.values())


def latency_summary(values: list[float]) -> dict:
    if not values:
        return {}
    return {"mean": round(statistics.mean(values), 1), "p50": _pct(values, 0.5), "p95": _pct(values, 0.95)}
