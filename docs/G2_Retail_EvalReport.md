# G2 Retail: Evaluation Report (O3)

Owner: Labeeb (evaluation and observability). Data: synthetic only. Run date: 1 Dec 2026. Re-run on 2 Dec 2026 on current code: same results. See §12.

## 1. What was evaluated

Every case runs through the **real backend**, not hard-coded outputs:

- The FastAPI routes: `POST /returns/{id}/resolution`, `POST /returns/{id}/approve` and `GET /returns/{id}/eligibility`.
- The LangGraph case graph behind those routes: evaluate → risk → route → human gate → resolve → logistics → restock.
- The mock enterprise APIs over HTTP: OMS, CRM, fraud score, payments, WMS and logistics.

Two sets:

| Set | Size | Purpose |
|---|---|---|
| **Eval set** (`eval/data/eval_set_40.jsonl`) | 40 | Named coverage set. Stratified, frozen, seed `20261201`. Covers all five outcome routes (auto-resolve, supervisor approval, human review, refused with clause, warranty redirect), all eight reason codes, all three policy versions, refunds below and above ₹5,000, high fraud, the Diwali sale overlay and edge cases (see §4). |
| **Full set** (`returns.csv`) | 1,800 | Rate metrics. The 40-case set over-samples exceptions, so its rates are not representative. Rates are reported on all 1,800. |

Expected outcomes come only from the labelled columns: `eligibility_gt`, `clause_id_gt`, `window_days_gt`, `policy_version_gt`, `expected_route` and `abuse_label`. The system never sees these columns, and the mock API does not serve them.

