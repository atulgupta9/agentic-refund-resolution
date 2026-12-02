# G2 Retail Runbook: top 5 failures (O3-05)

Five failures we expect in the returns service, how to see them and how to recover. Each entry is
based on the code as of 2 Dec 2026. Where a behaviour was checked by running it, the entry says
"checked"; where it comes from reading the code only, it says "from the code".

Alert rule names refer to `infra/alerts/rules.yml`. Prometheus is not deployed yet, so run
`python -m eval.check_alerts` to evaluate the same thresholds by hand.

Owners: Aadil = C1 to C5, Akhil = D1 to D3, Atul = T1 to T3, Labeeb = O1 to O3.

## First check for any incident

1. `curl -s $API/health` should return `{"status":"ok"}`. It needs no key and checks
   nothing else, so 200 only means the process is up.
2. Every other route needs the `X-API-Key` header. A 401 with
   `{"error":"unauthorized","message":"A valid X-API-Key header is required"}` means the key is
   missing or wrong, or `APP_API_KEY` is empty on the server. With an empty key the service refuses
   every keyed route (fail closed, `app/main.py`). A 401 is not an outage. Fix the caller's key, or
   set `APP_API_KEY` and restart the API.
3. The mock enterprise APIs (OMS, CRM, fraud, payments, WMS, logistics) run as one process:
   `curl -s localhost:8080/health`. Start it with `python3 mock_api/server.py --port 8080`.

In the commands below, `$H` is `-H "X-API-Key: $APP_API_KEY"` and `$API` is the API's base URL
(for example `http://localhost:8000`).

---

## 1. Payment API timeout

**Owner:** Akhil (D2)

**Symptom.** A refund or store credit does not complete. The case status is `refund_pending`. The
customer sees the pending message, not a failure.

**How it works (from the code, `app/features/d2_resolution/money.py`).** The refund call is retried
up to 3 more times with backoff 2 s, 4 s, 8 s. Every attempt uses the same idempotency key,
`{case_id}-refund` (or `{case_id}-credit`), so the payments partner returns the first refund and
never makes a second one. If all attempts fail, the case stays `refund_pending` for a later retry.
The retries run inside the request, so that request takes at least 14 s.

**How to detect.**
- Case trace shows `Payments · refund attempt N` with "no response", then `Retries used up` if all
  attempts failed.
- Audit events `Payments refund attempt N timed out` (`GET $API/audit?case_id=...`; needs
  `DATABASE_URL`, otherwise 503).
- Alert `ReturnsApiLatencyP95High` if many requests sit in the backoff.

**Recovery.**
1. Check the payments mock is up: `curl -s localhost:8080/health`.
2. Retry the money step for the case. It reuses the same idempotency key, so it cannot pay twice:
   `curl -s -X POST $H $API/returns/RET-XXXX/retry-refund`
   A 409 `not_pending` means the case is not in `refund_pending` (already paid, or never started).
3. Confirm one refund exists: `curl -s -H "X-API-Key: $MOCK_API_KEY" localhost:8080/mock/state`.

**Evidence.** `python -m eval.failure_drill` (report in `eval/results/failure_drill/report.md`) checks
this path: timed-out cases retry with the same key and get one refund; when every attempt fails
the case parks in `refund_pending` with no refund, `retry-refund` lands exactly one, and a second
`retry-refund` gets 409 `not_pending`.

**Demo control.** Arm a one-shot 504 on the next refund call:
`curl -s -X POST $H -H 'Content-Type: application/json' -d '{"armed":true}' $API/demo/inject-payment-timeout`.
Disarm with `{"armed":false}`. `POST $API/demo/reset` disarms it, clears the mock's transactions and
restores the startup policy set. Use reset only in a demo.

---

## 2. Bad policy overlay rejected

**Owner:** Aadil (C5)

**Symptom.** An operator uploads a new sale overlay and it does not go live.

**How it works (checked, `app/features/c5_policy/`).**
- `POST /admin/policies/ingest` parses and validates the PDF. An invalid file gets 422
  `policy_rejected` with every reason. Nothing is staged and the live set does not change. Checked
  with `overlays/sale_overlay_BAD_example.pdf`: missing precedence, window of -30 days, end date
  before start date.
