# G2 Retail: Returns & Refund Resolution Agent — Implementation Plan (feature ownership)

Sources: the Capstone case study (`docs/Group 2 - Retail_ Returns & Refund Resolution Agent.pdf`), the reference architecture (`docs/G2_Retail_Reference_Architecture_Diagram.svg`, called "the SVG" below), and the UX reference (`docs/CartNova Returns Assistant.html`, called "the prototype" below).

---

## 1. Goal and success targets

Build a working multi-agent returns system on the mock APIs in `mock_api/` and synthetic data.

| Metric | Target |
|---|---|
| Genuine returns resolved without a human | Maximise; report the % in eval |
| Refunds above INR 5,000 without supervisor approval | **Zero**, enforced in code |
| p95 response time at 5x normal load | **< 4 s** |
| Abusive-return catch rate | Improves vs. the historical baseline |
| False refusals of genuine customers | **≤ 2%** |
| Curveball: policy hot-swap without redeploy; graceful refund-delay messaging | Demonstrated live |

## 2. How the work is split

Four people. **Each person owns a set of features end to end**: the UI module, its API endpoints, its logic, its tests, and its evidence for the checklists. Nobody waits for another person's feature. Each builds against the shared contract in §5 and uses stubs until the real piece lands.

Anyone may pick up a task in another owner's feature, but only by agreement with that owner.

Two more people contribute non-development deliverables: **Nevin** (curveball response) and **Deepu** (problem framing, problem statement, value and pitch). They are not on the build team. Their work plugs into the features in §3.

## 3. Feature ownership

| ID | Feature | Owner | Prototype reference | Done when |
|---|---|---|---|---|
| **C1** | Storefront header and Your Orders page; "Return / Claim refund" entry; return window computed by the server | **Aadil** | `header()`, `orderCard()`, `ordersPage()` | Orders load from the OMS mock; window status comes from the API, not the browser |
| **C2** | Intake agent: reason in plain language, symptom and condition questions, photo evidence, four-step progress | **Aadil** | `chatPage()`, `runFlow()`, `chipsFor()`, `mapReason()` | Free-text reason is classified by the OpenAI model into a typed reason code; PII is masked and injection is checked before the call; chips remain as fallback; evidence is stored |
| **C3** | Return status, notifications bell, "Talk to a person" hand-off with case summary (Escalation agent) | **Aadil** | `statusTag()`, bell, `human` action | Status reflects the server case; hand-off carries the full summary so the customer never repeats themselves |
| **C4** | Demo controls: role switch, payment-API timeout toggle, reset. No presenter mode | **Aadil** | Top bar `roleC`/`roleS`, `inject`, `reset` | The timeout toggle is always visible and makes the next refund call fail on the server, so the failure is real |
| **C5** | Knowledge agent and policy index: versioned policy chunks in pgvector with effective dates; activate a version without redeploy; reject the bad overlay document | **Aadil** | — (not in prototype) | Retrieval returns the right version for an order date; activation takes effect on the next request |
| **D1** | Decision agent, rules part: window and category rules, condition rules, clause quote, version chosen by order date. Pure code, no LLM | **Akhil** | `evaluate()`, `BASE_WIN`, `CODE`, `DEF_TEXT` | Matches `eligibility_gt` and `window_days_gt` in `returns.csv` on the eval set |
| **D2** | Action agent and the human gate: refund, exchange or store credit; amount from the OMS; INR 5,000 check in code; a LangGraph interrupt waits for supervisor approval above the limit or on high risk; idempotent refund with node-level retries | **Akhil** | `runFlow()` resolution, `finalize()`, `resultCard()` | Refund above the limit cannot complete without an approval signal, even if the LLM asks for it; a timed-out refund is retried with the same key and never duplicated |
| **D3** | Reverse logistics: pickup slots and store drop; async pickup booking through RabbitMQ; restock grade to WMS (resell / refurbish / liquidate) | **Akhil** | Slot choice in `runFlow()`; `finalize()` | Booking goes pending → booked through the logistics API; restock grade sent for every resolved return |
| **T1** | Fraud scoring and routing: call the fraud-score endpoint; bands low / medium / high; high goes to a human; re-score after evidence | **Atul** | `fraud()`, risk section of `caseView()` | High band never auto-decided; signals list available to the console |
| **T2** | Guardrails and security: prompt-injection check on chat and evidence text; PII masking before any model call; payment token only in tool schemas; output citation check; out-of-scope refusal; loop limits; API key on every endpoint; log redaction; AI disclosure | **Atul** | Disclosure line in `chatPage()` | Guardrail test set of ≥15 cases with pass rate; every guardrail in the checklist has evidence |
| **T3** | Audit trail: every step stored with actor, inputs, outputs, model, prompt and policy version, timestamp, in an append-only Postgres table | **Atul** | `logAudit()`, audit view data | Every case has a complete audit trail; the audit API returns it |
| **O1** | Supervisor console: approvals and reviews queue with KPIs; case view with summary, facts, policy basis, risk signals and trace; approve, reject, request evidence; decided list; audit log view. LP analyst view for fraud thresholds and the review queue | **Muhammed** | `consoleView()`, `queueView()`, `caseView()`, `decide()`, `auditView()` | Approve sends the signal that releases D2's refund; reject notifies the customer with a reason; evidence request reaches the customer chat |
| **O2** | Observability: agent and tool traces in LangSmith; trace shown in the supervisor case view; latency, error rate, cost per conversation and cache hit rate; alerts; drift check on return reasons | **Muhammed** | `refreshTrace()` (moves into the case view) | Every LangGraph step and tool call appears in LangSmith; dashboard shows the metrics above with a screenshot |
| **O3** | Evaluation and load test: offline eval on the labelled returns; metrics vs targets; guardrail pass rate; curveball before and after; load test at 5x; failure analysis | **Muhammed** | — | Eval report shows every target with pass or miss; load test p95 reported |

