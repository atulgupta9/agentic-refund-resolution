"""Payment-failure drill: the refund path survives payments timeouts without double refunds.

    python -m eval.failure_drill [--n 100] [--every 10] [--out eval/results/failure_drill]

Runs eligible refund cases from the full labelled set through the real stack (FastAPI routes, the
LangGraph case graph, the mock enterprise APIs over HTTP), using eval/harness.py.

Part A (main drill): before every Nth case's refund, the mock's one-shot payments timeout is armed
(the same flag as POST /mock/control/payments-timeout). The mock records that refund but the
response is lost (504). D2 (money.py) must retry with the same idempotency key and get the first
refund back, so the mock ends with exactly one refund per case.

Part B (retries exhausted): the payments partner is unreachable on every attempt. The mock flag
cannot do this: the mock records the refund before it sends the 504 and replays it on the next call
with the same key. So the failure is injected in the payments client instead (a connect timeout
before the request leaves the app). The case must park in refund_pending with no refund made. Then
the outage is cleared, POST /returns/{id}/retry-refund is called and exactly one refund must land.
Part B2 is the mixed version: the mock records the refund and loses the response, then every
later attempt fails in the client. The retry must still leave exactly one refund.

Real sleeps are replaced by a recording no-op; the real backoff schedule (2, 4, 8 s) is kept and
reported. Nothing is sent to LangSmith: the drill refuses to run if tracing is switched on.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Optional

from eval import harness as H

OUT = Path(__file__).resolve().parent / "results" / "failure_drill"
FAIL_WORDS = ("fail",)  # customer-facing text must never say failed / failure


# ---- case selection ----------------------------------------------------------------------------


def select_cases(n: int, every: int) -> list[dict]:
    """Eligible refund cases: mostly auto-resolve, plus above-limit ones that need approval.

    Above-limit cases sit at positions ending in 5 and at every other armed position (10, 30, 50,
    ...), so half the injected timeouts land on the approve call and half on an auto refund.
    """
    rows = sorted(H.load_full_set(), key=lambda r: r["case_id"])
    refunds = [r for r in rows if r["input"]["requested_resolution"] == "refund" and r["expected"]["eligibility"] == "eligible"]
    auto = [r for r in refunds if r["expected"]["route"] == "auto_resolve"]
    gated = [r for r in refunds if r["expected"]["route"] == "supervisor_approval"]
    out: list[dict] = []
    ai = gi = 0
    for pos in range(1, n + 1):
        want_gated = pos % 10 == 5 or (pos % every == 0 and (pos // every) % 2 == 1)
        if want_gated and gi < len(gated):
            out.append(gated[gi])
            gi += 1
        else:
            out.append(auto[ai])
            ai += 1
    return out


def spare_auto_cases(used: set[str], k: int) -> list[dict]:
    rows = sorted(H.load_full_set(), key=lambda r: r["case_id"], reverse=True)
    return [
        r
        for r in rows
        if r["case_id"] not in used
        and r["input"]["requested_resolution"] == "refund"
        and r["expected"]["route"] == "auto_resolve"
        and r["expected"]["eligibility"] == "eligible"
    ][:k]


# ---- instrumentation ---------------------------------------------------------------------------


class Probe:
    """Wraps the payments client and the retry sleep. Records every attempt and what the customer saw."""

    def __init__(self, h: H.Harness):
        from app.workflows.wiring import get_runner

        self.h = h
        self.services = h._app.dependency_overrides[get_runner]().services
        self.backoff = tuple(self.services.backoff)
        self.attempts: list[dict] = []  # one row per create_refund call made by the app
        self.sleeps: list[dict] = []  # one row per backoff wait, with a snapshot of the case
        self.current: Optional[str] = None
        self.outage: Optional[Callable[[str, int], bool]] = None  # (key, attempt_no) -> fail before sending?
        self.on_sleep: Optional[Callable[[], None]] = None
        self._orig = h.payments.create_refund  # the harness spy's bound method (calls the mock)
        h.payments.create_refund = self._create_refund  # instance attribute: this object only
        self.services.sleep = self._sleep

    def _create_refund(self, idempotency_key, order_id, amount_inr, payment_token):
        import httpx

        n = sum(1 for a in self.attempts if a["key"] == idempotency_key) + 1
        row = {"case_id": self.current, "key": idempotency_key, "attempt": n, "amount": int(amount_inr)}
        self.attempts.append(row)
        if self.outage and self.outage(idempotency_key, n):
            row.update(outcome="client_connect_timeout", sent=False)
            raise httpx.ConnectTimeout("drill: payments partner unreachable (injected in the client)")
        try:
            out = self._orig(idempotency_key, order_id, amount_inr, payment_token)
        except Exception as e:  # noqa: BLE001 - recorded, then re-raised for money.py to classify
            row.update(outcome=f"error {getattr(e, 'status', '')} {getattr(e, 'code', type(e).__name__)}".strip(), sent=True)
            raise
        row.update(outcome="ok", sent=True, refund_id=out.get("refund_id"))
        return out

    def _sleep(self, seconds: float) -> None:
        from app.shared.notify import memory_notifications

        case = self.h.store.get(self.current) if self.current else None
        self.sleeps.append(
            {
                "case_id": self.current,
                "seconds": seconds,
                "status_during_failure": case.status.value if case else None,
                "notifications_so_far": [m["text"] for m in memory_notifications() if m["case_id"] == self.current],
            }
        )
        if self.on_sleep:
            self.on_sleep()

    def arm_mock_timeout(self, armed: bool = True) -> None:
        import httpx

        r = httpx.post(
            f"{self.h.mock_url}/mock/control/payments-timeout", json={"armed": armed}, headers=self.h._mock_headers
        )
        r.raise_for_status()

    def for_case(self, cid: str, key: str = "attempts") -> list[dict]:
        return [a for a in getattr(self, key) if a["case_id"] == cid]


def notifications(cid: str) -> list[str]:
    from app.shared.notify import memory_notifications

    return [m["text"] for m in memory_notifications() if m["case_id"] == cid]


def has_fail_word(texts: list[str]) -> list[str]:
    return [t for t in texts if any(w in t.lower() for w in FAIL_WORDS)]


# ---- part A ------------------------------------------------------------------------------------


def run_main_drill(h: H.Harness, p: Probe, cases: list[dict], every: int) -> dict:
    refunds_before = h.mock_state()["refunds"]
    rows = []
    leaks = []
    for pos, ec in enumerate(cases, start=1):
        cid = ec["case_id"]
        armed = pos % every == 0
        p.current = cid
        if armed:
            p.arm_mock_timeout(True)
        try:
            r = h.run_case(ec, approve_gated=True)
        except Exception as e:  # noqa: BLE001 - the test client re-raises server errors: that is a crash
            r = {"case_id": cid, "error": f"{type(e).__name__}: {e}"}
        still_armed = h.mock_state()["payments_timeout_armed"]
        if still_armed:
            leaks.append(cid)
            p.arm_mock_timeout(False)
        att = p.for_case(cid)
        sl = p.for_case(cid, "sleeps")
        final = h.store.get(cid)
        rows.append(
            {
                "pos": pos,
                "case_id": cid,
                "amount_inr": ec["context"]["amount_inr"],
                "expected_route": ec["expected"]["route"],
                "route": r.get("route"),
                "timeout_injected": armed,
                "http_status": r.get("http_status"),
                "approve_http_status": r.get("approve_http_status"),
                "error": r.get("error"),
                "final_status": final.status.value if final else None,
                "attempts": len(att),
                "keys": sorted({a["key"] for a in att}),
                "attempt_outcomes": [a.get("outcome") for a in att],
                "refund_ids": sorted({a["refund_id"] for a in att if a.get("refund_id")}),
                "status_during_failure": [s["status_during_failure"] for s in sl],
                "notifications_during_failure": sl[0]["notifications_so_far"] if sl else [],
                "notifications": notifications(cid),
                "trace_titles": [t["title"] for t in r.get("trace", [])] + [t["detail"] for t in r.get("trace", [])],
                "flag_left_armed": cid in leaks,
            }
        )
    p.current = None
    refunds_after = h.mock_state()["refunds"]
    return {"rows": rows, "mock_refunds_delta": refunds_after - refunds_before, "leaks": leaks}


def check_main(res: dict) -> list[dict]:
    rows = res["rows"]
    refund_rows = [x for x in rows if x["attempts"] > 0]
    injected = [x for x in rows if x["timeout_injected"]]
    all_keys = [k for x in rows for k in x["keys"]]
    all_refund_ids = [rid for x in rows for rid in x["refund_ids"]]
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "pass": bool(ok), "detail": detail})

    crashed = [x["case_id"] for x in rows if x["error"] or x["http_status"] != 200 or x["approve_http_status"] not in (None, 200)]
    add("No crash or HTTP error", not crashed, f"{len(crashed)} cases: {crashed}" if crashed else f"all {len(rows)} cases returned 200")

    not_refund = [x["case_id"] for x in rows if x["attempts"] == 0]
    add(
        "Every selected case reached the refund step",
        not not_refund,
        f"{len(refund_rows)} of {len(rows)}" + (f"; no refund call: {not_refund}" if not_refund else ""),
    )
    add(
        "Mock refund count == refund cases",
        res["mock_refunds_delta"] == len(refund_rows),
        f"mock refunds {res['mock_refunds_delta']}, refund cases {len(refund_rows)}",
    )
    multi_key = [x["case_id"] for x in rows if len(x["keys"]) > 1]
    dup_keys = [k for k, c in Counter(all_keys).items() if c > 1]
    add(
        "One idempotency key per case, none shared",
        not multi_key and not dup_keys and all(x["keys"] == [f"{x['case_id']}-refund"] for x in refund_rows),
        f"{len(set(all_keys))} distinct keys for {len(refund_rows)} cases; cases with >1 key: {multi_key}; shared keys: {dup_keys}",
    )
    multi_rid = [x["case_id"] for x in rows if len(x["refund_ids"]) > 1]
    dup_rid = [k for k, c in Counter(all_refund_ids).items() if c > 1]
    add(
        "One refund id per case, none shared",
        not multi_rid and not dup_rid and len(set(all_refund_ids)) == len(refund_rows),
        f"{len(set(all_refund_ids))} distinct refund ids; cases with >1: {multi_rid}; shared: {dup_rid}",
    )
    bad_retry = [
        x["case_id"]
        for x in injected
        if not (x["attempts"] == 2 and x["attempt_outcomes"][0].startswith("error 504") and x["attempt_outcomes"][1] == "ok" and len(x["keys"]) == 1)
    ]
    add(
        "Timed-out cases retried with the SAME key",
        injected and not bad_retry,
        f"{len(injected) - len(bad_retry)} of {len(injected)} injected cases: attempt 1 got 504, attempt 2 replayed the first refund with the same key"
        + (f"; not as expected: {bad_retry}" if bad_retry else ""),
    )
    unexpected_retry = [x["case_id"] for x in rows if not x["timeout_injected"] and x["attempts"] > 1]
    add("No retry where no timeout was injected", not unexpected_retry, f"{unexpected_retry}" if unexpected_retry else "none")

    seen_status = sorted({s for x in injected for s in x["status_during_failure"]})
    pend_ok = all(x["status_during_failure"] and set(x["status_during_failure"]) == {"refund_pending"} for x in injected)
    add("Status during the failure is refund_pending", pend_ok and injected, f"statuses seen mid-failure: {seen_status}")

    wording_bad = []
    pend_note_missing = []
    for x in injected:
        texts = x["notifications"] + x["trace_titles"]
        wording_bad += has_fail_word(texts)
        if not any("pending" in t.lower() for t in x["notifications_during_failure"]):
            pend_note_missing.append(x["case_id"])
    from app.features.d2_resolution import messages as M

    consts = [M.REFUND_PENDING_TITLE, M.REFUND_PENDING_BODY, M.REFUND_PENDING_WHEN]
    wording_bad += has_fail_word(consts)
    add(
        "Customer wording says pending, never failed",
        not wording_bad and not pend_note_missing,
        ("customer got 'Refund pending' during every failure; no 'fail' in notifications, trace lines or the pending texts"
         if not wording_bad and not pend_note_missing
         else f"'fail' found: {wording_bad}; no pending notification: {pend_note_missing}"),
    )

    stuck = [x["case_id"] for x in refund_rows if x["final_status"] != "approved"]
    add("No case left stuck", not stuck, f"stuck: {stuck}" if stuck else f"all {len(refund_rows)} refund cases ended approved")
    add("Timeout flag never leaked to the next case", not res["leaks"], f"left armed after: {res['leaks']}" if res["leaks"] else "flag cleared every time")
    return checks


# ---- part B ------------------------------------------------------------------------------------


def run_exhausted(h: H.Harness, p: Probe, ec: dict, mock_first: bool) -> dict:
    """Payments fail on every attempt. The case must park; retry-refund must land exactly one refund.

    mock_first=False: every attempt fails in the client, nothing reaches the mock (no refund made).
    mock_first=True: attempt 1 reaches the mock with the one-shot timeout armed (refund recorded,
    response lost); every later attempt fails in the client.
    """
    cid = ec["case_id"]
    key = f"{cid}-refund"
    p.current = cid
    before = h.mock_state()["refunds"]
    if mock_first:
        p.arm_mock_timeout(True)
        p.outage = lambda k, n: k == key and n >= 2
    else:
        p.outage = lambda k, n: k == key
    try:
        r = h.run_case(ec, approve_gated=True)
    finally:
        p.outage = None
    parked = h.store.get(cid)
    parked_status = parked.status.value if parked else None
    refunds_parked = h.mock_state()["refunds"] - before
    attempts_parked = p.for_case(cid)
    sleeps = p.for_case(cid, "sleeps")
    notes_parked = notifications(cid)

    rr = h.client.post(f"/returns/{cid}/retry-refund")
    after_retry = rr.json() if rr.status_code == 200 else {}
    refunds_after = h.mock_state()["refunds"] - before
    rr2 = h.client.post(f"/returns/{cid}/retry-refund")  # a second retry must be refused, not paid again
    refunds_after2 = h.mock_state()["refunds"] - before
    attempts_all = p.for_case(cid)
    notes_all = notifications(cid)
    p.current = None
    return {
        "case_id": cid,
        "variant": "mock_timeout_then_client_outage" if mock_first else "client_outage_every_attempt",
        "amount_inr": ec["context"]["amount_inr"],
        "start_http_status": r.get("http_status"),
        "error": r.get("error"),
        "parked_status": parked_status,
        "attempts_while_parked": len(attempts_parked),
        "attempt_outcomes_while_parked": [a.get("outcome") for a in attempts_parked],
        "backoff_waits_s": [s["seconds"] for s in sleeps],
        "status_during_failure": sorted({s["status_during_failure"] for s in sleeps}),
        "mock_refunds_while_parked": refunds_parked,
        "notifications_while_parked": notes_parked,
        "trace_titles": [t["title"] for t in r.get("trace", [])] + [t["detail"] for t in r.get("trace", [])],
        "retry_http_status": rr.status_code,
        "status_after_retry": after_retry.get("status"),
        "mock_refunds_after_retry": refunds_after,
        "second_retry_http_status": rr2.status_code,
        "second_retry_error": (rr2.json().get("detail") or {}).get("error") if rr2.status_code != 200 else None,
        "mock_refunds_after_second_retry": refunds_after2,
        "keys_used": sorted({a["key"] for a in attempts_all}),
        "notifications_all": notes_all,
        "confirmed_notification_after_retry": any("confirmed" in t.lower() for t in notes_all),
    }


def check_exhausted(x: dict, max_attempts: int) -> list[dict]:
    v = x["variant"]
    expect_parked_refunds = 1 if v == "mock_timeout_then_client_outage" else 0
    checks = []

    def add(name, ok, detail):
        checks.append({"check": f"[{v}] {name}", "pass": bool(ok), "detail": detail})

    add("No crash while retries run out", x["start_http_status"] == 200 and not x["error"], f"HTTP {x['start_http_status']} {x['error'] or ''}".strip())
    add(
        "All attempts used, then parked in refund_pending",
        x["parked_status"] == "refund_pending" and x["attempts_while_parked"] == max_attempts,
        f"status {x['parked_status']}, {x['attempts_while_parked']} attempts (expected {max_attempts}), waits {x['backoff_waits_s']} s",
    )
    add(
        "Refunds at the mock while parked" + (" = 0 (no refund made)" if expect_parked_refunds == 0 else " = 1 (lost response)"),
        x["mock_refunds_while_parked"] == expect_parked_refunds,
        f"{x['mock_refunds_while_parked']}",
    )
    bad = has_fail_word(x["notifications_while_parked"] + x["trace_titles"])
    add(
        "Customer told pending, never failed",
        x["status_during_failure"] == ["refund_pending"] and any("pending" in t.lower() for t in x["notifications_while_parked"]) and not bad,
        f"status mid-failure {x['status_during_failure']}; notifications {x['notifications_while_parked']}" + (f"; 'fail' in {bad}" if bad else ""),
    )
    add(
        "retry-refund lands exactly one refund",
        x["retry_http_status"] == 200 and x["status_after_retry"] == "approved" and x["mock_refunds_after_retry"] == 1,
        f"HTTP {x['retry_http_status']}, status {x['status_after_retry']}, mock refunds for this case {x['mock_refunds_after_retry']}",
    )
    add(
        "Second retry-refund refused, still one refund",
        x["second_retry_http_status"] == 409 and x["mock_refunds_after_second_retry"] == 1,
        f"HTTP {x['second_retry_http_status']} {x['second_retry_error']}, mock refunds {x['mock_refunds_after_second_retry']}",
    )
    add("Same idempotency key throughout", x["keys_used"] == [f"{x['case_id']}-refund"], f"{x['keys_used']}")
    return checks


# ---- report ------------------------------------------------------------------------------------


def write_report(out_dir: Path, summary: dict) -> str:
    A = summary["main"]
    rows = A["rows"]
    n, every = summary["n"], summary["every"]
    injected = [x for x in rows if x["timeout_injected"]]
    hist = Counter(x["attempts"] for x in rows)
    gated = [x for x in rows if x["expected_route"] == "supervisor_approval"]
    checks = summary["checks"]
    ok = all(c["pass"] for c in checks)
    L = [
        "# Payment-failure drill",
        "",
        f"Overall: **{'PASS' if ok else 'FAIL'}** ({sum(c['pass'] for c in checks)} of {len(checks)} checks pass).",
        "",
        "Run: `python -m eval.failure_drill`. In-process stack: FastAPI routes, the LangGraph case graph, the mock APIs over HTTP. "
        "No LangSmith tracing.",
        "",
        "## What was injected",
        "",
        f"- {n} eligible refund cases from the labelled set: {n - len(gated)} auto-refund, {len(gated)} above ₹5,000 "
        "(approved by EVAL-SUPERVISOR).",
        f"- Before every {every}th case, the mock's one-shot payments timeout was armed ({len(injected)} cases, "
        f"{sum(1 for x in injected if x['expected_route'] == 'supervisor_approval')} of them above the limit, so the timeout hit the approve call).",
        "- The mock records that refund, then answers 504. The app never sees the refund id. It must retry.",
        f"- Retries-exhausted case: the payments partner fails on every attempt ({summary['max_attempts']} attempts, "
        f"waits {', '.join(str(s) for s in summary['backoff'])} s). This is injected in the payments client as a connect timeout, "
        "because the mock flag cannot fail more than once: it records the refund before the 504 and replays it on the next call "
        "with the same key. A second variant arms the mock first and then fails the later attempts in the client.",
        "- Retry waits are recorded, not slept. The real backoff schedule is kept.",
        "",
        "## What was checked",
        "",
        "- Exactly one refund at the mock per case. No idempotency key or refund id is shared.",
        "- Timed-out cases retried with the same idempotency key, and got the first refund back.",
        "- While the payment was failing, the case status was `refund_pending` and the customer was told \"Refund pending\". "
        "The word \"fail\" never appears in customer notifications, trace lines or the pending texts.",
        "- No case left stuck. The timeout flag never leaked into the next case.",
        "- Retries exhausted: the case parks in `refund_pending` with no refund made. `POST /returns/{id}/retry-refund` "
        "then lands exactly one refund. A second retry is refused (409).",
        "",
        "## Results",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
    ]
    for c in checks:
        L.append(f"| {c['check']} | {'PASS' if c['pass'] else '**FAIL**'} | {str(c['detail']).replace('|', '/')} |")
    L += [
        "",
        "### Attempts per case",
        "",
        "| Attempts | Cases |",
        "|---|---|",
    ]
    for k in sorted(hist):
        L.append(f"| {k} | {hist[k]} |")
    L += [
        "",
        f"Mock refunds made in the main drill: {A['mock_refunds_delta']} for {sum(1 for x in rows if x['attempts'])} refund cases.",
        "",
        "### Timed-out cases",
        "",
        "| # | Case | Amount ₹ | Route | Attempts | Status during failure | Final status | Key |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for x in injected:
        L.append(
            f"| {x['pos']} | {x['case_id']} | {x['amount_inr']:,} | {x['route']} | {x['attempts']} | "
            f"{', '.join(x['status_during_failure']) or '-'} | {x['final_status']} | {', '.join(x['keys'])} |"
        )
    L += ["", "### Retries exhausted", ""]
    for x in summary["exhausted"]:
        L += [
            f"**{x['variant']}** ({x['case_id']}, ₹{x['amount_inr']:,})",
            "",
            f"- Attempts while failing: {x['attempts_while_parked']} ({', '.join(x['attempt_outcomes_while_parked'])}).",
            f"- Parked status: `{x['parked_status']}`. Mock refunds while parked: {x['mock_refunds_while_parked']}.",
            f"- Customer notifications while parked: {'; '.join(x['notifications_while_parked']) or 'none'}.",
            f"- `POST /returns/{x['case_id']}/retry-refund`: HTTP {x['retry_http_status']}, status `{x['status_after_retry']}`, "
            f"mock refunds for this case {x['mock_refunds_after_retry']}.",
            f"- Second retry: HTTP {x['second_retry_http_status']} ({x['second_retry_error']}). Mock refunds still {x['mock_refunds_after_second_retry']}.",
            "",
        ]
    obs = summary["observations"]
    if obs:
        L += ["## Observations (not part of PASS/FAIL)", ""] + [f"- {o}" for o in obs] + [""]
    L += [
        "## Live demo",
        "",
        "In the browser, the \"Payment API → Time out on next refund\" toggle calls `POST /demo/inject-payment-timeout` "
        "(app/features/c4_demo/router.py). That arms the same one-shot mock flag this drill uses "
        "(`POST /mock/control/payments-timeout`). The toggle is wired in web/console/console.js. "
        "The next refund gets a 504. D2 waits about 2 s and retries with the same idempotency key, and the mock "
        "returns the first refund. So the request comes back `approved`, about 2 s slower. The customer gets two "
        "notifications (\"Refund pending\", then \"Refund of ₹… confirmed\"), and the trace shows attempt 1 "
        "(no response) and attempt 2 with the same key. The mock shows one refund.",
        "",
        "The toggle cannot leave a case parked in `refund_pending`: the flag is one-shot and the retry replays the "
        "recorded refund. Do not plan to demo `retry-refund` with it. `POST /demo/reset` disarms the flag.",
        "",
    ]
    text = "\n".join(L)
    (out_dir / "report.md").write_text(text, encoding="utf-8")
    return text


# ---- main --------------------------------------------------------------------------------------


def run_drill(n: int = 100, every: int = 10, out_dir: Path = OUT, quiet: bool = False) -> dict:
    from app.features.o2_observability.tracing import tracing_enabled
    from app.shared.notify import clear_memory_notifications

    if tracing_enabled():
        raise SystemExit("LangSmith tracing is on in this environment. The drill must not send runs; unset LANGSMITH_* first.")

    cases = select_cases(n, every)
    spares = spare_auto_cases({c["case_id"] for c in cases}, 2)
    clear_memory_notifications()
    with contextlib.redirect_stderr(io.StringIO()), H.Harness() as h:
        if tracing_enabled():  # re-check after the app is imported
            raise SystemExit("LangSmith tracing switched on while building the app. Refusing to run the drill.")
        p = Probe(h)
        main_res = run_main_drill(h, p, cases, every)
        max_attempts = len(p.backoff) + 1
        exhausted = [run_exhausted(h, p, spares[0], mock_first=False), run_exhausted(h, p, spares[1], mock_first=True)]
        final_state = h.mock_state()

    checks = check_main(main_res)
    for x in exhausted:
        checks += check_exhausted(x, max_attempts)

    observations = []
    unconfirmed = [x["case_id"] for x in exhausted if not x["confirmed_notification_after_retry"]]
    if unconfirmed:
        observations.append(
                f"{', '.join(unconfirmed)}: after retry-refund the case is `approved`, but the customer got no "
                "\"Refund confirmed\" notification. The last message they have is \"Refund pending\". Cause: "
                "`CaseRunner.retry_money` starts a fresh `release_money` call, which only sends the confirmation when "
                "it saw a timeout itself (`pending_announced`). Repro: park a refund (all attempts time out), clear the "
                "outage, `POST /returns/{id}/retry-refund`, then read the customer's notifications. App code not changed."
            )

    summary = {
        "n": n,
        "every": every,
        "backoff": list(p.backoff),
        "max_attempts": max_attempts,
        "attempts_histogram": dict(sorted(Counter(x["attempts"] for x in main_res["rows"]).items())),
        "mock_final_state": final_state,
        "checks": checks,
        "pass": all(c["pass"] for c in checks),
        "observations": observations,
        "main": main_res,
        "exhausted": exhausted,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(summary, indent=2, default=str, ensure_ascii=False) + "\n", encoding="utf-8")
    text = write_report(out_dir, summary)
    if not quiet:
        print(text)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--n", type=int, default=100, help="refund cases in the main drill")
    ap.add_argument("--every", type=int, default=10, help="arm the mock timeout before every Nth case")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    return 0 if run_drill(args.n, args.every, args.out)["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