- `POST /admin/policies/activate` makes exactly the listed overlays live. 404
  `overlay_not_ingested` means an id was not ingested first. 422 `policy_rejected` means the reload
  failed and the previous set keeps serving in both C5 and D1.

**How to detect.**
- The 422 or 404 body from the call above.
- `curl -s $H $API/policies/active`: `snapshot_id` and `live_overlays` are unchanged, and
  `in_sync_with_d1` should be `true`.
- Alert `PolicyFeedStale` fires if `in_sync_with_d1` is false or the snapshot is older than 24 h.

**Recovery.**
1. Read every error in the 422 body. Fix the PDF at the source and put it under
   `data_policies_synthetic/policies/`.
2. Ingest again:
   `curl -s -X POST $H -H 'Content-Type: application/json' -d '{"file":"overlays/sale_overlay_NAME.pdf"}' $API/admin/policies/ingest`
3. Activate the full set you want live (the list replaces the current set):
   `curl -s -X POST $H -H 'Content-Type: application/json' -d '{"overlay_ids":["DIWALI-2026-FASHION","NEW-ID"]}' $API/admin/policies/activate`
4. To roll back to the startup set, activate `["DIWALI-2026-FASHION"]`. Note: `[]` removes every
   overlay, including Diwali, which past orders depend on.
5. Check `GET /policies/active` again: new `snapshot_id`, expected `live_overlays`,
   `in_sync_with_d1: true`.
6. `PolicyFeedStale` firing only on age: there is no scheduled refresh yet, and `loaded_at` moves
   only on API start or a successful activate (checked). Activating the current set again
   (step 3 with the same ids) reloads the index and clears the age half.

---

## 3. Fraud scorer or mock API down

**Owner:** Atul (T1). The case runner is shared with Akhil (D2).

**Symptom.** `POST /returns/{id}/resolution` returns HTTP 500.

**How it works.**
- If the whole mock API is down, the first OMS call (the delivery check in `runner.start`) fails
  before the graph starts. The request gets a 500 and nothing is saved, so it can be sent again once
  the mock is back (from the code).
- If only the fraud call fails, after the eligibility and policy steps ran (checked: fraud client
  pointed at a closed port): the `risk` node has no retry, the request gets a 500, the case stays
  `open`, and the graph checkpoint stops before `risk`. A second `POST /returns/{id}/resolution`
  then returns 409 `already_started`. No endpoint can continue that case.
- This is different from an unknown or missing fraud band. That case fails closed to a person
  (`route_for_risk`, `decide_route`). An outage does not: the case is NOT parked as `pending_risk`.

The code path that gives this behaviour:
- `app/features/t1_fraud/routing.py`, `fraud_risk_scorer` calls the fraud API with no try/except:
  `fs = fraud.score(case.id, amount_inr=..., ...)`. `FraudClient.score` calls `_request`, which
  raises `MockApiError` on a 4xx/5xx and lets `httpx` transport errors (connection refused, timeout)
  through (`app/clients/base.py`).
- `app/workflows/return_case.py`, the `risk` node calls it, also with no try/except:
  `case.risk = s.risk(case, order, state["returns_90d"])`. The node is added with no retry policy:
  `g.add_node("risk", risk)`, while `knowledge`, `logistics` and `restock` get
  `retry_policy=node_retry`.
- `app/workflows/runner.py`, `_run` catches only `GraphRecursionError` and `EligibilityInputError`,
  so the error reaches FastAPI as a 500. `start` refuses a second run with
  `if self._snapshot(case_id).values: raise RunnerError("already_started", ..., 409)`.

**How to detect.**
- Alert `ReturnsApiErrorRateHigh` (more than 2% of requests return 5xx).
- Server log shows a traceback with `httpx.ConnectError` (or a 5xx `MockApiError`) from the fraud
  call.
- The case is `open` and its trace ends at `Policy clause`, with no `Fraud score` step.

