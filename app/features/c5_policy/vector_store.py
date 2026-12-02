"""pgvector store and ranker for the C5 policy index (C5-01).

The version filter stays in code: `select_applicable` picks the clauses in force for the order,
exactly as before. pgvector only orders those few candidates by meaning, so it can never quote a
clause from the wrong version. The exact clause lookup (knowledge node) does not use ranking.

Where it lives is one setting, POLICY_VECTOR_URL: the local Docker Postgres
(infra/docker-compose.yml) or Azure Database for PostgreSQL flexible server (add sslmode=require).
It is deliberately not DATABASE_URL, which also moves cases, audit and graph checkpoints.
POLICY_RANKER=pgvector switches it on; anything else keeps BM25.

Any failure while ranking (database down, no key, a timeout, a clause without a vector, a refused
question) gives BM25 for that whole request. Scores are never mixed. The search reply says which
ranker ran.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from app.features.c5_policy.embeddings import Embedder, embedder_from_env
from app.features.c5_policy.retrieval import BM25Ranker
from app.features.c5_policy.schema import PolicyChunk
from app.features.t2_guardrails.injection import check_injection
from app.shared.redaction import redact

log = logging.getLogger(__name__)

DEFAULT_TABLE = "policy_chunks"
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

AZURE_EXTENSION_HINT = (
    "CREATE EXTENSION vector failed. On Azure Database for PostgreSQL flexible server, allow-list it "
    "first: az postgres flexible-server parameter set --resource-group <rg> --server-name <server> "
    "--name azure.extensions --value VECTOR   (then run this script again)")


class VectorStoreError(Exception):
    pass


def content_hash(c: PolicyChunk) -> str:
    return hashlib.sha256(c.text.encode("utf-8")).hexdigest()[:32]


def vector_literal(v: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def guard_query(question: str) -> Optional[str]:
    """The search question may hold customer text. Refused text is not embedded; the rest is masked.
    Switches to the C2 guard (app/features/c2_intake/guard.py) once that is on main."""
    if not check_injection(question, "chat").allowed:
        return None
    return redact(question)


class PgVectorStore:
    def __init__(self, dsn: str, dim: int, table: str = DEFAULT_TABLE, connect_timeout: int = 5) -> None:
        if not _IDENT.match(table):
            raise ValueError(f"bad table name {table!r}")
        import psycopg  # only needed when the vector index is on
        self._psycopg, self.dsn, self.dim, self.table = psycopg, dsn, dim, table
        self.connect_timeout = connect_timeout

    def _connect(self):
        return self._psycopg.connect(self.dsn, autocommit=True, connect_timeout=self.connect_timeout)

    # ---- set-up (build script only) ------------------------------------------------------
    def ensure_schema(self) -> None:
        with self._connect() as conn:
            try:
                conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            except self._psycopg.Error as e:
                raise VectorStoreError(f"{AZURE_EXTENSION_HINT}\n({type(e).__name__}: {e})") from e
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS {self.table} (
                    chunk_id text NOT NULL,
                    embedding_model text NOT NULL,
                    dim int NOT NULL,
                    content_hash text NOT NULL,
                    policy_id text NOT NULL,
                    doc_type text NOT NULL,
                    version text NOT NULL,
                    effective_from date NOT NULL,
                    effective_to date,
                    category text NOT NULL,
                    seller_type text NOT NULL,
                    region text NOT NULL,
                    topic text NOT NULL,
                    clause_id text NOT NULL,
                    precedence int NOT NULL,
                    text text NOT NULL,
                    metadata jsonb NOT NULL,
                    embedding vector({self.dim}) NOT NULL,
                    indexed_at timestamptz NOT NULL DEFAULT now(),
                    PRIMARY KEY (chunk_id, embedding_model, dim))""")
        self.check_dim()

    def check_dim(self) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT atttypmod FROM pg_attribute WHERE attrelid = %s::regclass AND attname = 'embedding'",
                (self.table,)).fetchone()
        if row and row[0] != self.dim:
            raise VectorStoreError(f"table {self.table} stores {row[0]}-dimension vectors but EMBEDDING_DIM is "
                                   f"{self.dim}; use another POLICY_VECTOR_TABLE or the same size")

    def drop(self) -> None:
        with self._connect() as conn:
            conn.execute(f"DROP TABLE IF EXISTS {self.table}")

    # ---- write ---------------------------------------------------------------------------
    def sync(self, chunks: Sequence[PolicyChunk], embedder: Embedder) -> dict[str, int]:
        """Store a vector for every chunk. Unchanged clauses (same text and model) are not re-embedded."""
        if embedder.dim != self.dim:
            raise VectorStoreError(f"embedder size {embedder.dim} does not match the store's {self.dim}")
        ids = [c.chunk_id for c in chunks]
        with self._connect() as conn:
            have = dict(conn.execute(
                f"SELECT chunk_id, content_hash FROM {self.table} "
                "WHERE embedding_model = %s AND dim = %s AND chunk_id = ANY(%s)",
                (embedder.model, self.dim, ids)).fetchall())
            todo = [c for c in chunks if have.get(c.chunk_id) != content_hash(c)]
            if todo:
                vecs = embedder.embed([c.text for c in todo])
                with conn.cursor() as cur:
                    cur.executemany(f"""
                        INSERT INTO {self.table} (chunk_id, embedding_model, dim, content_hash, policy_id,
                            doc_type, version, effective_from, effective_to, category, seller_type, region,
                            topic, clause_id, precedence, text, metadata, embedding)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)
                        ON CONFLICT (chunk_id, embedding_model, dim) DO UPDATE SET
                            content_hash = EXCLUDED.content_hash, text = EXCLUDED.text,
                            metadata = EXCLUDED.metadata, embedding = EXCLUDED.embedding, indexed_at = now()""",
                        [(c.chunk_id, embedder.model, self.dim, content_hash(c), c.doc_id, c.doc_type.value,
                          c.version, c.effective_from, c.effective_to, c.category, c.seller_type, c.region,
                          c.topic, c.clause_id, c.precedence, c.text, json.dumps(c.to_vector_metadata()),
                          vector_literal(v)) for c, v in zip(todo, vecs)])
        return {"embedded": len(todo), "unchanged": len(chunks) - len(todo)}

    # ---- read ----------------------------------------------------------------------------
    def similarity(self, query_vec: Sequence[float], chunk_ids: Sequence[str], model: str) -> dict[str, float]:
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT chunk_id, 1 - (embedding <=> %s::vector) FROM {self.table} "
                "WHERE embedding_model = %s AND dim = %s AND chunk_id = ANY(%s)",
                (vector_literal(query_vec), model, self.dim, list(chunk_ids))).fetchall()
        return {cid: float(s) for cid, s in rows}

    def count(self, model: Optional[str] = None) -> int:
        with self._connect() as conn:
            if model:
                return conn.execute(f"SELECT count(*) FROM {self.table} WHERE embedding_model = %s",
                                    (model,)).fetchone()[0]
            return conn.execute(f"SELECT count(*) FROM {self.table}").fetchone()[0]


