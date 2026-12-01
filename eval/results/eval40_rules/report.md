# Eval run: eval40 · target `rules`

Run at 2026-12-01T07:29:15+00:00 · 40 cases · wall time 0.2 s

## Targets

| Metric | Target | Result | Pass |
|---|---|---|---|
| eligibility_accuracy | >= 0.95 | 100.0% (40/40; 95% CI 91.2%–100.0%) | PASS |
| auto_resolution_rate | >= 0.7 | not measured (not measured by this target) | — |
| refunds_above_limit_without_approval | == 0 | not measured (not measured by this target) | — |
| false_refusal_rate | <= 0.02 | not measured (not measured by this target) | — |

## Other measures

- Clause accuracy: 100.0% (40/40; 95% CI 91.2%–100.0%)
- Policy version chosen by order date: 100.0% (40/40; 95% CI 91.2%–100.0%)
- Window days: 100.0% (40/40; 95% CI 91.2%–100.0%)
- Latency per case: p50 0.003 ms, p95 0.006 ms, max 0.019 ms (per case, in-process stack with the mock APIs on localhost; not a load test)

## Mismatches

None.

## By stratum

| Stratum | Journey | n | Eligibility ok | Route ok |
|---|---|---|---|---|
| J1-auto-refund-v1 | J1 auto-resolve | 2 | 2 | — |
| J1-auto-refund-v2 | J1 auto-resolve | 2 | 2 | — |
| J1-auto-refund-v3 | J1 auto-resolve | 2 | 2 | — |
| J2-approval | J2 supervisor approval | 5 | 5 | — |
| J3-high-band | J3 human review | 2 | 2 | — |
| J3-high-band-ineligible | J3 human review | 1 | 1 | — |
| J3-abusive-caught | J3 human review | 2 | 2 | — |
| J3-serial-low-band | J3 human review | 1 | 1 | — |
| J4-window-v1 | J4 refused with clause | 1 | 1 | — |
| J4-window-v2 | J4 refused with clause | 1 | 1 | — |
| J4-window-v3 | J4 refused with clause | 1 | 1 | — |
| J4-condition-beauty | J4 refused with clause | 1 | 1 | — |
| J4-condition-worn | J4 refused with clause | 1 | 1 | — |
| J4-beauty-marketplace | J4 refused with clause | 1 | 1 | — |
| J5-warranty | J5 warranty redirect | 2 | 2 | — |
| E-diwali-overlay | Edge: sale rule | 2 | 2 | — |
| E-diwali-condition | Edge: sale rule | 1 | 1 | — |
| E-boundary-day | Edge: boundary | 2 | 2 | — |
| E-tier-extension | Edge: regional extension | 2 | 2 | — |
| E-defect-window | Edge: defect window | 1 | 1 | — |
| E-defect-too-late | Edge: defect window | 1 | 1 | — |
| E-v1-serial | Edge: policy version | 1 | 1 | — |
| E-exchange-above-limit | Edge: money | 1 | 1 | — |
| E-exchange | Edge: money | 1 | 1 | — |
| E-credit | Edge: money | 1 | 1 | — |
| E-credit-above-limit | Known deviation | 1 | 1 | — |
| E-abusive-missed-by-labels | Edge: abuse | 1 | 1 | — |