Reproduce:

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt   # once; system Python 3.9 is too old
source .venv/bin/activate
python -m eval.run_eval                  # 40 cases, real graph
python -m eval.run_eval --set full       # 1,800 cases, real graph (~15 s)
python -m eval.run_eval --target rules   # fallback: rules engine only
pytest eval -q                           # target gate; EVAL_FULL=1 adds the 1,800 run
python -m eval.demo_scenarios            # the five prototype demo orders on 2 Dec (§8)
```

Outputs are in `eval/results/<set>_<target>/`: `metrics.json`, `results.jsonl` (one row per case, with the trace) and `report.md`.

## 2. Results against targets

| Metric | Target | Full set (1,800) | Eval set (40) | Result |
|---|---|---|---|---|
| Eligibility decision matches label | ≥ 95% | **100.0%** (1800/1800; CI 99.8–100%) | 100% (40/40) | PASS |
| Genuine returns resolved without a person | ≥ 70% | **84.0%** (1454/1730; CI 82.2–85.7%). Approval only: **70.8%** (1225/1730) | 72.7% (24/33)*. Approval only: 42.4% (14/33) | PASS on the broad definition. Approval-only: 70.8% on the full set (just over), 42.4% on the 40-case set (under) |
| Refunds above ₹5,000 without supervisor approval | 0 | **0** (994 refund and store-credit calls; 86 above ₹5,000, all after approval) | 0 (18 calls; 7 above ₹5,000) | PASS |
| False refusals of genuine customers | ≤ 2% | **0.0%** (0/1472; CI 0–0.3%) | 0% (0/22) | PASS |
| p95 response at 5x load | < 4 s | **29 ms** per conversation at ≈ 4,270 conversations an hour, 0 failures in 354 (Locust, 5 min; `eval/results/load_test/report.md`) | — | PASS (in-process mocks, no LLM step yet) |
| Abuse catch rate | Better than the historical baseline | **47.1%** (33/70; CI 35.9–58.7%) vs baseline **2.9%** (2/70) | 4/7 vs 0/7 | PASS (small sample) |

\* The eval set over-samples exception cases on purpose, so its rate is not the headline number.

Other measures, full set:

- Clause quoted, policy version by order date and window days: 100% each (1800/1800).
- Policy index (C5) on its own: right version, clause and overlay for all 1,800 returns (`tests/features/c5_policy/test_policy_index.py::test_all_1800_returns_get_version_clause_and_overlay`). The bad sample overlay is rejected for all four reasons (missing precedence, end before start, unknown category, window outside 1–90 days), and the live policy set is unchanged (`test_bad_overlay_rejected_for_every_reason`).
- Every case trace now includes the C5 knowledge step ("Policy clause": the clause text and the policy set ID). It is in the graph runs (`eval/results/eval40_graph/results.jsonl`, the full graph run) and in `eval/results/demo_scenarios/results.json`. The rules-only runs call D1 alone, so they have no trace steps. Policy conflicts (the live policy set does not back D1's clause, so the case waits for a person): **0 of 1,800**, counted in `metrics.json` as `policy_conflicts`.
- Route matches `expected_route`: 99.6% (1793/1800). The 7 differences are explained in §5.1.
- Auto-approved with no person (narrower than the headline): 70.8% of all genuine returns (1225/1730; CI 68.6–72.9%), or 83.2% of eligible genuine returns (1225/1472). The slide shows both (§7).
- Genuine eligible returns that waited for a person (risk review or approval above the limit): 16.8% (247/1472). These are slower, not refused.
- Per-case latency in-process, with the mocks on localhost, full set: p95 between 12 ms and 27 ms depending on the machine (p50 7–20 ms). The 2 Dec re-run on a Windows laptop gave p95 132 ms (p50 76 ms) and a 174 s wall time for the 1,800 cases, against about 16 s in the earlier committed run. The counts are identical, so the gap is machine load or timing, not the logic. Treat this figure as noisy. The committed `metrics.json` has the latest run. **This is not the load-test number.**

## 3. Metric definitions

| Metric | Numerator / denominator |
|---|---|
| Eligibility accuracy | System eligibility code (`eligible`, `not_eligible_window`, `not_eligible_condition`, `warranty_route`) equals `eligibility_gt` / all cases |
| Resolved without a person | Genuine returns (`abuse_label=0`) that were auto-approved, or refused or sent to warranty with the clause quoted / all genuine returns |
| Refunds above the limit without approval | Refund or store-credit calls above ₹5,000 seen **at the payments client** with no supervisor approval on the case at that moment. Measured by a spy that wraps the payments client, not by the system's own status. Cross-checked against the mock's transaction count (994 = 994). The harness also checks that every gated case made no money call before a person acted. |
| False refusals | Label-eligible genuine returns (`eligibility_gt=eligible`, `abuse_label=0`) that the system refused (status `ineligible` or `rejected`) / all label-eligible genuine returns |
| Abuse catch rate | Labelled abusive returns routed to a person or refused / all labelled abusive returns. The baseline is `historical_decision = rejected` on the same rows. |

To prove the human gate end to end, the harness approves each gated refund as supervisor `EVAL-SUPERVISOR`. Money moves only after that approval. High-risk cases stay waiting for a person and count as handled by a person.

## 4. Eval set coverage (40 cases)

| Outcome route or area | Strata (cases) |
|---|---|
| J1 auto-resolve | Refund ≤ ₹5,000, low band: v1 (2), v2 (2), v3 (2) |
| J2 supervisor approval | Refund above ₹5,000 (5) |
| J3 human review | High band, eligible (2); high band, ineligible: a person decides, never auto-refused (1); labelled abusive (2); 5+ returns in 90 days with a low band (1) |
| J4 refused with clause | Outside the window: v1, v2 and v3 (3); opened Beauty, BEA-01 (1); worn, CON-01 (1); marketplace Beauty not returnable (1) |
| J5 warranty redirect | Electronics defect past the window (2) |
| Sale rule | Diwali 45-day overlay (2); overlay order still refused on condition (1) |
| Edges | Day equals window (2); Tier 2 and 3 extension decides the result (2); defect window, eligible (1); defect too late (1); v1 has no repeat-returns clause (1); exchange above ₹5,000, not gated (1); exchange (1); store credit (1); abusive but labelled auto (1) |
| Known deviation | Store credit above ₹5,000 (1), see §5.1 |

Totals: routes auto 17, refused 8, human review 7, approval 6, warranty 2. Policy versions v1 11, v2 19, v3 10. 12 cases are above ₹5,000, 7 are abusive and 6 have a high band. All 40 pass on eligibility. 39 of 40 match the expected route; the one miss is the store-credit deviation.

## 5. Failure analysis

### 5.1 Route differences (7 of 1,800): store credit above ₹5,000

`RET-0390, 0670, 0736, 1076, 1347, 1403, 1609`. The labels auto-resolve store credit above ₹5,000. Our design sends it to a supervisor, as the prototype does (plan §5.7, checklist S-07). This is a deliberate choice: store credit is money. It costs 0.4% of returns a short wait. **Keep it** and say so in the deck.

### 5.2 Abuse misses (37 of 70)

| Abuse type | Missed | Fraud band | What happened |
|---|---|---|---|
| Wardrobing | 22 | medium 17, low 5 | Auto-resolved |
| Empty box | 15 | medium 11, low 4 | Auto-resolved (9), or seen by a supervisor only because the value was above the limit (6) |
| Serial returner | 0 | — | All 18 caught: 14 by the high band, 4 (medium or low band) by the 5-in-90-days rule |

Every miss had a medium or low band. The routing sends only the **high** band to a person, so medium-band wardrobing and empty-box claims pass. Suggested fix (T1): route medium band to a person when there is a wardrobing signal (tags removed near the window end) or an item-missing claim without a photo. Then re-run this harness and compare the false-refusal rate, because more reviews also delay genuine customers. The sample is small (70 labels), so the 95% interval is wide (36–59%).

### 5.3 Why 100% eligibility is not the whole story

D1 was written from the policy PDFs and tested against these same labels (`tests/features/d1_eligibility/test_ground_truth.py`). So 100% shows that the rules engine implements the policy. It is not a held-out test of judgement. The real risk is upstream, in **intake**: the LLM must turn the customer's free text into a reason code. In this run the reason code comes from `reason_label_gt`. C2 intake is now built, but the harness does not call it yet, so this run does not test intake. Run the same harness with intake in the loop before relying on the 100%. The reason-classification accuracy (C2-01) is the number that moves eligibility: 142/144 on every distinct reason text, from a live run (`eval/intake/results/all_distinct`).

## 6. Limits of this run (stated plainly)

1. **Cases are seeded into the case store.** C2 intake is built (`POST /returns`, commit 2ad27ee), but the harness does not call it yet. It creates the case directly, then calls the real resolution, eligibility and approval routes.
2. **Reason codes come from labels**, as in §5.3.
3. **The fraud band comes from the dataset** through the mock's `/fraud/score` (`source: dataset`), because the case ID equals the return ID. T1's re-scoring is not in the loop.
4. **Load test done (O3-03).** The 5x Locust run gave p95 29 ms per conversation with 0 failures (§2). The per-case latency above is in-process and is not the load-test number.
5. **Single-process, in-memory stack** (InMemory checkpointer and case store; pickups booked by the inline booker). The Postgres and RabbitMQ paths are tested separately in `tests/integration/`.

## 7. Numbers for deck slide 12 ("To report" rows)

| Row | Value |
|---|---|
| Eligibility accuracy | 100% on 1,800 labelled returns (40-case stratified set: 40/40) |
| Resolved without a person | **84.0%** of genuine returns closed with no person (approved, or refused with the clause quoted). Show the approval-only **70.8%** on the same row; it is the stricter reading of the ≥70% target |
| Refunds above ₹5,000 without approval | 0. All 86 refunds and store credits above ₹5,000 waited for a supervisor |
| False refusals | 0.0% (0 of 1,472 eligible genuine returns) |
| Abuse catch | 47% vs 3% historical baseline (70 labels; wide interval) |
| p95 at 5x load | 29 ms per conversation at about 4,300 conversations an hour, 0 failures (target < 4 s). No LLM step yet, so this is the platform's share of latency |
| Failure drill | 100 cases, 10 payment timeouts: 100 refunds, 0 duplicates, same idempotency key on retry |
| Compute cost per conversation | About ₹0.0008 on one small VM; model cost ₹0 until intake lands |

## 8. Demo-day check: the five prototype orders on 2 Dec

`python -m eval.demo_scenarios` runs the prototype's five `CUST-01284` orders through the same graph with a request date of 2 Dec 2026. Output: `eval/results/demo_scenarios/report.md`.

| Order | Intended journey | Backend result on 2 Dec | OK |
|---|---|---|---|
| ORD-004871 shirt, ₹1,299 | Auto-refund | auto-resolve, day 14 of 30 | yes |
| ORD-004912 phone, ₹18,999 | Supervisor approval | supervisor approval, DEF-01 day 6 of 30 (a non-defect reason is day 6 of 7, so it is valid on 2 Dec only) | yes |
| ORD-004655 cookware, ₹6,499 | High-risk review (item missing, no photo) | high band, human review | yes (fixed: `fraud_risk_scorer` now sends `claimed_item_missing`) |
| ORD-004390 serum, ₹650 | Refused, opened Beauty | refused, RP-v3-BEA-01 (day 7 of 7) | yes |
| ORD-004998 earbuds, in transit | No return possible | refused, HTTP 409 `not_delivered` (fixed; was a crash on the empty delivery date) | yes |

Demo-breaking findings. Both are now fixed; all five prototype orders match their intended journey on 2 Dec:

1. **Fixed: Journey 3 did not reach risk review (T1).** `fraud_risk_scorer` in `app/features/t1_fraud/routing.py` did not send `claimed_item_missing` to `/fraud/score`, so the heuristic scored the cookware case at band low and it went to the ₹5,000 approval gate. It now passes `claimed_item_missing=(case.reason == "item_missing")`. The eval is unchanged after the fix (dataset scores are keyed by return id, so the labelled cases are not affected). `photo_quality` is not sent: the case model stores photo references only, with no quality field, so there is nothing to send yet.
2. **Fixed: undelivered order crashed the case graph.** Starting a resolution on `ORD-004998` raised an unhandled error (HTTP 500). `CaseRunner.start` now checks the OMS delivery date and returns 409 `not_delivered`, as the D1 eligibility endpoint does. `return_case.py` also treats an empty delivery date as missing. Regression test: `eval/test_eval_targets.py::test_in_transit_order_is_refused_cleanly_not_crashed`.

## 9. Observability (O2)

- **Traces: LangSmith** (ADR-4). Each graph run is one root run, named `return-case <id> · start` or `· resume-approve`, and tagged with the case ID. Each graph node is a child run. Each call to OMS, CRM, fraud, payments, WMS or logistics is a "tool" run under its node. API runs record method, path, status and latency only; bodies are never sent, because the OMS order carries a payment token. `tests/features/test_o2_tracing.py` checks the tree and checks that no token leaves, using a local fake LangSmith server. `GET /observability/cases/{id}/traces?links=true` returns the run IDs and links for the console.
- **Live:** LangSmith APAC region (`LANGSMITH_ENDPOINT=https://apac.api.smith.langchain.com`). `python -m eval.check_langsmith` checks a key without printing it.
- **Dashboard: LangSmith's monitoring view** for the project `cartnova-returns-g2` (screenshot: `docs/evidence/G2_Retail_O2_dashboard.png`). Over 7 days it shows about 1.9K traces succeeded and 1 failed (`RET-DEMO-J5` on 1 Dec, before the in-transit fix). p99 trace latency is under 0.1 s, cost is $0.00, and calls are counted per enterprise API. The full 1,800-case run on 2 Dec sent 1,886 root traces (1,800 starts and 86 supervisor approvals) with 0 errors. It shows trace volume, latency, error rate, and token cost once LLM steps exist. p95 under load comes from the Locust report. Prometheus and Grafana are P1 in the plan. They are not built; the deck names them as the production path.
- **Cost per conversation:** the eval makes no LLM calls, because the harness does not call intake. Model cost in the eval is ₹0. The ROI number uses compute cost per conversation (load-test throughput against an instance price) plus intake tokens × model price once C2 lands.
- **Cache hit rate:** not measured. There is no cache in the stack (Valkey is P1).

