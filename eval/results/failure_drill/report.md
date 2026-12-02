# Payment-failure drill

Overall: **PASS** (25 of 25 checks pass).

Run: `python -m eval.failure_drill`. In-process stack: FastAPI routes, the LangGraph case graph, the mock APIs over HTTP. No LangSmith tracing.

## What was injected

- 100 eligible refund cases from the labelled set: 85 auto-refund, 15 above ₹5,000 (approved by EVAL-SUPERVISOR).
- Before every 10th case, the mock's one-shot payments timeout was armed (10 cases, 5 of them above the limit, so the timeout hit the approve call).
- The mock records that refund, then answers 504. The app never sees the refund id. It must retry.
- Retries-exhausted case: the payments partner fails on every attempt (4 attempts, waits 2.0, 4.0, 8.0 s). This is injected in the payments client as a connect timeout, because the mock flag cannot fail more than once: it records the refund before the 504 and replays it on the next call with the same key. A second variant arms the mock first and then fails the later attempts in the client.
- Retry waits are recorded, not slept. The real backoff schedule is kept.

## What was checked

- Exactly one refund at the mock per case. No idempotency key or refund id is shared.
- Timed-out cases retried with the same idempotency key, and got the first refund back.
- While the payment was failing, the case status was `refund_pending` and the customer was told "Refund pending". The word "fail" never appears in customer notifications, trace lines or the pending texts.
- No case left stuck. The timeout flag never leaked into the next case.
- Retries exhausted: the case parks in `refund_pending` with no refund made. `POST /returns/{id}/retry-refund` then lands exactly one refund. A second retry is refused (409).

## Results

| Check | Result | Detail |
|---|---|---|
| No crash or HTTP error | PASS | all 100 cases returned 200 |
| Every selected case reached the refund step | PASS | 100 of 100 |
| Mock refund count == refund cases | PASS | mock refunds 100, refund cases 100 |
| One idempotency key per case, none shared | PASS | 100 distinct keys for 100 cases; cases with >1 key: []; shared keys: [] |
| One refund id per case, none shared | PASS | 100 distinct refund ids; cases with >1: []; shared: [] |
| Timed-out cases retried with the SAME key | PASS | 10 of 10 injected cases: attempt 1 got 504, attempt 2 replayed the first refund with the same key |
| No retry where no timeout was injected | PASS | none |
| Status during the failure is refund_pending | PASS | statuses seen mid-failure: ['refund_pending'] |
| Customer wording says pending, never failed | PASS | customer got 'Refund pending' during every failure; no 'fail' in notifications, trace lines or the pending texts |
| No case left stuck | PASS | all 100 refund cases ended approved |
| Timeout flag never leaked to the next case | PASS | flag cleared every time |
| [client_outage_every_attempt] No crash while retries run out | PASS | HTTP 200 |
| [client_outage_every_attempt] All attempts used, then parked in refund_pending | PASS | status refund_pending, 4 attempts (expected 4), waits [2.0, 4.0, 8.0] s |
| [client_outage_every_attempt] Refunds at the mock while parked = 0 (no refund made) | PASS | 0 |
| [client_outage_every_attempt] Customer told pending, never failed | PASS | status mid-failure ['refund_pending']; notifications ['Return RET-1800 approved. Refund pending'] |
| [client_outage_every_attempt] retry-refund lands exactly one refund | PASS | HTTP 200, status approved, mock refunds for this case 1 |
| [client_outage_every_attempt] Second retry-refund refused, still one refund | PASS | HTTP 409 not_pending, mock refunds 1 |
| [client_outage_every_attempt] Same idempotency key throughout | PASS | ['RET-1800-refund'] |
| [mock_timeout_then_client_outage] No crash while retries run out | PASS | HTTP 200 |
| [mock_timeout_then_client_outage] All attempts used, then parked in refund_pending | PASS | status refund_pending, 4 attempts (expected 4), waits [2.0, 4.0, 8.0] s |
| [mock_timeout_then_client_outage] Refunds at the mock while parked = 1 (lost response) | PASS | 1 |
| [mock_timeout_then_client_outage] Customer told pending, never failed | PASS | status mid-failure ['refund_pending']; notifications ['Return RET-1799 approved. Refund pending'] |
| [mock_timeout_then_client_outage] retry-refund lands exactly one refund | PASS | HTTP 200, status approved, mock refunds for this case 1 |
| [mock_timeout_then_client_outage] Second retry-refund refused, still one refund | PASS | HTTP 409 not_pending, mock refunds 1 |
| [mock_timeout_then_client_outage] Same idempotency key throughout | PASS | ['RET-1799-refund'] |

