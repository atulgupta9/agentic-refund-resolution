# agentic-refund-resolution

Agentic refund resolution for the CartNova returns case (Group 2, retail). A customer asks for a return. The system checks the return against the policy, scores the risk, and either resolves it, sends it for supervisor approval, sends it to a person, or refuses it with the clause quoted. Money moves only after the required approval. All data is synthetic.

## What is in the repo

| Path | What it is |
|---|---|
| `app/` | FastAPI service and the LangGraph case graph (eligibility, risk, routing, human gate, refund, logistics, restock). Served as `app.main:app`. |
| `mock_api/` | Mock enterprise APIs over HTTP: OMS, CRM, fraud score, payments, WMS, logistics. Reads `data_policies_synthetic/`. |
| `web/` | Browser pages, served by the app at `/web/`. The live customer page is `/web/shop/`. |
| `eval/` | Evaluation harness, load test, failure drill, drift and alert checks. See [Evaluation](#evaluation). |
| `prompts/` | Versioned LLM prompts (intake reason, escalation summary). |
| `tests/` | Unit and HTTP tests. |
| `infra/` | `docker-compose.yml` (Postgres with pgvector, RabbitMQ) and alert rules. |
| `docs/` | Plan, checklist, runbook, live-shop guide and the evaluation report (`docs/G2_Retail_EvalReport.md`). |

## Requirements

- Python 3.12. System Python 3.9 is too old.
- Docker, only if you want the Postgres and RabbitMQ services. The in-memory stack runs without them.

## Setup

Run these from the repo root.

**Bash (Git Bash, macOS, Linux):**

```bash
python3.12 -m venv .venv
source .venv/bin/activate        # Windows Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt  # includes the spaCy model en_core_web_sm for PII masking
```

**PowerShell (Windows):**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If you use `uv`: `uv venv --python 3.12 .venv` and `uv pip install --python .venv/bin/python -r requirements.txt`.

Then create your local env file:

```bash
cp .env.example .env             # then fill in the values below
```

`.env` is git-ignored. Never commit real values.

## Environment variables

Set these in `.env`. The app does not read `.env` by itself, so load it into the shell first (see [Run the app](#run-the-app)).

| Variable | Needed for | Notes |
|---|---|---|
| `APP_API_KEY` | Every keyed route | Sent as the `X-API-Key` header. If unset, every keyed route refuses the request (fails closed). `/health` needs no key. |
| `APP_SESSION_SECRET` | Browser sign-in (`POST /session`) | Signs the customer session cookie. Unset means sign-in returns 503. |
| `MOCK_API_KEY` | The mock APIs and the app's calls to them | Defaults to `mock-local-key` in the mock server if unset. Use the same value for both. |
| `MOCK_BASE_URL` | The app's calls to the mock | Default `http://localhost:8080`. |
| `MOCK_DATA_DIR` | The mock server | Optional. Defaults to `data_policies_synthetic/data`. |
| `OPENAI_API_KEY` | LLM intake (C2), escalation summary (C3-02) | Only masked text is sent. Without a key, the chat falls back to the reason chips. |
| `OPENAI_MODEL` | As above | Defaults to `gpt-5-mini`. |
| `OPENAI_TIMEOUT_S` | As above | Seconds before an OpenAI call gives up and the chips are shown. Default 15. |
| `EVIDENCE_DIR` | Photo uploads (C2-03) | Where uploaded photos are stored. Default `var/evidence/` (git-ignored). |
| `DATABASE_URL` | Postgres case store, audit and policy index | Format `postgresql://<user>:<password>@localhost:5432/<db>`. Matches `infra/docker-compose.yml`. Optional: the default is in-memory. |
| `RABBITMQ_URL` | Async pickup bookings (ADR-5) | Format `amqp://<user>:<password>@localhost:5672/%2F`. Leave empty to book pickups on a background thread. |
| `LANGSMITH_API_KEY`, `LANGSMITH_ENDPOINT`, `LANGSMITH_PROJECT`, `LANGSMITH_TRACING` | Traces (ADR-4) | Optional. Tracing is off unless configured. The eval uses the APAC endpoint `https://apac.api.smith.langchain.com`. Check a key with `python -m eval.check_langsmith`, which does not print it. |
| `AUTH_LIMIT` | Not read at runtime | The ₹5,000 limit is fixed in `app/shared/constants.py`. Setting this does nothing. |

Generate the two random secrets with any long random string, for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## Run the app

The live shop needs the mock APIs and the app running together. Use three terminals, all in the repo root with the venv active.

**1. Mock enterprise APIs** (terminal 1):

```bash
python3 mock_api/server.py --port 8080
```

**2. The app** (terminal 2). Load `.env` first:

```bash
set -a; . ./.env; set +a
uvicorn app.main:app --port 8000
```

PowerShell has no `set -a`. Set the variables one by one for the session instead, for example `$env:APP_API_KEY = "..."`.

**3. Open the pages:**

- Live customer shop: <http://localhost:8000/web/shop/> (choose the demo customer)
- Supervisor console: <http://localhost:8000/console-ui/>
- API docs: <http://localhost:8000/docs> (needs `X-API-Key`)
- Health check: `curl -s localhost:8000/health`

To check the mock is up: `curl -s localhost:8080/health`.

For Postgres and RabbitMQ: `docker compose -f infra/docker-compose.yml up -d`, then set `DATABASE_URL` and `RABBITMQ_URL` in `.env`.

## Tests

```bash
pytest -q                  # unit and HTTP tests (no network, no keys needed)
pytest eval -q            # the evaluation target gate on the 40-case set
EVAL_FULL=1 pytest eval -q  # also runs the 1,800-case set
```

Intake tests use a fake OpenAI client. The live intake check runs only with `C2_LIVE=1` and an `OPENAI_API_KEY`.

## Evaluation

Every case goes through the real backend: the FastAPI routes, the LangGraph graph and the mock APIs over HTTP. Expected outcomes come only from the labelled columns, which the system never sees.

```bash
python -m eval.run_eval                  # 40 cases, real graph
python -m eval.run_eval --set full       # 1,800 cases, real graph (about 15 s on the original run)
python -m eval.run_eval --target rules   # fallback: rules engine only
python -m eval.demo_scenarios            # the five prototype demo orders
python -m eval.failure_drill             # 100 refunds with payment timeouts
python -m eval.load_server               # serves the backend with 1,800 seeded cases for the Locust run in eval/locustfile.py (set LOAD_API_KEY first)
python -m eval.drift_check               # return-reason drift
python -m eval.check_alerts              # alert thresholds against the latest results
```

Outputs go to `eval/results/<set>_<target>/` (`metrics.json`, `results.jsonl`, `report.md`). The run exits with code 1 if a target misses.

Current status is in `docs/G2_Retail_EvalReport.md`. The intake-in-the-loop run (the harness calling the real intake route, rather than using labelled reason codes) is not built yet. It needs `OPENAI_API_KEY`.

## Docs

- `docs/G2_Retail_ImplementationPlan.md`: the plan and shared contract.
- `docs/G2_Retail_DemoChecklist.md`: task status with evidence.
- `docs/G2_Retail_LiveShop.md`: how to run the live customer shop.
- `docs/G2_Retail_Runbook.md`: top five failures, how to detect and recover.
- `docs/G2_Retail_EvalReport.md`: evaluation results and failure analysis.
