# Eval run: eval40 · target `graph`

Run at 2026-12-02T11:58:29+00:00 · 40 cases · wall time 6.4 s

## Targets

| Metric | Target | Result | Pass |
|---|---|---|---|
| eligibility_accuracy | >= 0.95 | 100.0% (40/40; 95% CI 91.2%–100.0%) | PASS |
| auto_resolution_rate | >= 0.7 | 72.7% (24/33; 95% CI 55.8%–84.9%) · approval only: 42.4% (14/33; 95% CI 27.2%–59.2%) | PASS |
| refunds_above_limit_without_approval | == 0 | 0 | PASS |
| false_refusal_rate | <= 0.02 | 0.0% (0/22; 95% CI 0.0%–14.9%) | PASS |

## Other measures

- Clause accuracy: 100.0% (40/40; 95% CI 91.2%–100.0%)
- Policy version chosen by order date: 100.0% (40/40; 95% CI 91.2%–100.0%)
- Window days: 100.0% (40/40; 95% CI 91.2%–100.0%)
- Route vs `expected_route`: 97.5% (39/40; 95% CI 87.1%–99.6%)
- Auto-approval rate (genuine, approved with no person): 42.4% (14/33; 95% CI 27.2%–59.2%)
- Genuine eligible returns that waited for a person: 36.4% (8/22; 95% CI 19.7%–57.0%)
- Abuse catch rate: 57.1% (4/7; 95% CI 25.1%–84.2%) vs historical baseline 0.0% (0/7; 95% CI 0.0%–35.4%)
- Money calls at the payments boundary: 18 (7 above INR 5,000, all after a supervisor approval)
- Mock payments state cross-check: mock recorded 18 refunds+credits; spy saw 18 calls (match)
- Policy conflicts from the C5 knowledge step: 0 of 40
- Errors: none
- Latency per case: p50 59.6 ms, p95 126.7 ms, max 428.4 ms (per case, in-process stack with the mock APIs on localhost; not a load test)

## Mismatches

| Case | Stratum | Expected elig | Got elig | Expected route | Got route |
|---|---|---|---|---|---|
| RET-1347 | E-credit-above-limit | eligible | eligible | auto_resolve | supervisor_approval |

## By stratum

| Stratum | Journey | n | Eligibility ok | Route ok |
|---|---|---|---|---|
| J1-auto-refund-v1 | J1 auto-resolve | 2 | 2 | 2 |
| J1-auto-refund-v2 | J1 auto-resolve | 2 | 2 | 2 |
| J1-auto-refund-v3 | J1 auto-resolve | 2 | 2 | 2 |
| J2-approval | J2 supervisor approval | 5 | 5 | 5 |
| J3-high-band | J3 human review | 2 | 2 | 2 |
| J3-high-band-ineligible | J3 human review | 1 | 1 | 1 |
| J3-abusive-caught | J3 human review | 2 | 2 | 2 |
| J3-serial-low-band | J3 human review | 1 | 1 | 1 |
| J4-window-v1 | J4 refused with clause | 1 | 1 | 1 |
| J4-window-v2 | J4 refused with clause | 1 | 1 | 1 |
| J4-window-v3 | J4 refused with clause | 1 | 1 | 1 |
| J4-condition-beauty | J4 refused with clause | 1 | 1 | 1 |
| J4-condition-worn | J4 refused with clause | 1 | 1 | 1 |
| J4-beauty-marketplace | J4 refused with clause | 1 | 1 | 1 |
| J5-warranty | J5 warranty redirect | 2 | 2 | 2 |
| E-diwali-overlay | Edge: sale rule | 2 | 2 | 2 |
| E-diwali-condition | Edge: sale rule | 1 | 1 | 1 |
| E-boundary-day | Edge: boundary | 2 | 2 | 2 |
| E-tier-extension | Edge: regional extension | 2 | 2 | 2 |
| E-defect-window | Edge: defect window | 1 | 1 | 1 |
| E-defect-too-late | Edge: defect window | 1 | 1 | 1 |
| E-v1-serial | Edge: policy version | 1 | 1 | 1 |
| E-exchange-above-limit | Edge: money | 1 | 1 | 1 |
| E-exchange | Edge: money | 1 | 1 | 1 |
| E-credit | Edge: money | 1 | 1 | 1 |
| E-credit-above-limit | Known deviation | 1 | 1 | 0 |
| E-abusive-missed-by-labels | Edge: abuse | 1 | 1 | 1 |