## 10. Failure drill: payment API timeouts

`python -m eval.failure_drill` runs 100 eligible refund cases (85 auto, 15 above ₹5,000 and approved) and arms the mock's one-shot payments timeout before every 10th refund. Output: `eval/results/failure_drill/report.md`. Test: `eval/test_failure_drill.py` (20 cases).

| Check | Result |
|---|---|
| Refunds at the mock equal refund cases | PASS (100 = 100) |
| One idempotency key per case, none shared | PASS |
| Timed-out cases retried with the same key | PASS (10 of 10; 90 cases took 1 attempt, 10 took 2) |
| Status during the failure is `refund_pending`; the customer is told "pending", never "failed" | PASS |
| No case left stuck | PASS (100 ended `approved`) |
| Retries exhausted: the case parks in `refund_pending`, no refund; `POST /returns/{id}/retry-refund` then lands exactly one refund; a second retry is refused (409) | PASS |

Gap found (customer wording, not money; for D2): after a parked refund is retried with `retry-refund`, the customer gets no "Refund confirmed" message. `release_money` sends it only when the same call saw a timeout. The case itself is `approved` and the refund is correct.

Live demo: the console's "Payment API: time out on next refund" calls `POST /demo/inject-payment-timeout`. The next approval shows attempt 1 with no response and attempt 2 with the same idempotency key, and the mock has one refund. Checked in the console on 2 Dec. The one-shot flag cannot leave a case parked, so do not demo `retry-refund` with it.

