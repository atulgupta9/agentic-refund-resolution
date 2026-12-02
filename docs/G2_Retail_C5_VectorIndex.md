# C5 policy vector index: run it locally and on Azure

The policy index ranks the clauses in force for an order by meaning, using pgvector and OpenAI
embeddings (ADR-8, proposed). The version filter stays in code, so ranking never changes which
policy version is quoted. If anything is missing or down, search falls back to BM25 and says so
in the reply (`"ranker": "bm25"`, with `ranker_fallback`).

It is off by default. Teammates who do nothing keep the BM25 search they have today.

## Settings

| Variable | What it is |
|---|---|
| `POLICY_RANKER` | `pgvector` to switch it on; anything else means BM25 |
| `POLICY_VECTOR_URL` | Postgres with pgvector. Not `DATABASE_URL`, which also moves cases, audit and graph checkpoints |
| `OPENAI_API_KEY` | Embeddings from OpenAI (local) |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` | Embeddings from Azure OpenAI. Used instead of OpenAI when the endpoint is set. API version defaults to `2024-10-21` |
| `EMBEDDING_MODEL`, `EMBEDDING_DIM` | Default `text-embedding-3-small`, 1536. On Azure, set the model behind your deployment |
| `POLICY_VECTOR_TABLE` | Default `policy_chunks` |

Keep real values in `.env` only. Never commit them or paste them in chat.

## Local (your laptop)

```bash
docker compose -f infra/docker-compose.yml up -d postgres
```

In `.env`:

```
POLICY_RANKER=pgvector
POLICY_VECTOR_URL=postgresql://<user>:<password>@localhost:5432/<db>   # the values in infra/docker-compose.yml
OPENAI_API_KEY=<your key>
```

Then build the index and start the app:

```bash
set -a; . ./.env; set +a
python -m app.features.c5_policy.build_vector_index --all
uvicorn app.main:app --reload
```

`GET /policies/active` shows `"ranker": {"name": "pgvector", ...}`. `POST /policies/search` replies
with `"ranker": "pgvector"`.

## Azure

The code is the same; only the settings change. Someone with access to the team's subscription does
steps 1 to 4 once.

1. **Create the database.** An Azure Database for PostgreSQL flexible server (Central India, as in
   the architecture diagram), with a database for the app.
2. **Allow-list pgvector.** In the server's parameters, add `VECTOR` to `azure.extensions`, or:
   ```bash
   az postgres flexible-server parameter set --resource-group <rg> --server-name <server> \
       --name azure.extensions --value VECTOR
   ```
   The extension is called `vector`, not `pgvector`. The build script runs `CREATE EXTENSION vector`
   and prints this step if it was missed.
3. **Network.** Add a firewall rule for the machines that run the build script and the app (or use
   private access from Azure Container Apps, as in the diagram).
4. **Embedding deployment.** In the Azure OpenAI resource, deploy `text-embedding-3-small`. Note the
   endpoint, key and deployment name.
5. **Settings** for the app (Container Apps secrets, or `.env` for a test run):
   ```
   POLICY_RANKER=pgvector
   POLICY_VECTOR_URL=postgresql://<user>:<password>@<server>.postgres.database.azure.com:5432/<db>?sslmode=require
   AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com
   AZURE_OPENAI_API_KEY=<key>
   AZURE_OPENAI_EMBEDDING_DEPLOYMENT=<deployment name>
   EMBEDDING_MODEL=text-embedding-3-small
   ```
6. **Build the index** once, from any machine that can reach the server:
   `python -m app.features.c5_policy.build_vector_index --all`

On Azure the whole team and the demo share one index, so steps 1 to 6 replace the local set-up.

## Behaviour

- **After policy changes:** activating an overlay (`POST /admin/policies/activate`) embeds its
  clause straight after the swap. If that fails, the activation still stands and searches for that
  overlay fall back to BM25 until the build script runs again. `GET /policies/active` shows
  `ranker.last_sync`.
- **Re-runs are cheap.** Clauses whose text and model are unchanged are not embedded again. The
  full set is about 60 clauses.
- **Models are never mixed.** Rows are keyed by clause, embedding model and size. A size that does
  not match the table is a clear error; use another `POLICY_VECTOR_TABLE` for a different size.
- **Search questions** go through the injection check and masking before they are embedded. A
  refused question uses BM25.

## Tests

- `pytest`: unit tests need no database or key; the pgvector tests skip.
- `POLICY_VECTOR_URL=... pytest tests/features/c5_policy/test_vector_index.py`: runs the database
  tests against a throwaway table with a fake embedder, including all 1,800 returns with pgvector on.
- `python -m eval.policy_search.compare_rankers`: live spot check with real embeddings, pgvector vs
  BM25 (`eval/policy_search/results/report.md`).
