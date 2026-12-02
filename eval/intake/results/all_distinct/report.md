# C2-01 intake eval: all_distinct

Prompt `intake_reason v1.0.0`, model `gpt-5-mini`. Answer key: `reason_label_gt` in returns.csv (never given to the model).

**Accuracy: 142/144 (99%)**. No code (chips shown): 0. Latency p50 1.51 s, p95 3.55 s.

| Label | Correct |
|---|---|
| changed_mind | 12/12 |
| defective_damaged | 32/32 |
| item_missing | 8/8 |
| late_delivery | 24/24 |
| not_as_described | 15/15 |
| other | 10/12 |
| size_fit | 32/32 |
| wrong_item | 9/9 |

| Language | Correct |
|---|---|
| en | 124/126 |
| hi | 10/10 |
| hinglish | 8/8 |

## Misses

- `Not satisfied, refund please` (en): expected `other`, got `changed_mind`
- `not satisfied, refund please` (en): expected `other`, got `changed_mind`