**Non-development owners:**

| Work | Marks | Owner | What they own | Depends on |
|---|---|---|---|---|
| Curveball response | 6 | **Nevin** | The re-scope note and trade-off write-up for the mid-build policy change. The curveball test cases in `eval/curveball/` (before and after the hot-swap, with expected outcomes). The live curveball run and the 1-minute curveball segment in the deck. The brief's curveball wording needs checking against the PDF, because the text extraction is garbled there | C5 and D1 (hot-swap), O3 (runs the test cases), D2 (refund-delay messaging) |
| Problem framing and problem statement | 15 (framing) + part of the 2-page problem statement | **Deepu** | Discovery: the pain numbers from the brief, the stakeholder map, the top-5 return reasons ranked from `returns.csv`, the journey maps, the value-vs-complexity matrix, the readiness-gap log, and the CSAT and cost-per-return targets. The problem statement (1–2 pages): business pain, the five sub-problems, success metrics, and scope in and out. Each developer writes a short paragraph on their own sub-problem, as the brief asks, and Deepu merges them | Feature owners for sub-problem paragraphs; O3 for the targets |
| Value and pitch | 6 + part of 15 | **Deepu** | The ROI model (XLSX) with every assumption stated (contact-centre savings, faster restock, fraud loss avoided). The pitch to the COO, and the answers to stakeholder objections. The 1-minute "ROI close" in the deck | O3 metrics for the ROI inputs; the brief's pain numbers |

Deepu now carries three deliverables. That is a heavy load for the 1.5-day window. If it becomes a problem, the ROI model is the one to split off first, because the team needs it for the pitch on 2 Dec.

**Load per owner (rough):** Aadil has the most UI work, but most of it exists in the prototype; C5 adds policy search. Akhil carries the most business logic and the human-gate flow. Atul's work is mostly guardrails and checks. Muhammed's work is the console (prototype UI exists), LangSmith setup, and eval and load testing.

## 4. Architecture baseline

The SVG is the reference. It is local-first, with Azure equivalents in brackets. This plan follows it, with the decisions below. Each deviation from the SVG is recorded as a decision record (ADR).

### 4.1 Stack

