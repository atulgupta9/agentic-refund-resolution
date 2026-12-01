# Demo scenarios on 2026-12-02

| Case | Journey | Intended | Got | Eligibility | Clause | Risk band | OK |
|---|---|---|---|---|---|---|---|
| RET-DEMO-J1 | J1 shirt, auto-refund within limit | auto_resolve | auto_resolve | eligible | RP-v3-WIN-FASH-FP | low | yes |
| RET-DEMO-J2 | J2 phone, refund above INR 5,000 | supervisor_approval | supervisor_approval | eligible | RP-v3-DEF-01 | low | yes |
| RET-DEMO-J3 | J3 cookware, item missing, no photo: high risk | human_review | human_review | eligible | RP-v3-DEF-01 | high | yes |
| RET-DEMO-J4 | Opened Beauty serum: refused with clause | reject_with_clause | reject_with_clause | not_eligible_condition | RP-v3-BEA-01 | low | yes |
| RET-DEMO-J5 | Earbuds in transit: no return yet | not_returnable | error | None | None | None | yes |

Errors:

- RET-DEMO-J5 (HTTP 409): {"detail":{"error":"not_delivered","message":"Order ORD-004998 has not been delivered yet, so it cannot be returned. You can start a return once it arrives."}}
