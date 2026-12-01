# Demo scenarios on 2026-12-02

| Case | Journey | Intended | Got | Eligibility | Clause | Risk band | OK |
|---|---|---|---|---|---|---|---|
| RET-DEMO-J1 | J1 shirt, auto-refund within limit | auto_resolve | auto_resolve | eligible | RP-v3-WIN-FASH-FP | low | yes |
| RET-DEMO-J2 | J2 phone, refund above INR 5,000 | supervisor_approval | supervisor_approval | eligible | RP-v3-DEF-01 | low | yes |
| RET-DEMO-J3 | J3 cookware, item missing, no photo: high risk | human_review | supervisor_approval | eligible | RP-v3-DEF-01 | low | **NO** |
| RET-DEMO-J4 | Opened Beauty serum: refused with clause | reject_with_clause | reject_with_clause | not_eligible_condition | RP-v3-BEA-01 | low | yes |
| RET-DEMO-J5 | Earbuds in transit: no return yet | not_returnable | error | None | None | None | **NO** |

Errors:

- RET-DEMO-J5 (HTTP None): ValidationError: 1 validation error for OrderDates
delivered
  Input should be a valid date or datetime, input is too short [type=date_from_datetime_parsing, input_value='', input_type=str]
    For fu
