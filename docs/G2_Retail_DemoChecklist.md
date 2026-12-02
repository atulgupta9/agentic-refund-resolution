# G2 Retail: Demo Task Board

Anyone free can take a task, finish it, and mark it here. Claude can do this for you. Plan details are in [G2_Retail_ImplementationPlan.md](G2_Retail_ImplementationPlan.md). Feature IDs (C1–O3) refer to its §3.

---

## 1. How to work from this board

**To pick up work, tell Claude:**

> Read docs/G2_Retail_DemoChecklist.md. Take the first open task whose dependencies are all done. Claim it, do it, verify it against the acceptance criteria, and update its row.

Or name a task: "Take task D2-02."

**Rules for everyone, human or Claude:**

1. **Claim before you start.** Set Status to `claimed` and put your name or handle in Claimed by. One claimed task per person at a time.
2. **Check dependencies first.** Do not start a task whose dependencies are not `done`.
3. **Meet the acceptance criteria.** Run the test or check it names. Do not mark a task done on the basis of a belief that it works.
4. **Attach evidence.** Put the path to a test file, output, screenshot, or config line in Evidence. Each task names what counts.
5. **Mark `done` only when every criterion is met.** If one is not, leave the task `claimed` and say what is missing in Notes.
6. **Release a task you cannot finish.** Set Status back to `open`, clear Claimed by, and write why in Notes. Or set `blocked` and log it in §8.
7. **Stop and ask when a decision is needed.** The open decisions are in plan §11. Do not guess at a cloud, a policy value, or a limit.
8. **Keep edits to this file small.** Pull the latest version before editing. Change only your own rows and the Blockers log.

**Status values:** `open` · `claimed` · `done` · `blocked` · `cut`

---

## 2. Gates

| Gate | When | Pass when |
|---|---|---|
| G0 Setup | 30 Nov, morning | All tasks in Setup (S) are done. |
| G1 Walking skeleton | 30 Nov, evening | Tasks S-*, C1-01, D2-01 (stub), and the happy path with stub nodes are done. |
| G2 Integrated | 1 Dec, noon | All P0 build tasks are done, or cut with a reason. |
| G3 Code freeze | 1 Dec, end of day | All P0 tasks done or cut. Demo video (X-03) recorded on the frozen build. |
| G4 Demo | 2 Dec | Rehearsal (X-02) done. Backup video ready. |

---

## 3. Tasks

Columns: **ID** · **Task** · **Area** (plan feature) · **Depends on** · **Status** · **Claimed by** · **Acceptance** (what "done" means) · **Evidence** · **Notes**

Priority: tasks marked **P0** are needed for the demo. Others are P1 or documentation.