**Recovery.**
1. Bring the mock API back: `python3 mock_api/server.py --port 8080`, then check
   `curl -s localhost:8080/health`.
2. New requests work again at once.
3. Cases stuck by the failure (status `open`, 409 `already_started`): there is no API path to
   continue them. Without `DATABASE_URL`, the case store (`get_case_store`) and the graph
   checkpoints (`make_checkpointer`) are both in memory, so an API restart loses the case
   entirely; there is no intake endpoint (C2) to create it again, so it must be recreated by
   whatever seeded it. With `DATABASE_URL` both are in Postgres and the case stays stuck. In both
   cases a person resolves it by hand.
4. Fix to schedule (not done): give the `risk` node the same retry policy as `knowledge`, and catch
   a fraud outage in the runner so the case goes to a person instead of a 500.

---

## 4. LangSmith unreachable or no key

**Owner:** Labeeb (O2)

**Symptom.** No traces in LangSmith, or the trace link in the case view is empty. Cases still run.

**How it works (from the code, `app/features/o2_observability/tracing.py`).**
- Tracing is on only if `LANGSMITH_TRACING` is true and `LANGSMITH_API_KEY` is set. With no key,
  `build_app` sets `LANGSMITH_TRACING=false` at startup and every tracing helper does nothing. No
  data leaves the machine and requests are not affected.
- `run_url` swallows any LangSmith error and returns no link, so a LangSmith outage never breaks a
  case view.
- With a key set but LangSmith unreachable, uploads run in the LangSmith client's background
  thread. We have not tested this case.

**How to detect.**
- `curl -s $H $API/observability/cases/RET-XXXX/traces`: `tracing_enabled: false`, or runs with
  `traced: false`. With `?links=true`, `link: null` means no link was found.
- `python -m eval.check_langsmith` says whether the key works and which region accepts it (the
  project uses the APAC region). It never prints the key.
- No alert rule covers this. Traces are for debugging, not for serving customers.

**Recovery.**
1. Run `python -m eval.check_langsmith`. If the key is rejected, get a new key from LangSmith.
2. Set `LANGSMITH_API_KEY`, `LANGSMITH_TRACING=true` and, if needed, `LANGSMITH_ENDPOINT` for the
   region it reported. Restart the API: the on/off check runs once at startup.
3. Run one case and check that `/observability/cases/{id}/traces` shows `traced: true`.

---

## 5. Case stuck at the human gate or at the step limit

**Owner:** Akhil (D2) for the gate; Atul (T2-03) for the step limit.

**Symptom.** A case stays in `pending_risk` or `pending_approval` and the customer is waiting.

**How it works (from the code).**
- Normal gate: high risk, repeat returns or a refund above INR 5,000 pauses the graph at
  `human_gate` until a supervisor decides.
- Step limit: if the graph runs 25 steps (`RECURSION_LIMIT`), `_park_at_loop_limit` in
  `app/workflows/runner.py` sets `pending_risk`, adds the trace step `Step limit`, writes the audit
  event `Step limit reached`, and tells the customer the case is under review. The graph is NOT
  paused at `human_gate` in this case, so approve and reject return 409 `not_waiting` (checked:
  limit lowered to 3 as in `tests/features/test_t2_loop_limit.py`, then approve gave 409).

**How to detect.**
- Cases in `pending_risk` or `pending_approval` for longer than the review target.
- A trace step `Step limit` (case trace, or `GET $API/audit?case_id=RET-XXXX` with Postgres).
- No alert rule covers queue age yet.

**Recovery.**
1. Normal gate. A supervisor decides:
   `curl -s -X POST $H -H 'Content-Type: application/json' -d '{"by":"SUPERVISOR-ID","reason":"..."}' $API/returns/RET-XXXX/approve`
   or `.../reject` (reject needs a `reason`; it is shown to the customer). Approve releases the
   money above the limit.
2. Step limit. If approve returns 409 `not_waiting`, the graph cannot continue this case. A person
   resolves it outside the service and records the decision. Open the LangSmith trace
   (`/observability/cases/{id}/traces?links=true`) to find the step that looped, and raise it with
   the owner.
