# Load test at 5x (O3-03)

Run on 2 Dec 2026 on an Apple M4 Pro laptop. The setup was one uvicorn worker, the mock enterprise APIs in-process on localhost, and the in-memory case store. LangSmith tracing was off.

**Target (plan §1):** p95 response under 4 s at 5x normal load. **Result: PASS.** p95 per conversation is 29 ms at 5x.

## Load

- 1x is about 860 conversations an hour, from the problem-framing deck (slide 17: 5x ≈ 4,300 an hour).
- One conversation is GET eligibility, then POST resolution. If the case needs approval, a supervisor POST approve follows. Each conversation uses a fresh case from `returns.csv`.

| Run | Duration | Conversations | Rate achieved | Failures |
|---|---|---|---|---|
| 5x | 5 min | 354 | 1.19 a second (≈ 4,270 an hour) | 0 |
| 1x | 2 min | 27 | 0.23 a second (≈ 820 an hour) | 0 |

## Response times (ms)

| Request | 5x p50 | 5x p95 | 5x p99 | 1x p95 |
|---|---:|---:|---:|---:|
| GET /returns/{id}/eligibility | 7 | 10 | 13 | 11 |
| POST /returns/{id}/resolution | 14 | 19 | 23 | 19 |
| POST /returns/{id}/approve | 7 | 10 | 10 | 8 |
| **Whole conversation** | **22** | **29** | **34** | **31** |

The slowest single conversation at 5x took 140 ms. Raw numbers are in `x5_stats.csv` and `x1_stats.csv`, with `*_stats_history.csv` over time. A second, identical load run was going on the same machine during these runs, so the real numbers are a little better than shown.

## Cost per conversation (compute only)

- Assumption: one small cloud VM (Azure B2s, about US$0.042 an hour, about ₹3.6 an hour at ₹86/$) serves the 5x rate.
- Cost per conversation: ₹3.6 / 4,300 ≈ **₹0.0008** per conversation.
- The model cost is ₹0 today, because no LLM step is in the case path. Once intake (C2) lands, add the intake's tokens × the model price.

## What this test does not cover

- No real network: the mocks run on the same machine.
- No LLM latency, because intake is not built. That will dominate once it is.
- No database: the case store is in memory.
- One worker only.
- The mock's latencies are synthetic.

## Reproduce

See the top of `eval/locustfile.py`. Run each test in the foreground, in a single shell with the load server.
