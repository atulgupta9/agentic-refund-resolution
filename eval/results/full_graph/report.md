# Eval run: full · target `graph`

Run at 2026-12-02T11:58:38+00:00 · 1800 cases · wall time 174.4 s

## Targets

| Metric | Target | Result | Pass |
|---|---|---|---|
| eligibility_accuracy | >= 0.95 | 100.0% (1800/1800; 95% CI 99.8%–100.0%) | PASS |
| auto_resolution_rate | >= 0.7 | 84.0% (1454/1730; 95% CI 82.2%–85.7%) · approval only: 70.8% (1225/1730; 95% CI 68.6%–72.9%) | PASS |
| refunds_above_limit_without_approval | == 0 | 0 | PASS |
| false_refusal_rate | <= 0.02 | 0.0% (0/1472; 95% CI 0.0%–0.3%) | PASS |

## Other measures

- Clause accuracy: 100.0% (1800/1800; 95% CI 99.8%–100.0%)
- Policy version chosen by order date: 100.0% (1800/1800; 95% CI 99.8%–100.0%)
- Window days: 100.0% (1800/1800; 95% CI 99.8%–100.0%)
- Route vs `expected_route`: 99.6% (1793/1800; 95% CI 99.2%–99.8%)
- Auto-approval rate (genuine, approved with no person): 70.8% (1225/1730; 95% CI 68.6%–72.9%)
- Genuine eligible returns that waited for a person: 16.8% (247/1472; 95% CI 15.0%–18.8%)
- Abuse catch rate: 47.1% (33/70; 95% CI 35.9%–58.7%) vs historical baseline 2.9% (2/70; 95% CI 0.8%–9.8%)
- Money calls at the payments boundary: 994 (86 above INR 5,000, all after a supervisor approval)
- Mock payments state cross-check: mock recorded 994 refunds+credits; spy saw 994 calls (match)
- Policy conflicts from the C5 knowledge step: 0 of 1800
- Errors: none
- Latency per case: p50 75.7 ms, p95 132.0 ms, max 268.8 ms (per case, in-process stack with the mock APIs on localhost; not a load test)

## Mismatches

| Case | Stratum | Expected elig | Got elig | Expected route | Got route |
|---|---|---|---|---|---|
| RET-0390 | full | eligible | eligible | auto_resolve | supervisor_approval |
| RET-0670 | full | eligible | eligible | auto_resolve | supervisor_approval |
| RET-0736 | full | eligible | eligible | auto_resolve | supervisor_approval |
| RET-1076 | full | eligible | eligible | auto_resolve | supervisor_approval |
| RET-1347 | full | eligible | eligible | auto_resolve | supervisor_approval |
| RET-1403 | full | eligible | eligible | auto_resolve | supervisor_approval |
| RET-1609 | full | eligible | eligible | auto_resolve | supervisor_approval |