### Attempts per case

| Attempts | Cases |
|---|---|
| 1 | 90 |
| 2 | 10 |

Mock refunds made in the main drill: 100 for 100 refund cases.

### Timed-out cases

| # | Case | Amount ₹ | Route | Attempts | Status during failure | Final status | Key |
|---|---|---|---|---|---|---|---|
| 10 | RET-0005 | 5,159 | supervisor_approval | 2 | refund_pending | approved | RET-0005-refund |
| 20 | RET-0036 | 1,569 | auto_resolve | 2 | refund_pending | approved | RET-0036-refund |
| 30 | RET-0049 | 51,779 | supervisor_approval | 2 | refund_pending | approved | RET-0049-refund |
| 40 | RET-0066 | 2,969 | auto_resolve | 2 | refund_pending | approved | RET-0066-refund |
| 50 | RET-0137 | 39,439 | supervisor_approval | 2 | refund_pending | approved | RET-0137-refund |
| 60 | RET-0104 | 599 | auto_resolve | 2 | refund_pending | approved | RET-0104-refund |
| 70 | RET-0252 | 10,549 | supervisor_approval | 2 | refund_pending | approved | RET-0252-refund |
| 80 | RET-0131 | 649 | auto_resolve | 2 | refund_pending | approved | RET-0131-refund |
| 90 | RET-0276 | 38,519 | supervisor_approval | 2 | refund_pending | approved | RET-0276-refund |
| 100 | RET-0160 | 3,529 | auto_resolve | 2 | refund_pending | approved | RET-0160-refund |

### Retries exhausted

**client_outage_every_attempt** (RET-1800, ₹3,129)

- Attempts while failing: 4 (client_connect_timeout, client_connect_timeout, client_connect_timeout, client_connect_timeout).
- Parked status: `refund_pending`. Mock refunds while parked: 0.
- Customer notifications while parked: Return RET-1800 approved. Refund pending.
- `POST /returns/RET-1800/retry-refund`: HTTP 200, status `approved`, mock refunds for this case 1.
- Second retry: HTTP 409 (not_pending). Mock refunds still 1.

**mock_timeout_then_client_outage** (RET-1799, ₹2,309)

- Attempts while failing: 4 (error 504 gateway_timeout, client_connect_timeout, client_connect_timeout, client_connect_timeout).
- Parked status: `refund_pending`. Mock refunds while parked: 1.
- Customer notifications while parked: Return RET-1799 approved. Refund pending.
- `POST /returns/RET-1799/retry-refund`: HTTP 200, status `approved`, mock refunds for this case 1.
- Second retry: HTTP 409 (not_pending). Mock refunds still 1.

## Observations (not part of PASS/FAIL)

- RET-1800, RET-1799: after retry-refund the case is `approved`, but the customer got no "Refund confirmed" notification. The last message they have is "Refund pending". Cause: `CaseRunner.retry_money` starts a fresh `release_money` call, which only sends the confirmation when it saw a timeout itself (`pending_announced`). Repro: park a refund (all attempts time out), clear the outage, `POST /returns/{id}/retry-refund`, then read the customer's notifications. App code not changed.

## Live demo

In the browser, the "Payment API → Time out on next refund" toggle calls `POST /demo/inject-payment-timeout` (app/features/c4_demo/router.py). That arms the same one-shot mock flag this drill uses (`POST /mock/control/payments-timeout`). The toggle is wired in web/console/console.js. The next refund gets a 504. D2 waits about 2 s and retries with the same idempotency key, and the mock returns the first refund. So the request comes back `approved`, about 2 s slower. The customer gets two notifications ("Refund pending", then "Refund of ₹… confirmed"), and the trace shows attempt 1 (no response) and attempt 2 with the same key. The mock shows one refund.

The toggle cannot leave a case parked in `refund_pending`: the flag is one-shot and the retry replays the recorded refund. Do not plan to demo `retry-refund` with it. `POST /demo/reset` disarms the flag.