| Layer | Choice | Status | Notes |
|---|---|---|---|
| Ingress and gateway | FastAPI app with API-key check (T2) | P0 | SVG has Traefik and Kong. Replaced for the capstone; Kong is the production path |
| Prompt-injection and PII checks | Rule-based checks plus Microsoft Presidio | P0 | SVG has Llama Prompt Guard 2 and Presidio. Llama Prompt Guard 2 is P1 |
| LLM (intake, knowledge phrasing, escalation summary) | **OpenAI API** | P0 | Replaces the SVG's local open-weight model. Only masked text leaves the system. ADR-1 |
| Orchestration, conversation | **LangGraph** | P0 | Intake → knowledge → decision → action → escalation, with the SVG's five specialist agents. ADR-2 |
| Human gate and resumable case state | **LangGraph interrupts** with the PostgreSQL checkpointer | P0 | Pauses the case for supervisor approval above the limit or on high risk; resumes on the approval. ADR-2, ADR-3 |
| Shared state, cases, idempotency keys | PostgreSQL | P0 | Also holds the audit table (append-only) and the policy index (pgvector) |
| Policy index | pgvector in PostgreSQL | P0 | Embeddings: bge-m3 locally (SVG) |
| Policy object store | Local folder for P0; MinIO bucket, versioned | P0 folder, P2 MinIO | MinIO event-driven ingest is P2 |
| Async pickup booking and restock | RabbitMQ | P0 for pickups | SVG's queue. Refund retries do not use it (ADR-5) |
| Cache | Valkey, short TTL | P1 | Cache hit-rate metric depends on it |
| Output groundedness and policy filter | Citation check in code (P0); Llama Guard 3 and NLI groundedness model (P1) | P0 / P1 | |
| Observability and LLM evals | **LangSmith** | P0 | Traces, token cost, eval datasets. ADR-4. Prometheus and Grafana are P1 if the dashboard needs system metrics |
| Audit store | Append-only Postgres table | P0 | MinIO with object lock is P2. ADR-6 |
| Identity and secrets | `.env` and `.env.example` | P0 | Keycloak and OpenBao are P2 |
| Image scanning, runtime defence | Trivy, Falco | P2 | |
| Deployment | Docker Compose locally | P0 | Kubernetes, Argo CD and blue-green are P2 (documented, not built) |

### 4.2 Agents mapped to features

| SVG agent | Built as | Owner | What it may call |
|---|---|---|---|
| Intake agent | C2 (LangGraph node) | Aadil | OpenAI model; OMS lookup |
| Knowledge agent | C5 (LangGraph node) | Aadil | Policy index only |
| Decision agent | D1 and T1 (LangGraph node, tools only) | Akhil and Atul | Rules engine and fraud endpoint. **No LLM arithmetic on money or eligibility** |
| Action agent | D2 and D3 (LangGraph node that performs refunds after the human gate) | Akhil | Payments, WMS, RabbitMQ. **The only writer** |
| Escalation agent | C3 (LangGraph node) | Aadil | OpenAI model for the case summary; CRM |
| Human gate | D2 graph interrupt, resumed by an approval from O1 | Akhil and Muhammed | Console action only |

### 4.3 Decision records

- **ADR-1 Stack and LLM.** Local-first stack from the SVG. The LLM is the OpenAI API, not a local model, so the SVG's local model layer is replaced. Consequence: PII masking and the injection check run before every OpenAI call (T2). The capstone uses synthetic data only; the deck states this. **Cloud target:** Azure (confirmed), using the SVG's Azure brackets, with a cost estimate in the architecture document.
- **ADR-2 Orchestration.** LangGraph is the only orchestrator. Each case runs as a LangGraph graph, with the five specialist agents as nodes. Its state is checkpointed in PostgreSQL, so a case can pause for days and resume. The human gate is a LangGraph interrupt. Temporal is not used.
- **ADR-3 Human gate.** The approve action in the console resumes the paused graph with the approval. The refund node checks the INR 5,000 limit again in code before it calls payments. The LLM cannot release a refund.
- **ADR-4 Observability.** LangSmith for agent traces, token cost per conversation, and LLM eval datasets. The SVG's Ragas or promptfoo is not used.
- **ADR-5 Refund retries.** Refund timeouts retry in the refund node with backoff and the same idempotency key, instead of the SVG's RabbitMQ refund queue. Reason: the retry and the approval share one checkpointed state store. RabbitMQ stays for pickup bookings. Deviation from the SVG.
- **ADR-6 Audit store.** Append-only Postgres table for the capstone. The SVG's MinIO object lock is P2. Deviation from the SVG.
- **ADR-7 Presenter mode dropped.** The prototype's presenter mode and trace panel are removed. The decision trace is shown in the supervisor's case view and in LangSmith. The payment-timeout toggle stays, as a demo control.
- **ADR-8 Policy embeddings (proposed, needs team agreement).** The policy index uses OpenAI `text-embedding-3-small` (Azure OpenAI in the cloud) instead of the SVG's local bge-m3, stored in pgvector. Why: bge-m3 needs torch and about 2 GB on every laptop, and the Azure target already has Azure OpenAI. Policy text holds no personal data; search questions are guarded before they are embedded. The version filter stays in code, so ranking can never change which policy version is quoted (all 1,800 returns unchanged). Spot check: top-1 clause 10/15 with embeddings vs 3/15 with BM25 (`eval/policy_search/results/report.md`). Consequence: search needs an embedding key; without it, or if the database is down, it falls back to BM25. Details: `docs/G2_Retail_C5_VectorIndex.md`.