### 3.1 Setup (S), P0

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| S-01 | Create `app/` skeleton with FastAPI and a `/health` route | — | — | done | Atul (with Claude) | `uvicorn app.main:app` serves `/health` with 200 | `app/main.py`; `tests/test_health.py`; live: uvicorn returned `{"status":"ok"}` HTTP 200 | `/health` is open (no key), as the mock's is. T2 must keep that exception |
| S-02 | Create `infra/docker-compose.yml` with PostgreSQL (pgvector image) and RabbitMQ | — | — | done | Atul (with Claude) | `docker compose up -d` starts both; both health checks pass | `infra/docker-compose.yml`; `docker compose ps` shows both healthy; RabbitMQ ping ok; pgvector 0.8.7 loads in PostgreSQL 16 | Local dev credentials are in the compose file on purpose. Ports 5432, 5672, 15672 |
| S-03 | Create `.env.example` with `OPENAI_API_KEY`, `LANGSMITH_API_KEY`, `MOCK_API_KEY`, `MOCK_BASE_URL`, `DATABASE_URL`, `AUTH_LIMIT` | — | S-01 | done | Atul (with Claude) | Keys listed, no values; `.env` is in `.gitignore`; no secret in `git ls-files` | `.env.example`; `.gitignore` (`.env`, `.env.*`, `!.env.example`); `git ls-files` shows no `.env` | AUTH_LIMIT is fixed at 5000 in code and not read from the environment (see S-07) |
| S-04 | Split the prototype in `docs/CartNova Returns Assistant.html` into one file per feature under `web/` | C1–C4 | — | done | Atul (with Claude) | Prototype runs in a browser with the same screens; no presenter mode | `web/index.html` plus one folder per feature. Chromium run of the same journey on original and split: same screens, no presenter control. `docs/evidence/G2_Retail_S04_web_*.png`; `tests/web/browser_check.py` | Presenter mode removed (ADR-7), and its journey labels with it. Timeout toggle now always visible (C4). Plain scripts, no bundler |
| S-05 | Create the shared case model and trace event in `app/shared/` | — | S-01 | done | Atul (with Claude) | Unit test builds a case, serializes it, and round-trips it; trace event has `actor` in LLM, RULES, ML, API, CODE, HUMAN | `app/shared/case.py`; `app/shared/constants.py`; `tests/shared/test_case_model.py` (8 tests pass) | Trace `t` is a UTC datetime. `reason` is a plain string until the reason-code list is agreed |
| S-06 | Create HTTP clients in `app/clients/` for OMS, CRM, fraud, payments, WMS, logistics | — | S-01 | done | Atul (with Claude) | Each client call succeeds against `mock_api/` (run the mock on port 8080); `X-API-Key` sent | `app/clients/` (base plus six modules); `tests/clients/test_mock_clients.py` (16 pass, against an in-process mock). Live on :8080: OMS 8 orders, CRM, slots 3, fraud; no key gives 401. Mock suite: 22 pass | Refund client does not check the limit (D2 does). Every client call is covered by a test, but the live :8080 check covered OMS, CRM, slots and fraud only |
| S-07 | Confirm the shared contract (plan §5) and record any change in the Notes of this file | — | — | open | | Team has read §5; changes listed here | | Needs the team. Changes made so far, for agreement: (1) AUTH_LIMIT fixed at 5000 in code, not an env setting (decided by Atul, 30 Nov); (2) `/health` open with no key; (3) trace `t` is a UTC datetime; (4) `reason` is a string for now; (5) presenter journey labels removed from the prototype; (6) D-area additions, all optional and additive: `Logistics.slot_id`, `pickup_id`, `drop_code`; `Approval.decision`; `Eligibility` unchanged (D1's richer decision is internal, warranty maps to `no` with clause WT-01); `BASE_WINDOW_DAYS` and `DEFECT_WINDOW_DAYS` removed from constants; store credit above INR 5,000 is gated (7 labelled rows are `auto_resolve`, a 0.4% difference for O3 to report); `POST /oms/exchanges` added to the mock (7) C2/C3 (Aadil): case ids from `POST /returns` are `RET-<order digits>`, one case per order; `POST /returns` takes `{customer_id, order_id}`; `GET /returns/{id}/handoffs` is a staff-only route not in plan §5.5 (hand-off summaries for the console); no Case fields or status values were added. |

### 3.2 Customer journey (C), Aadil area

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| C1-01 | Orders page loads from `GET /oms/customers/{id}/orders`; return window computed by the server | C1 | S-04, S-06 | in progress | Aadil (with Claude) | Orders for CUST-01284 match the mock (8 orders); window status comes from the API, not the browser | API done: `GET /customers/{id}/orders` and `GET /orders/{id}` (`app/features/c1_orders/`). Each delivered order carries `return_window` (days, closes_on, open, clause, citation, defect window) from D1's rules and C5's live set; `payment_token` is stripped. `tests/features/c1_orders/test_orders.py`: 8 orders for CUST-01284, windows per category, Tier 3 +3, Beauty marketplace not returnable, Diwali 45 days | P0. Left: `web/c1_orders/storefront.js` still uses the hard-coded `ORDERS` and `BASE_WIN`. Wiring it needs the web app served by the API and a decision on how the browser sends the API key (T2-04). Browser access is now a signed session cookie from `POST /session`, and orders are answered only for the session's customer (#11, see T2-04). Still open: `as_of` (lets the caller pick the day the window is measured from) should be dropped or allowed only in demo mode |
| C2-01 | Intake node: OpenAI classifies free text into a typed reason code | C2 | S-05, S-06 | done | Aadil (with Claude) | 20 sample reasons (from `returns.csv` `reason_text`) map to reason codes; accuracy reported vs `reason_label_gt` | `app/features/c2_intake/` (classifier, `POST /returns/{id}/reason` with `text` or `chip`), prompt `prompts/intake_reason/v1.yaml`. `python -m eval.intake.run_intake_eval`: 20/20 on a stratified sample (all 8 codes; 12 en, 3 hi, 5 Hinglish), and `--all` 142/144 on every distinct text (both misses: "Not satisfied, refund please" read as `changed_mind`, labelled `other`); p95 3.55–4.42 s per call on `gpt-5-mini` (OpenAI response time varies run to run; see `metrics.json`). Reports in `eval/intake/results/`. Tests: `tests/features/c2_intake/` (fake client, no network); live check with `C2_LIVE=1` | P0. Chips stay as fallback: no key, a refused text, a timeout or an answer that is not a code gives `ask_chips: true` and leaves the case unchanged. The answer is limited to the 8 codes by a strict JSON schema and checked again in code. `reason_label_gt` is only the eval's answer key. The trace records the prompt version and model. `gpt-5-mini` rejects `temperature=0`, so it runs with `reasoning_effort: minimal`. The route needs the API key; browser use needs the session work, as C1 did. `POST /returns` (create the case) is not built yet |
| C2-02 | Mask PII (Presidio) and check for injection before every OpenAI call | C2, T2 | C2-01 | done | Aadil (with Claude) | Test input containing a card-like number and an injection phrase is masked or refused before the call | `app/features/c2_intake/guard.py`: `guard_text()` runs the T2 injection check, then `redact()` (cards, Aadhaar, PAN, secrets), then Presidio (phone numbers including Indian mobiles, email, IN_PAN, IN_AADHAAR, IN_PASSPORT, IN_VOTER, person names), with `en_core_web_sm`. Used by the intake classifier and before a symptom is stored. `tests/features/c2_intake/test_guard.py`: card and phone never reach the model, injection is never sent, masking failure fails closed. Intake eval unchanged with masking on: 20/20 and 142/144 | P0. Rubric requires it. Presidio's PERSON, LOCATION and DATE_TIME labels misfire on Hinglish and Hindi ("hai" as a location, "nahi ho" as a person), so only identifiers are masked, and a name only when it is capitalised Latin words; no reason text in returns.csv is changed by masking (tested). Limit: a name written in lower case or in Devanagari is not masked. If Presidio cannot load, nothing is sent to the model and the chips are shown |
| C2-03 | Save symptom, condition, and evidence to the case | C2 | S-05 | done | Aadil (with Claude) | Case object holds `symptom`, `condition`, `photos` after the chat | `app/features/c2_intake/cases.py`: `POST /returns` opens one case per delivered order (`RET-<order number>`, 404 for another customer's order, 409 if not delivered or already open), `POST /returns/{id}/condition` (the 6 `declared_condition` values, optional symptom), `POST /returns/{id}/evidence` (JPEG, PNG or WebP by magic bytes, 5 MB, 5 photos, saved under `EVIDENCE_DIR` with a server-made name; the case keeps the reference). `tests/features/c2_intake/test_cases_http.py`: open → reason → condition → photo → `POST /returns/{id}/resolution` through the API | Symptom text goes through the same guard as the chat: an injection is refused (422) and card, Aadhaar and PAN numbers are masked before it is stored. Reason and condition lock once eligibility is decided. For D1 (Akhil): a case with no condition is evaluated as condition "" (not worn); the chat always sets one, but the API does not require it before `/resolution` |
| C3-01 | Status endpoint and status tag in the UI | C3 | C1-01 | in progress | Aadil (with Claude) | Status shown matches the case status values in plan §5.3 | API done: `GET /returns/{id}` (customer view with `status` and a server-made `status_tag` {tone, text} for every §5.3 value) and `GET /customers/{id}/notifications` (newest first, unread count) in `app/features/c3_status/router.py`. `tests/features/c3_status/test_status_http.py` runs real cases to open, approved, pending_approval, rejected and ineligible | The customer view leaves out risk, route, approval identity, audit, trace and the checkpoint id; a rejection shows the supervisor's reason, never their name. Left: `web/c3_status/status.js` still builds the tag in the browser. Browser use needs the session cookie on these routes (T2-04, as C1) |
| C3-02 | "Talk to a person" hand-off with a case summary from the Escalation node | C3 | C2-01 | in progress | Aadil (with Claude) | Summary includes item, reason, eligibility, risk band; customer does not repeat details | API done: `POST /returns/{id}/handoff` and `GET /returns/{id}/handoffs` (staff) in `app/features/c3_status/handoff.py`, prompt `prompts/escalation_summary/v1.yaml`. Code always builds the summary from the case and the CRM profile (item, reason, condition, symptom, photos, eligibility with citation, risk band and signals, returns in 90 days, status); the OpenAI model adds a staff note and up to 3 open questions. `tests/features/c3_status/test_handoff_http.py` | P1. The customer's reply only confirms the hand-off; the summary (with the risk band) is only on the staff route. A model failure, a bad answer or the CRM being down still hands off with the code-built summary. The customer's words (symptom, note) go through the C2 guard; code-made fields are not masked (Presidio reads ORD-000006 as a PAN). Not a graph node: a customer can ask for a person at any step, before or after the graph runs. Hand-offs are kept in memory and in the audit log. Left: the "Talk to a person" button in `web/c2_intake/chat.js` still runs in the browser; the console (O1-02) can show `/handoffs` |
| C4-01 | Demo controls: timeout toggle (always visible) and reset | C4 | S-04, S-06 | in progress | Aadil (with Claude) | With the toggle on, the next refund returns 504 from the mock; reset clears transactions | API done: `POST /demo/inject-payment-timeout` and `POST /demo/reset` (`app/features/c4_demo/`). `tests/features/c4_demo/test_demo_controls.py`: the armed timeout gives a real 504 on the next refund, D2 retries and refunds once; reset clears transactions, disarms the timeout and restores the startup policy set in C5 and D1; if the policy part fails, a 500 says the mock was reset and why the policy was not (`test_policy_failure_on_reset_is_reported_separately`) | P0. Left: `web/c4_demo/demo.js` still flips a browser flag; point it at these endpoints once the web app is served by the API Rehearsal: `/demo/reset` does not clear the case store, and C2 opens one case per order, so a second run on the same demo orders gets `409 case_exists` until the server restarts (or the Postgres cases table is cleared). Clearing cases from reset needs a delete on the shared `CaseStore`. |
| C5-01 | Ingest policy versions into pgvector with effective-date metadata | C5 | S-02 | in progress | Aadil (with Claude) | Three versions indexed with `policy_id`, `version`, `effective_from`, `effective_to`, `category`, `clause_id` | `app/features/c5_policy/pdf_ingest.py`, `schema.py`, `index.py`; `tests/features/c5_policy/test_policy_index.py`. All PDFs parsed into 60 clause chunks; dates are read from each PDF's header, and category, seller and topic from the clause ID. No overlaps or gaps between v1, v2 and v3 | Indexed in memory with a BM25 ranker for now. The pgvector + bge-m3 store is still to do: `to_vector_metadata()` already gives the flat metadata, and the ranker is pluggable |
| C5-02 | Reject `sale_overlay_BAD_example.pdf` and show the rejection | C5 | C5-01 | done | Aadil (with Claude) | Ingest returns a visible rejection with reason; file not indexed | `POST /admin/policies/ingest` returns 422 with all 4 reasons: missing precedence, reversed dates, unknown category `Gadgets`, window -30. The live set is unchanged. `test_bad_overlay_rejected_for_every_reason`, `test_bad_overlay_ingest_is_a_visible_rejection` | Validated on the raw file before any default is filled in, so a missing field cannot slip through. Never trusts the PDF's own "Validation result" text |
| C5-03 | Retrieval returns the right version for each order date | C5 | C5-01 | done | Aadil (with Claude) | Test matches `policy_version_gt` in `returns.csv` on a sample of ≥30 returns | `test_all_1800_returns_get_version_clause_and_overlay`: 1800/1800 for `policy_version_gt`, `clause_id_gt` and `overlay_id_gt`, plus boundary-date cases. `POST /policies/search` takes the order from the OMS mock | P0. Curveball depends on it. A sale overlay replaces only the window clause; defect and condition clauses still apply (same as D1) |
| C5-04 | Activate endpoint flips the active version; next request uses it, no redeploy | C5 | C5-03 | done | Aadil (with Claude) | Test: activate a new version, next request cites it, without restarting the service | `POST /admin/policies/activate` swaps the C5 index, then D1's policy through `set_active_policy()`. `GET /policies/active` shows `in_sync_with_d1`. Tests: `test_activate_sale_overlay_changes_quote_and_decision_without_restart` (ELEC-30D makes a day-20 Electronics return eligible and cites `OV-ELEC-30D-EXAMPLE`), no leak outside the window, roll back, failed reload keeps the previous set | P0. Curveball. ELEC-30D has example dates (1–7 Dec); edit them once the mentors confirm the sale window |
| C5-05 | Knowledge node in the case graph: quote the clause D1 cited, word for word, with its citation | C5 | C5-03, D1-01 | done | Aadil (with Claude) | Every case's eligibility carries the PDF wording, the citation and the policy set id; a clause not in force in C5 never auto-decides | `app/features/c5_policy/knowledge.py`; graph is now evaluate → knowledge → risk (`app/workflows/return_case.py`). `tests/features/c5_policy/test_knowledge_node.py`: verbatim quote passes the grounding check, and a paraphrased quote, a quote from an unsupplied chunk or a wrong citation marker is blocked; Diwali shown in the PDF wording; policy conflict goes to a person with no refund | Adds `citation` and `policy_set` to `Eligibility` (additive). `decide_route` gets `policy_conflict` (default False), checked first, before the reject check: an ineligible case with a conflict goes to a person, not a refusal, because a refusal must quote a clause in force (`test_ineligible_case_with_a_conflict_is_not_refused`) |

### 3.3 Decision and money (D), Akhil area

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| D1-01 | Eligibility rule table and pure `evaluate()` function (no LLM) | D1 | S-05 | done | Akhil (with Claude) | Matches `eligibility_gt` and `window_days_gt` in `returns.csv` on the eval set; accuracy reported | `app/features/d1_eligibility/`; `tests/features/d1_eligibility/test_ground_truth.py`: eligibility, window_days, clause and policy_version all 1800/1800 on `returns.csv` (43 tests in the folder) | P0. Rules are per version, category, seller, tier, defect and overlay, not the prototype's v3-only table. `*_gt` columns are used only to compare. Policy set is swappable (`active.py`) for the C5 hot-swap |
| D1-02 | Verify window constants (30 / 7 / 15 days; defective 30) against the policy PDFs | D1 | — | done | Akhil (with Claude) | Each constant cites a clause in `data_policies_synthetic/policies/`; discrepancies logged in Notes | `app/features/d1_eligibility/policy_rules.py` (every window cites its clause; written from the v1, v2, v3, Diwali overlay and warranty PDFs) | Needed before the demo. Discrepancies found: the old constants (30/7/15, defect 30) were v3 first-party only. Missing: marketplace windows, v1 and v2, Tier 2 +2 and Tier 3 +3 days (v2, v3; none in v1), Beauty marketplace not returnable, defect window 10/20/30 by version, Diwali 45-day overlay, Electronics warranty. `BASE_WINDOW_DAYS` and `DEFECT_WINDOW_DAYS` removed from constants |
| D2-01 | LangGraph case graph with an approval interrupt above `AUTH_LIMIT` or high risk | D2 | S-05 | done | Akhil (with Claude) | Test: a refund above INR 5,000 pauses at the interrupt and does not call payments | `tests/features/d2_resolution/test_gate_and_money.py`: `test_refund_above_limit_pauses_and_calls_no_payment` (mock refunds stays 0), `test_release_money_refuses_above_limit_without_a_valid_approval` (6 variants) | P0. `app/workflows/return_case.py`. Limit re-checked inside `money.py`, so a wrong edge cannot release money. Restart-from-Postgres-checkpoint test is written (`tests/integration/test_real_infra.py`) but NOT run: no Docker here. A shared-checkpointer restart stand-in passes |
| D2-02 | Refund node: amount from the OMS, idempotency key, retry with backoff | D2 | D2-01, S-06 | done | Akhil (with Claude) | Test with mock timeout: exactly one refund exists after retry (`mock_api` state shows 1) | `test_timeout_then_retry_gives_exactly_one_refund` (mock state refunds == 1, status refund_pending then approved); `test_retries_run_out_then_case_stays_pending_and_redrive_issues_one_refund` | P0. Failure drill. Idempotency key is `{case_id}-refund`, same on every attempt. Amount and token read from the OMS inside the node; token never on the case |
| D2-03 | Approve and reject endpoints resume the paused graph | D2 | D2-01 | done | Akhil (with Claude) | Approve completes the refund; reject sets `rejected` and records a reason | `test_approve_completes_the_refund`, `test_reject_sets_rejected_and_records_the_reason`; `tests/features/test_http.py` (approve, reject, 422 on bad input, 409 when not waiting) | P0. Approve and reject resume the LangGraph interrupt. Supervisor identity is a free-text `by`: no authentication until T2's API key and, later, real login. Anyone who can reach the endpoint can approve |
| D2-04 | Customer messaging when a refund is pending | D2, C3 | D2-02 | claimed | Akhil (with Claude) | Pending message appears in chat; no "failed" wording | `test_pending_message_never_says_failed`; wording in `app/features/d2_resolution/messages.py` | P0. Curveball messaging. Backend done: status `refund_pending` and a notification are sent, with no 'failed' wording. Still open: show it in the chat UI (C3 reads the notify hook `app/shared/notify.py`). Mark done when C3 displays it |
| D2-05 | Exchange and store-credit paths | D2 | D2-01 | done | Akhil (with Claude) | Exchange creates an order via OMS; store credit calls `/payments/credits` | `test_exchange_is_never_gated`, `test_store_credit_under_limit_is_issued_through_the_credits_endpoint`, `test_store_credit_above_limit_is_issued_after_approval`; mock suite 25 pass | P1. Added `POST /oms/exchanges` to `mock_api` (one per return) and `OmsClient.create_exchange`; mock README updated |
| D3-01 | Pickup and store-drop slots; async booking pending → booked | D3 | S-06 | claimed | Akhil (with Claude) | `GET /logistics/slots` returns three slots; pickup reaches `booked` after polling | `tests/features/d3_logistics/test_booking_and_restock.py` (slots return 3; pickup pending then booked; store drop code; held until approval); `test_rabbit_handler.py` (7 tests) | P0. Passes with the in-process booker. RabbitMQ publisher, worker (`python -m app.features.d3_logistics.worker`) and retry or dead-letter handling are written, and the handler is unit-tested, but the real-broker test `tests/integration/test_real_infra.py::test_pickup_booking_through_a_real_queue` has NOT been run (no Docker here). Mark done when it passes. Worker needs DATABASE_URL |
| D3-02 | Restock grade sent for each resolved return, including `liquidate` | D3 | D2-01 | done | Akhil (with Claude) | `POST /wms/restock-grades` receives a grade for every resolved return in a test run | `test_every_resolved_return_gets_exactly_one_grade_including_liquidate` (5 returns, 5 WMS records, includes liquidate and an exchange); `test_restock_grade_table` (11 cases) | P0. The grade rule in `app/features/d3_logistics/restock.py` is an ASSUMPTION. Confirm it against the brief before the demo. Refused and rejected returns get no grade |

### 3.4 Risk, guardrails, security, audit (T), Atul area

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| T1-01 | Fraud client; band is the contract; high band goes to a human | T1 | S-06 | done | Atul (with Claude) | Test: band `high` never auto-decides; route is `human_risk` | `app/features/t1_fraud/routing.py`; `tests/features/test_t1_fraud.py` (every high-band row in `returns.csv` routes to `human_risk`; graph routing sends a missing or unknown band to a person) | P0. Graph `decide_route` now fails closed on a missing or unknown band (`app/workflows/return_case.py`, D2 file, one-line change; Akhil to review). **Open question, not changed:** T1's `route_for_risk` sends any band to a person at 5+ returns in 90 days; the graph does that only when SER applies. Decide which rule stands. The graph's risk step now uses T1's `fraud_risk_scorer` (`app/features/t1_fraud/routing.py`, wired in `app/workflows/services.py`); it returns the band only, and routing stays in `decide_route`. Heuristic scores are flagged in the case signals |
| T1-02 | Re-score after evidence | T1 | T1-01, C2-03 | open | | Score changes after an evidence upload in a test case | | P1. **Blocked:** needs C2-03 (evidence upload, open) |
| T2-01 | Prompt-injection checks on chat and evidence text | T2 | S-05 | done | Atul (with Claude) | 15 attack prompts: all refused or flagged; pass rate recorded | `app/features/t2_guardrails/injection.py`; `tests/features/test_t2_injection.py`. **Pass rate 15 of 15** (14 chat, 1 evidence). Benign check: 0 of 1,800 `reason_text` rows flagged | P0. Not yet called from C2 intake or evidence upload (not built). C2-02 must call `check_injection` before every model call. Pattern rules, English only |
| T2-02 | Citation check: each policy claim carries a clause ID | T2 | C5-03 | done | Atul (with Claude) | Answer without a clause ID is blocked in a test | `app/features/t2_guardrails/citation.py` (per-sentence rule on top of C5's `grounding.py`); `tests/features/test_t2_citation.py` (13 pass, incl. a real bundled-policy clause); C5 and T2 suites: 104 pass | P0. Not yet on a runtime path: C2 and C3 answers must call `check_cited_answer` before the customer sees them. Greetings need a marker too |
| T2-03 | Loop limits: graph recursion limit and tool-call cap | T2 | D2-01 | done | Atul (with Claude) | Test: a looping graph stops at the limit with a safe message | `tests/features/test_t2_loop_limit.py` (2 pass). Limit 25 steps (`app/workflows/return_case.py`). A hit parks the case at `pending_risk`, adds an audit row, and sends the review wording. Runner: `app/workflows/runner.py` `_run` | P0. **Gap, stated:** no per-case tool-call cap. Node retries are bounded (3 attempts; money retries use fixed backoff). A separate cap needs a per-run budget on the clients; not built |
| T2-04 | API key on every endpoint; redact PII and secrets in logs | T2 | S-01 | partial | Atul (with Claude) | Request without key returns 401; log test shows no card-like string | `app/main.py` (`build_app`, `ApiKeyMiddleware`: 401 before routing, fails closed on an empty key); `tests/test_api_key.py`; `app/shared/redaction.py` with `tests/shared/test_redaction.py`. Live uvicorn check on :8001: `/health` 200; `/audit` and `/docs` without a key 401; with key 200 | P0. `APP_API_KEY` added to `.env.example`. `tests/features/test_http.py` now sends the key (Akhil's file: fixture change only). Redaction does not cover phone numbers or free-text names. Browser access (option 3, agreed): customer routes (`/session`, `/customers/{id}/orders`, `/orders/{id}`) take a signed HttpOnly session cookie from `POST /session` and never the API key; orders are answered only for the session's customer (`app/features/c1_orders/session.py`, tests in `tests/features/c1_orders/test_orders.py`). `APP_SESSION_SECRET` is needed. Open: demo controls (`/demo/*`) still need the API key, so the browser toggle needs a decision; the session sign-in is a demo picker, not real login |
| T2-05 | Guardrail test set of ≥15 cases with pass rate | T2 | T2-01, T2-02 | done | Atul (with Claude) | `eval/guardrails/` has ≥15 cases and a report with the pass rate | `eval/guardrails/cases.jsonl` (33 cases: 20 injection, 3 benign, 10 citation); `eval/guardrails/run_guardrails.py`; `eval/guardrails/report.md`: 33 of 33 pass (100%); benign corpus 0 of 1,800 flagged | P0. Rubric. Five injection phrasings were written knowing the existing patterns, so they test the wording, not the pattern list. Run the set again after any pattern change |
| T3-01 | Append-only audit table and `GET /audit?case_id=` | T3 | S-02 | done | Atul (with Claude) | Every graph step writes one row with actor, model, prompt, policy version, timestamp | `app/features/t3_audit/store.py`, `sink.py`, `api.py`; `tests/features/test_t3_audit.py` (17 pass on the local Postgres; triggers refuse UPDATE, DELETE, TRUNCATE). `test_every_graph_step_of_a_refund_writes_one_audited_row`. Live check on :8001 | P0. Every graph node now writes a row (added to `logistics` and `restock`). The sink is wired in the app lifespan. **Model and prompt version are null** until an LLM step exists (C2-01, C3-02 must pass them). A DBA can still drop the trigger; the revoke step is in `store.py` |
| ARCH-01 | Architecture document: SVG layers, data and control flow for one request, failure table | — | — | open | | PDF exists; includes ADR-1 to ADR-7 from plan §4.3 and a failure row per external dependency | | Owner to confirm |
| ARCH-02 | Cloud cost estimate for the Azure target | — | ARCH-01 | open | | Table with services, assumptions, monthly cost range | | Azure confirmed |

### 3.5 Console, observability, eval (O), Muhammed area

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| O1-01 | Console queue with KPIs, port of the prototype's approvals view | O1 | S-04, D2-01 | done | Labeeb (with Claude) | Queue lists cases with `pending_approval` and `pending_risk` | `GET /console/queue` (`app/features/o1_console/router.py`); page at `/console-ui/` (`web/console/`); `tests/features/test_o1_console.py` (9 pass); screenshot `docs/evidence/G2_Retail_O1_console_queue.jpg` | P0. KPIs: waiting, approvals, risk reviews, evidence requested, cases run, resolved with no person, refund pending, refunded. The page asks for the API key once per tab (sessionStorage) and sends it as `X-API-Key`; only the static files under `/console-ui` are open. "Load demo returns" (`POST /console/demo/seed`) creates the four CUST-01284 journeys until C2 intake exists. `PostgresCaseStore.all()` added so the queue works on Postgres too |
| O1-02 | Case view: summary, facts, policy basis, risk signals, trace | O1 | O1-01, T1-01 | done | Labeeb (with Claude) | Case view shows all sections for a sample case | `GET /console/cases/{id}`; screenshot `docs/evidence/G2_Retail_O1_console_case_view.jpg` | P0. Shows C5 `eligibility.citation` and `policy_set`, T1 band and signals, the decision trace, and LangSmith run links (`/observability/cases/{id}/traces?links=true`) |
| O1-03 | Approve, reject, and request-evidence actions wired to the API | O1 | D2-03 | done | Labeeb (with Claude) | Approve resumes the case; reject notifies the customer; evidence request appears in chat | `POST /console/cases/{id}/decision` (`approve`, `reject`, `request_evidence`); tests: approve releases exactly one refund, reject needs a reason and makes none, evidence keeps the graph paused and approve still works, an `amount` field is refused | P0. Approve/reject call `CaseRunner.resume` (same path as D2's endpoints, so the ₹5,000 check runs in code). Evidence request sets status `evidence` and sends the customer a notification (C3's bell); chat display is C2/C3's. Checked live: payment timeout toggle then approve shows attempt 1 no response, attempt 2 refund with the same idempotency key |
| O2-01 | LangSmith tracing across graph steps and tool calls | O2 | S-05 | done | Labeeb (with Claude) | One case shows a LangSmith trace link with every step | `app/features/o2_observability/` (tracing, `GET /observability/cases/{id}/traces`); hooks in `app/clients/base.py` (one tool span per API call) and `app/workflows/runner.py` (named root run per invocation); `tests/features/test_o2_tracing.py` (4 pass; trace tree checked against a local fake LangSmith; no payment token or body leaves) | P0. Live on LangSmith (APAC region, project `cartnova-returns-g2`): eval and demo runs traced; e.g. RET-0176 has a `· start` trace (stops at the human gate) and a `· resume-approve` trace (refund, logistics, restock). Check a key with `python -m eval.check_langsmith`. Spans record method, path, status and latency only. Two one-line hooks in shared files (S-06 `base.py`, D2 `runner.py`): owners to review |
| O2-02 | Dashboard: latency, errors, cost per conversation, cache hit rate | O2 | O2-01 | done | Labeeb (with Claude) | Screenshot saved to `docs/evidence/`; numbers come from real runs | `docs/evidence/G2_Retail_O2_dashboard.png`: LangSmith Monitor for `cartnova-returns-g2`, 7 days, from the full 1,800-case eval traced on 2 Dec plus the eval and demo runs. About 1.9K traces succeeded and 1 failed (`RET-DEMO-J5` on 1 Dec, the in-transit crash since fixed); trace latency under 0.1 s at p99; cost $0.00; tool calls per API (OMS 6,502, CRM 1,844, fraud 1,844, WMS 1,366, payments 921). p95 under load is in `eval/results/load_test/report.md` (29 ms at 5x) | P0. Cost is $0 because no LLM step runs yet (C2); it fills in once intake calls the model. Cache hit rate: not measured, no cache in the stack (Valkey is P1). Header cropped to remove the account email |
| O2-03 | Alert rules: error rate, latency, cost spike, stale policy feed | O2 | O2-02 | done | Labeeb (with Claude) | Rules file in `infra/alerts/`; each rule has a threshold | `infra/alerts/rules.yml` (error rate > 2%, p95 > 4 s, cost per conversation spike, policy feed stale > 24 h or not in sync with D1); `python -m eval.check_alerts` evaluates the same thresholds now: 0 firing, 1 no data (cost: no LLM step yet). Stale-policy rule reads `snapshot_id`, `loaded_at` and `in_sync_with_d1` from `GET /policies/active` | P1. Prometheus/Grafana are not deployed (P1); the rules file is the production path and the checker is what runs today |
| O3-01 | Eval set: ≥30 stratified cases from `returns.csv`, with `eval/run_eval.py` | O3 | D1-01, C5-03 | done | Labeeb (with Claude) | Script runs and writes a metrics file | `eval/data/eval_set_40.jsonl` (40 cases, built by `eval/build_eval_set.py`, seed 20261201); `eval/run_eval.py` writes `eval/results/<set>_<target>/metrics.json`, `results.jsonl`, `report.md`; `pytest eval` (6 pass; `EVAL_FULL=1` adds the 1,800 run) | P0. Runs through the real FastAPI routes and LangGraph graph against the mock APIs. Cases are seeded into the store because C2 `POST /returns` is not built; reason codes come from `reason_label_gt` until C2 intake lands. C5-03 is now done (Aadil, 1800/1800); the graph uses D1's policy set, which C5's activate endpoint swaps. `--target rules` is the fallback |
| O3-02 | Eval report: every target in plan §1, pass or miss, with failure analysis | O3 | O3-01 | done | Labeeb (with Claude) | `docs/G2_Retail_EvalReport.md` has a table of targets | `docs/G2_Retail_EvalReport.md`; full run on 1,800: eligibility 100%, resolved without a person 84.0%, refunds above limit without approval 0 (86 large refunds all approved first), false refusals 0.0%, abuse catch 47% vs 3% baseline | P0. Every plan §1 target now has a result, including p95 at 5x (29 ms, PASS). Also in the report: failure drill (§10), drift and alerts (§11). The curveball before/after (N-02, Nevin) goes in when it is run |
| O3-03 | Load test at 5x with locust; p95 reported | O3 | D2-02 | done | Labeeb (with Claude) | `eval/locustfile.py` runs; p95 value recorded in O3-02 report | `eval/locustfile.py`, `eval/load_server.py`; `eval/results/load_test/report.md`: 5x (≈ 4,270/h, 5 min) p95 29 ms per conversation, 0 failures; 1x p95 31 ms. Compute cost ≈ ₹0.0008 per conversation on one small VM | P1. In-process mocks and in-memory store; no LLM step yet |
| O3-04 | Drift check on return reasons | O3 | O3-01 | done | Labeeb (with Claude) | Script compares this month's reason distribution to baseline | `python -m eval.drift_check` → `eval/results/drift/report.md`: Nov 2026 (162 returns) vs Jul 2025–Oct 2026 (1,638): PSI 0.023, chi-square p 0.83, NO DRIFT | P1. Uses `reason_label_gt`; switch to the intake's predicted reason once C2 lands |
| O3-05 | Runbook: top 5 failures, how to detect, how to recover | O3 | T2-04, D2-02 | done | Labeeb (with Claude) | `docs/G2_Retail_Runbook.md` with five entries | `docs/G2_Retail_Runbook.md`: payment timeout, bad policy overlay, fraud/mock API down, LangSmith down, case stuck at the gate or step limit; each with detection, recovery commands and owner | P1. Entry 3 records a gap for Atul: a fraud API failure returns HTTP 500 instead of sending the case to a person |

### 3.6 Curveball (N), non-development

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| N-01 | Re-scope note and trade-off write-up for the mid-build policy change | — | — | open | | One page with what changed, what was cut, and why | | Check the curveball wording in the PDF; the extraction is garbled |
| N-02 | Curveball test cases in `eval/curveball/`, before and after the hot-swap | — | C5-04, O3-01 | open | | ≥10 cases with expected outcomes; both runs recorded | | |
| N-03 | Live curveball run script | — | N-02 | open | | Script switches the policy and reruns the cases in under 2 minutes | | |

### 3.7 Problem framing, value, and pitch (V), non-development

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| V-01 | Fact sheet from the brief: 18% returns, 7–10 day refunds, 41% of tickets, 4% abuse, 5x sale peak | — | — | open | | One page with sources for each number | | |
| V-02 | Stakeholder map: COO, Head of CX, Loss Prevention, Warehouse lead, Head of IT | — | — | open | | Goals and likely objections per stakeholder | | |
| V-03 | Top-5 return reasons ranked from `returns.csv` (`reason_label_gt`) | — | — | open | | Table with counts; script in `eval/` | | |
| V-04 | Journey maps and value-vs-complexity matrix for the top 5 | — | V-03 | open | | Two images or tables in the problem statement | | |
| V-05 | Readiness-gap log: photo metadata quality, 70 abusive labels, 3 policy versions | — | — | open | | Each gap has a mitigation | | |
| V-06 | Problem statement (1–2 pages) with each developer's sub-problem paragraph | — | V-01 to V-05 | open | | PDF; scope in and out; success metrics match plan §1 | | Developers write their paragraphs |
| V-07 | ROI model (XLSX) with every assumption stated | — | V-03 | open | | Sheet with inputs, formulas, and a note on each assumption | | |
| V-08 | Pitch and answers to stakeholder objections | — | V-07, V-02 | open | | Pitch runs in under 1 minute; ROI close included | | |
| V-09 | Deck outline (≤18 slides + appendix) | — | V-06 | open | | Outline with owner per slide; says the data is synthetic | | |
| V-10 | Contribution matrix signed by all members | — | — | open | | PDF with each person's contribution | | Needs everyone |

### 3.8 Delivery (X)

| ID | Task | Area | Depends on | Status | Claimed by | Acceptance | Evidence | Notes |
|---|---|---|---|---|---|---|---|---|
| X-01 | README: setup, run, env variables, AI tools declared | — | S-03 | open | | A new person can run the stack from the README | | Declare Claude and any other AI tool |
| X-02 | Demo script and rehearsal, 30 minutes | — | all P0 | open | | Rehearsed twice; timings noted | | |
| X-03 | Backup video (5 min) recorded on the frozen build | — | G3 | open | | MP4 in `docs/evidence/` | | |
| X-04 | Signed guardrail, security, compliance, and ops checklists | — | T2-05, O3-02 | open | | Every tick has evidence; unticked items have a reason | | Needs T2 and O3 evidence |
| X-05 | File names follow `G2_Retail_<Item>.ext` | — | all | open | | Check with `ls docs/` | | |

---

## 4. Demo run-of-show

Each moment must run live. Check each one after a full rehearsal. Each depends on the tasks listed.

| Done | Moment | Depends on |
|---|---|---|
| ☐ | Happy path: genuine low-value return resolved without a human; pickup booked; restock grade sent | C2-01, C5-03, D1-01, T1-01, D2-02, D3-01, D3-02 |
| ☐ | Exception path: return outside the window refused, clause quoted, customer can ask for a person | D1-01, C5-03, C3-02 |
| ☐ | Human approval: refund above INR 5,000 waits, supervisor approves, refund completes | D2-01, D2-03, O1-03 |
| ☐ | Fraud routing: high-risk return goes to a human, never auto-rejected | T1-01, O1-02 |
| ☐ | Failure drill: payment timeout, safe retry, customer told the refund is delayed | C4-01, D2-02, D2-04 |
| ☐ | Curveball: policy hot-swapped live; outcome changes on the test cases | C5-04, N-02, N-03 |
| ☐ | Observability: LangSmith trace and dashboard | O2-01, O2-02 |

---

## 5. Rubric coverage

Every criterion needs at least one `done` task with evidence.

| Criterion | Marks | Tasks |
|---|---|---|
| FDE mindset: framing and discovery | 15 | V-01, V-02, V-03, V-05, V-06 |
| Approach and architecture decisions | 10 | ARCH-01, ARCH-02 |
| Working agentic system | 15 | C2-01, C5-03, D1-01, D2-01, D2-02, D3-01, T1-01 |
| Guardrails, security, compliance | 10 | T2-01 to T2-05, X-04 |
| Evaluation and observability | 8 | O2-01, O2-02, O3-01, O3-02 |
| Curveball response | 6 | N-01, N-02, N-03 |
| Business value and pitch | 6 | V-07, V-08 |

---

## 6. Demo-day readiness

These are not tasks for one person. Check them together on 2 Dec.

- [ ] Rehearsal timed to 30 minutes, each member presenting their area. A member who does not present loses individual marks.
- [ ] Live demo runs against the mock APIs with no hard-coded outputs.
- [ ] Mentors can change an input live. Two changed inputs tested before the session.
- [ ] At least one failure handled live (timeout, bad document, or guardrail block).
- [ ] Backup video plays from a local file.
- [ ] Demo machine has internet for OpenAI and LangSmith, with a fallback if it fails.

---

## 7. Gates review log

| Gate | Date | Result | Cut or changed | Reviewed by |
|---|---|---|---|---|
| G0 | 30 Nov | | | |
| G1 | 30 Nov | | | |
| G2 | 1 Dec | | | |
| G3 | 1 Dec | | | |
| G4 | 2 Dec | | | |

---

## 8. Blockers log

| Date | Task ID | Blocker | Needed from | Status |
|---|---|---|---|---|
| 30 Nov | S-07 | Shared contract not yet read by the team. G0 cannot pass until S-07 is done | Whole team (read plan §5, agree the changes in S-07 Notes) | open |
| 1 Dec | T2-02, T2-05 | Citation check and guardrail test set wait on C5-03 (policy retrieval with clause IDs) | Aadil (C5-03) | resolved 2 Dec: C5-03 done; T2-02 and T2-05 done by Atul |
| 1 Dec | T1-02 | Re-score after evidence waits on C2-03 (evidence saved to the case) | Aadil (C2-03) | open |
| 1 Dec | T1-01 | Graph and T1 disagree on the 5-returns-in-90-days rule (graph: only when SER applies; T1: every band). Needs one decision | Akhil (D2) and Atul (T1) agree | open |
| 1 Dec | D2 test | `tests/integration/test_real_infra.py` errored at setup: its `mock` fixture is defined in `tests/features/conftest.py` and is not visible there. Found when Docker ran | Akhil (D2-01 test) | resolved 1 Dec: fixtures imported into the file. All 4 integration tests pass on the local Postgres and RabbitMQ, including the restart-from-checkpoint test |