@dataclass
class RankRun:
    """One search's ranking. `used` says which ranker produced the scores."""
    ranker: "VectorRanker"
    used: str = "bm25"
    fallback_reason: Optional[str] = None
    _bm25: BM25Ranker = field(default_factory=BM25Ranker)

    def score(self, query: str, chunks: Sequence[PolicyChunk]) -> list[float]:
        if not chunks:
            self.used = "pgvector"
            return []
        try:
            q = guard_query(query)
            if q is None:
                raise VectorStoreError("question refused by the injection check")
            vec = self.ranker.embedder.embed([q])[0]
            sims = self.ranker.store.similarity(vec, [c.chunk_id for c in chunks], self.ranker.embedder.model)
            missing = [c.chunk_id for c in chunks if c.chunk_id not in sims]
            if missing:
                raise VectorStoreError(f"{len(missing)} clause(s) have no vector; run the build script")
            self.used = "pgvector"
            return [sims[c.chunk_id] for c in chunks]
        except Exception as e:   # any failure: BM25 for the whole request, never mixed
            self.used, self.fallback_reason = "bm25", f"{type(e).__name__}: {e}"[:200]
            log.warning("pgvector ranking fell back to BM25: %s", type(e).__name__)
            return self._bm25.score(query, chunks)


class VectorRanker:
    name = "pgvector"

    def __init__(self, store: PgVectorStore, embedder: Embedder) -> None:
        self.store, self.embedder = store, embedder

    def run(self) -> RankRun:
        return RankRun(self)

    def score(self, query: str, chunks: Sequence[PolicyChunk]) -> list[float]:
        return self.run().score(query, chunks)

    def sync(self, chunks: Sequence[PolicyChunk]) -> dict[str, int]:
        return self.store.sync(chunks, self.embedder)


def ranker_from_env() -> Optional[VectorRanker]:
    """The pgvector ranker when POLICY_RANKER=pgvector, POLICY_VECTOR_URL and an embedder are set."""
    if os.environ.get("POLICY_RANKER", "").strip().lower() != "pgvector":
        return None
    dsn = os.environ.get("POLICY_VECTOR_URL", "").strip()
    embedder = embedder_from_env()
    if not dsn or embedder is None:
        log.warning("POLICY_RANKER=pgvector but POLICY_VECTOR_URL or the embedding key is missing; using BM25")
        return None
    store = PgVectorStore(dsn, embedder.dim, table=os.environ.get("POLICY_VECTOR_TABLE") or DEFAULT_TABLE)
    return VectorRanker(store, embedder)
