# CartNova mock enterprise APIs

Synthetic stand-ins for the six systems in the case study: Order Management, CRM customer history, fraud score, Payments/Refunds, Warehouse Management (restock grades), and reverse logistics (slots and pickups).

Standard library only (Python 3.10+). No pip install needed.

## Run

```bash
python3 mock_api/server.py --port 8080
# optional
MOCK_API_KEY=my-key python3 mock_api/server.py --port 8080
```

Every call except `/health` needs the header `X-API-Key: <key>`. The default key is `mock-local-key`. It is a local demo key, not a secret.

## Test

```bash
python3 -m unittest mock_api/test_mock_api.py -v
```

## Endpoints

| System | Method and path | Notes |
|---|---|---|
| Health | `GET /health` | No key needed |
| OMS | `GET /oms/customers/{id}/orders[?status=]` | Newest first |
| OMS | `GET /oms/orders/{id}` | Includes `payment_token`, as the OMS does |
| OMS | `POST /oms/exchanges` | Replacement order for an exchange. Body: `return_id`, `order_id`. One per return: a repeat returns the first (200); a different order for the same return returns 409. Added for D2 (not in the original six-system brief) |
| CRM | `GET /crm/customers/{id}` | Profile, 90-day and total return counts, return history |
| Fraud | `POST /fraud/score` | `{return_id}` returns the dataset score (`source: dataset`). For an unknown return, send `amount_inr` and features; the result is a heuristic stand-in (`source: heuristic`) |
| Payments | `POST /payments/refunds` | Requires `Idempotency-Key`. Body: `order_id`, `amount_inr`, `payment_token` |
| Payments | `GET /payments/refunds/{id}` | `processing` → `succeeded` after 2 s |
| Payments | `POST /payments/credits` | Store credit. Idempotent |
| WMS | `POST /wms/restock-grades` | `grade`: `resell`, `refurbish` or `liquidate` |
| Logistics | `GET /logistics/slots?order_id=&mode=pickup\|store` | Slots `PU-1`, `PU-2`, `ST-1` |
| Logistics | `POST /logistics/pickups` | 202, status `pending`. Store drops return `drop_code_issued` at once |
| Logistics | `GET /logistics/pickups/{id}` | `pending` → `booked` after 2 s |
| Control | `GET /mock/state` | Counts and the timeout flag |
| Control | `POST /mock/control/payments-timeout` | Body `{"armed": true}`. The next refund call times out (one-shot) |
| Control | `POST /mock/reset` | Clears transactions. Reference data stays |

## Behaviour the agent must handle

- **Refund timeout (504).** The refund is recorded, but the response is lost. A retry with the same `Idempotency-Key` returns the first refund (200) and does not create a second one. A different body with the same key returns 409.
- **Payments does not enforce the ₹5,000 limit.** It accepts any amount up to the order value. The limit must be enforced in agent code (feature D2). The test suite checks this on purpose.
- **Payment token must match the order.** A mismatched token returns 422.
- **Pickups are async.** Create returns 202, then poll.

## Data

- Reference data comes from `data_policies_synthetic/data/` (`customers.csv`, `orders.csv`, `returns.csv`).
- `demo_overlay.json` adds the prototype's demo customer `CUST-01284` (Riya Sharma) and five orders. These order IDs replace five CSV rows that belong to other customers. None of these IDs appears in `returns.csv`, and the tests check that. The eval is unaffected.
- `CUST-01284` therefore has eight orders: the five demo orders plus three CSV orders. `ORD-001148` has a past return in the CSV.
- Ground-truth columns (`*_gt`, `abuse_label`, `expected_route`) are never returned. The tests check this. This keeps the system under test from reading its own answers.

## Limits

- **In memory and single-process.** Transactions reset on restart or `/mock/reset`.
- **The fraud heuristic is a stand-in** for a return the dataset has not scored. T1 should not present it as a trained model.
- **Not built for 5x load.** `ThreadingHTTPServer` is fine for demos. For the 5x load test, run the load against the stack's own endpoints with the mock behind them, and report that the mock itself is a bottleneck if it is.
- **Errors are simple JSON**: `{"error": code, "message": text}`. The real systems will differ.