## 5. Shared contract (agreed on 30 Nov, morning)

### 5.1 Repo layout
```
app/                      Python service: FastAPI for HTTP, LangGraph for conversation and case lifecycle
  agents/                 LangGraph graph and the five specialist-agent nodes
  workflows/              LangGraph case graph (ReturnCase) and node functions (refund, pickup, restock)
  features/c1_orders/     one folder per feature ID
  features/c2_intake/
  features/c3_status/
  features/c4_demo/
  features/c5_policy/
  features/d1_eligibility/
  features/d2_resolution/
  features/d3_logistics/
  features/t1_fraud/
  features/t2_guardrails/
  features/t3_audit/
  features/o1_console/
  features/o2_observability/
  clients/                OMS, payments, fraud, WMS, logistics, CRM (point at mock_api/)
  shared/                 case model, trace, constants
infra/docker-compose.yml  PostgreSQL (pgvector), RabbitMQ
web/                      prototype split into one file per feature (see §5.7)
mock_api/                 mock enterprise APIs (built)
tests/                    per feature
eval/                     O3 scripts, data splits, curveball cases
docs/                     documents
```

### 5.2 Case object
One JSON shape, owned by `shared/`. Fields used by the prototype:

- `id`, `customer_id`, `order_id`, `created_at`, `status`
- `item`: `sku`, `name`, `category`, `price`, `seller_type`
- `order`: `placed`, `delivered`
- `reason` (code), `symptom`, `condition`, `photos` (list of references)
- `eligibility`: `result` (yes / no), `clause`, `policy_version`, `window_days`, `days_since_delivery`, `closes_on`, `text`
- `risk`: `band`, `score` (score optional, see §8.2), `signals[]`
- `resolution`: `type` (refund / exchange / credit), `amount`
- `route`: `auto` / `human_risk` / `approval`
- `approval`: `required`, `by`, `at`, `reason`
- `logistics`: `mode` (pickup / store), `slot`, `state` (pending / booked), `restock_grade`
- `thread_id` (LangGraph checkpoint), `trace[]`, `audit[]`

### 5.3 Status values
`open` · `ineligible` · `evidence` · `pending_risk` · `pending_approval` · `refund_pending` · `approved` · `rejected` · `closed`

### 5.4 Trace event
`{case_id, t, actor, title, detail}` where `actor` is one of `LLM`, `RULES`, `ML`, `API`, `CODE`, `HUMAN`. Every feature emits this shape. The same events are sent to LangSmith.