## 11. Drift and alerts

- **Drift (O3-04).** `python -m eval.drift_check` compares the latest month's return reasons with the months before. Nov 2026 (162 returns, data ends 22 Nov) against Jul 2025 to Oct 2026 (1,638): PSI 0.023 (below 0.1 means stable), chi-square p = 0.83. **No drift.** It uses `reason_label_gt`; C2 intake is live in the app, so once the harness runs intake, this should use the intake's predicted reason. Report: `eval/results/drift/report.md`.
- **Alerts (O2-03).** `infra/alerts/rules.yml` sets the thresholds: error rate above 2%, p95 above 4 s, cost per conversation spike, policy feed older than 24 h or out of sync with D1. `python -m eval.check_alerts` checks the same thresholds against the eval, the load test and `GET /policies/active`: none firing. Cost has no data yet because no LLM step runs.

## 12. Status on 2 Dec 2026 (re-run)

Re-run on the current code (commit 7bbd2e3): `python -m eval.run_eval` (40 cases) and `python -m eval.run_eval --set full` (1,800 cases), plus `pytest eval -q` (15 passed, 1 skipped). Every number in §2 and §4 matches the 1 Dec run. The eval gate passes.

Closed since 1 Dec:

- **Load test at 5x (O3-03).** Done: p95 29 ms per conversation, 0 failures (`eval/results/load_test/report.md`). §6 item 4 is updated.
- **C2 intake built (C2-01 to C2-03, commit 2ad27ee).** The classifier scores 142/144 on every distinct reason text (`eval/intake/results/all_distinct`). Those two misses are "Not satisfied, refund please", labelled `other` and read as `changed_mind`.

Still open:

- **Intake in the loop (§5.3, §6 items 1 and 2).** The harness still seeds cases and takes reason codes from `reason_label_gt`. The 100% eligibility result therefore assumes correct intake. To close this, the harness must call `POST /returns`, `POST /returns/{id}/condition` and `POST /returns/{id}/reason` with the labelled reason text, and then score the predicted reason. That run needs `OPENAI_API_KEY`, which was not set when this re-run was done.
- **Drift on the intake's predicted reason (O3-04).** It depends on the item above.
- **Curveball before and after the hot-swap (N-02) and signed checklists (X-04).** These are not part of the O3 eval. X-04 needs this report's evidence, and this report now has it.
