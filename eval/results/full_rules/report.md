# Eval run: full · target `rules`

Run at 2026-12-01T07:29:15+00:00 · 1800 cases · wall time 0.2 s

## Targets

| Metric | Target | Result | Pass |
|---|---|---|---|
| eligibility_accuracy | >= 0.95 | 100.0% (1800/1800; 95% CI 99.8%–100.0%) | PASS |
| auto_resolution_rate | >= 0.7 | not measured (not measured by this target) | — |
| refunds_above_limit_without_approval | == 0 | not measured (not measured by this target) | — |
| false_refusal_rate | <= 0.02 | not measured (not measured by this target) | — |

## Other measures

- Clause accuracy: 100.0% (1800/1800; 95% CI 99.8%–100.0%)
- Policy version chosen by order date: 100.0% (1800/1800; 95% CI 99.8%–100.0%)
- Window days: 100.0% (1800/1800; 95% CI 99.8%–100.0%)
- Latency per case: p50 0.002 ms, p95 0.003 ms, max 0.017 ms (per case, in-process stack with the mock APIs on localhost; not a load test)

## Mismatches

None.