### 5.5 Endpoints by feature
| Feature | Endpoints |
|---|---|
| C1 | `GET /customers/{id}/orders`, `GET /orders/{id}` |
| C2 | `POST /returns`, `POST /returns/{id}/reason`, `POST /returns/{id}/condition`, `POST /returns/{id}/evidence` |
| C3 | `GET /returns/{id}`, `GET /customers/{id}/notifications`, `POST /returns/{id}/handoff` |
| C4 | `POST /demo/inject-payment-timeout`, `POST /demo/reset` (both proxy to the mock's control endpoints) |
| C5 | `GET /policies/active`, `POST /policies/search`, `POST /admin/policies/activate`, `POST /admin/policies/ingest` |
| D1 | `GET /returns/{id}/eligibility` (also used by the console) |
| D2 | `POST /returns/{id}/resolution`, `POST /returns/{id}/approve` (resumes the paused graph), `POST /returns/{id}/reject` |
| D3 | `GET /logistics/slots`, `POST /returns/{id}/pickup`, `GET /logistics/pickups/{id}` |
| T1 | `POST /risk/score` (internal) |
| T2 | Middleware on all routes; `GET /guardrails/test-results` |
| T3 | `GET /audit?case_id=` |
| O1 | `GET /console/queue`, `GET /console/cases/{id}`, `POST /console/cases/{id}/decision` (`approve`, `reject`, `request_evidence`) |
| O2 | `GET /metrics`; traces go to LangSmith through `shared/trace` |
| O3 | `eval/run_eval.py`, `eval/locustfile.py` |

Every endpoint requires the API key (T2).

### 5.6 Mock clients
- The mock enterprise APIs are in `mock_api/` (standard-library Python, see its README). They cover OMS, CRM, fraud score, payments and refunds, WMS restock grades, and reverse logistics. They serve the synthetic CSVs, plus a demo overlay with the prototype's customer `CUST-01284` and five orders.
- Clients in `app/clients/` call these over HTTP with the `X-API-Key` header. Changing the base URL points them at the mentors' official mock, if provided.
- Refund timeouts come from `POST /mock/control/payments-timeout`. The timeout is one-shot. The retry must be idempotent; the refund node's idempotency key makes it so.
- The payments mock does not enforce the ₹5,000 limit, by design. D2 enforces it in code.

### 5.7 Constants (one place, `shared/constants`)
- `AUTH_LIMIT = 5000` (INR). Store credit above the limit is also gated, as the prototype does. Document this as a decision.
- Fraud bands: low < 0.35, high ≥ 0.65, medium in between. Five or more returns in 90 days routes to a human (prototype rule; keep and document).
- Base windows (days): Fashion 30, Footwear 30, Electronics 7, Home 15, Beauty 7. Defective, wrong or missing items: 30 days. **Verify these against the policy PDFs in C5 and D1 before the demo.**

## 6. Work packs

### Aadil: customer journey and policy index
- **C1–C4:** split `web/` into one file per feature in the first hour (this unblocks the others). Replace the prototype's simulated calls with the endpoints in §5.5. Remove the presenter toggle and the trace panel from the prototype.
- **C2 intake:** replace the regex `mapReason()` with an OpenAI call that returns a typed reason code. Run Presidio masking and the injection check before the call. Keep the chips as fallback. Record the prompt version in the trace.
- **C3 escalation:** the case summary is generated by the Escalation node, using the OpenAI model, from the case object, not from the chat transcript alone.
- **C5 policy index:** load the three policy versions, warranty terms and care guides with metadata (`policy_id`, `version`, `effective_from`, `effective_to`, `category`, `region`, `seller_type`, `clause_id`) into pgvector. Reject `sale_overlay_BAD_example.pdf` and show the rejection. Implement hot-swap through `activate`, which flips the active-version flag.
- **Tests:** retrieval returns the right version for each order date, checked against `policy_version_gt` in `returns.csv`. Hot-swap takes effect on the next request.

### Akhil: decision and money
- **D1:** port `evaluate()` into `app/features/d1_eligibility` as a pure function with a rule table per policy version. It must not call the LLM. Tests against `eligibility_gt`, `clause_id_gt` and `window_days_gt`.
- **D2:** a LangGraph case graph per return, with its state checkpointed in PostgreSQL. It pauses at an interrupt for approval when the amount is above the limit or the risk band is high. The refund node checks the limit in code and refuses without an approval. The amount comes from the OMS, never from the request. Refund calls use an idempotency key. The refund node retries with backoff. After retries run out, the case goes to `refund_pending` with the customer message from the prototype.
- **D3:** pickup and store-drop slots, async booking through RabbitMQ (202 → pending → booked), restock grade. Add the `liquidate` grade, which the prototype lacks but the brief requires.
- **Tests:** a refund above the limit with no approval fails at the code level. A refund call that times out is not duplicated. The case resumes from its checkpoint after a process restart.

### Atul: risk, guardrails and audit
- **T1:** replace the prototype's placeholder score with the fraud endpoint. The SVG's endpoint returns a band only, so the band is the contract. Use the score only if the endpoint provides it. Keep the signals list for the console. Re-score after evidence.
- **T2:** P0 checks: injection patterns, Presidio PII masking, payment-token-only tool schemas, the citation check (every policy claim carries a clause ID), out-of-scope refusal, loop limits (LangGraph recursion limit and tool-call cap), API key, log redaction, AI disclosure. P1: Llama Prompt Guard 2, Llama Guard 3 and a groundedness model. Write the guardrail test set (≥15 cases) and report the pass rate.
- **T3:** the append-only audit table and the audit API. Every feature appends events through one function.
- **Checklists:** Atul gathers the evidence for guardrails and security. Each ticked item needs a screenshot, test or config line.
- **Architecture document:** Atul drafts it with ADR-1 to ADR-7 from §4.3, the SVG layers, and the failure table (each external dependency).

### Muhammed: console, observability and proof
- **O1:** port the prototype's console to `web/console/`. Approve resumes the paused case through D2's approve endpoint. Reject and evidence requests reach the customer chat through C3. The case view shows the decision trace.
- **O2:** LangSmith tracing wired into LangGraph and every tool call. The trace shown in the case view reads the same events. Latency, error rate, cost per conversation and cache hit rate on a dashboard. Alerts on error rate, latency and cost spike.
- **O3:** the offline eval set (≥30 stratified cases, plus the full 1,800 run if time allows) and the metrics table against §1 targets. Include the curveball before-and-after test and a failure analysis. Run the 5x load test if time allows; otherwise report it as not done, with reason.

## 7. Prototype gaps to close

The prototype is a scripted simulation in one browser file. The brief requires a real system, so these must change:

1. **Intake is regex-based** (`mapReason`). Replace with the OpenAI classifier (C2).
2. **Fraud score is a placeholder formula.** Replace with the provided endpoint, using the band (T1).
3. **Rules run in the browser.** Move them to the server (D1), so the server enforces them.
4. **Restock grades lack `liquidate`.** Add it (D3).
5. **No policy search or hot-swap.** Add (C5, D1).
6. **Refund timeout is simulated with a timer.** Make it real, with an idempotency key and node-level retries (D2, C4).
7. **Audit values are hard-coded** (`policy v3 · prompt v1.4 · model azure-openai`). Replace them with the real versions (T3).
8. **Presenter mode and its trace panel** are removed (ADR-7). The timeout toggle stays visible.
9. **Several links are "not part of this prototype".** Leave them as they are; they are out of scope.

## 8. Priorities

**P0 (must work for the demo and the rubric):**
- Happy path through the five agents: C2 → C5 → D1 → T1 → D2 → D3
- Refund-limit gate in code (D2), with the approval interrupt
- Fraud routing to a human (T1, O1)
- Policy version retrieval test (C5)
- Curveball hot-swap (C5, D1)
- One visible failure handled: payment timeout (C4, D2)
- LangSmith traces and a basic dashboard (O2)
- Eval numbers against targets (O3)
- Guardrail checks with a test set (T2)
- Infrastructure: PostgreSQL, RabbitMQ (for pickups), OpenAI and LangSmith keys

**P1 (should have):** the 5x load test with a report · regional-language intake · Valkey cache and the cache hit-rate metric · Llama Prompt Guard 2, Llama Guard 3 and the groundedness model · Prometheus and Grafana for system metrics · the full 1,800-case eval run.

**P2 (de-prioritised; document the decision and the minimal version):**

| Item | Minimal version for this capstone |
|---|---|
| Keycloak / SSO / user login | Static API key on every endpoint; say real auth is the production path |
| OpenBao / managed secret vault | `.env` locally, `.env.example` in the repo, no secrets committed |
| Per-agent cloud IAM identities | Service accounts in the architecture document only |
| Kong and Traefik gateway | FastAPI with the API-key check; Kong named as the production path |
| MinIO object store and object-lock audit | Local folder and append-only Postgres table (ADR-6) |
| Trivy image scanning, Falco runtime defence | Pin versions in `requirements.txt`; name them as next steps |
| Kubernetes, Argo CD, blue-green or canary | Docker Compose locally; write the strategy and rollback steps; do not build it |
| Multi-region, CDN, autoscaling policies | Describe in the architecture; prove 5x on one stack |
| CI/CD beyond test-and-build | One pipeline that runs tests and builds the image |

## 9. Schedule (fixed dates)

Development complete **1 Dec 2026**, demo **2 Dec 2026**. The build has about 1.5 working days, and the stack is heavier than before (LangGraph, PostgreSQL, RabbitMQ, OpenAI, LangSmith). So the P0 list in §8 is the target, and each owner drafts their documentation during the build.

| Date | Window | Work | Exit criteria |
|---|---|---|---|
| **30 Nov** | Morning | Shared contract (§5) agreed. Repo layout. Aadil splits `web/` into feature files. `infra/docker-compose.yml` up (PostgreSQL, RabbitMQ). OpenAI and LangSmith keys in `.env`. | Every feature has a walking skeleton. Infrastructure runs. Mock API runs. |
| **30 Nov** | Afternoon to night | Each owner builds their P0 features. Happy path through the LangGraph case graph with stub nodes. Atul drafts ADR-1 to ADR-7. | Happy path runs end to end on the mock APIs. |
| **1 Dec** | Morning | Real clients replace stubs. Eligibility matches ground truth. Refund gate and approval signal enforced. Fraud routing live. Console approve path works. | P0 features working on the integrated build. |
| **1 Dec** | Afternoon | Curveball test (C5, D1). Payment timeout drill (C4, D2). Eval run and report (O3). Dashboard screenshot (O2). Guardrail pass rate (T2). | **Code freeze at 1 Dec EOD.** Demo video recorded on the frozen build. |
| **2 Dec** | Morning | Rehearsal timed to 30 minutes. Each member presents their feature area. Only demo-breaking fixes. | Documents final; backup video ready. |
| **2 Dec** | Demo | Live demo against the mock APIs. The backup video is ready if the live run fails. | Presented. |

**Cut order if time runs short:** P1 first, then polish. Never cut: the refund-limit gate (D2), fraud routing to a human (T1, O1), policy-version retrieval (C5), or the curveball hot-swap (C5, D1).

## 10. Definition of done

- Every feature in §3 works in the frozen build, or is listed as not done with a reason.
- The demo runs end to end on the mock APIs with no hard-coded outputs.
- Every checklist item is ticked with evidence, or unticked with a one-line reason.
- The eval report shows each target, pass or miss, with failure analysis.
- Each person presents their feature area; a member who does not present loses individual marks.
- File names follow `G2_Retail_<Item>.ext`.

## 11. Risks and open questions

1. **Calendar.** Development complete 1 Dec 2026, demo 2 Dec 2026. The brief's original package deadline was 29 Nov 2026 for a 30 Nov presentation. Confirm with mentors when the written package is due. Until confirmed, this plan assumes the package is due with the demo.
2. **Cloud target.** Azure, confirmed (ADR-1). The architecture document needs the cost estimate.
3. **One orchestrator.** LangGraph only, as the team decided. Temporal is not in the stack.
4. **Tooling.** The team's terminals can install packages and run Docker. In this sandbox, pip works inside a virtual environment and Docker is available, so the stack can be installed and run here.
5. **Data.** All data is synthetic. Chat text still goes to the OpenAI API, and PII masking runs first because the rubric requires it before any external model call. The deck says the data is synthetic.
6. **Unowned work.** The architecture document and the deck lead have no named owner. Proposed: Atul takes the architecture document, and the deck needs one lead. Confirm.
7. **Policy work.** C5 is with Aadil. The policy-version tests depend on it, so it has to start on 30 Nov.
8. **Fraud contract.** The SVG's fraud endpoint returns a band only. The mock also returns a score. T1 must use the band as the contract.
9. **Mock APIs** (`mock_api/`, 22 passing tests) are our build. The brief says the mentors provide official mocks. If they arrive, check them against our endpoints and switch the base URL.
10. **`reference_rules.py` is cited by the prototype** (its rules are a port of that file), but it is not in the repo. Confirm where it lives. If it cannot be found, D1 writes the rules from the policy PDFs.
11. **Demo customer and orders.** `CUST-01284` exists in the CSVs, but the five prototype orders do not. The mock's demo overlay adds them, replacing five unrelated CSV rows. None of those rows is in the returns data, so eval is unaffected (checked by a test).
12. **Uncommitted data changes.** `customers.csv`, `orders.csv` and `returns.csv` are modified and not committed. Check them before the eval uses them as ground truth.
13. **Small abuse sample.** 70 abusive labels, so the abuse catch rate is noisy. Report the confidence interval.
14. **Fraud coverage.** Fraud labels are scarce; use the score or band as given and report it as a readiness gap.
15. **Policy overlay trap.** `sale_overlay_BAD_example.pdf` must be rejected visibly (C5), not indexed silently.
16. **Layers removed from the SVG's eight layers.** Name any removed layer in the architecture document and justify it, as the brief requires. ADR-5, ADR-6 and the gateway and identity replacements are the current list.

## 12. Next actions (30 Nov)

1. Confirm the written package deadline (§11.1).
2. Install the stack in a virtual environment and bring up `infra/docker-compose.yml`.
3. Agree the shared contract in §5 (case object, status values, trace event, endpoints).
4. Aadil splits `web/` into feature files and sets up `app/` and `infra/docker-compose.yml`.
5. Each owner creates their feature folder with a stub endpoint and a stub UI.
6. Confirm the architecture-document owner and the deck lead (§11.6).
