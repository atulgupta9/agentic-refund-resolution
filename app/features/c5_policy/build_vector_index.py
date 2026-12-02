"""Build the C5 pgvector policy index (C5-01). Run once per database, and again after policy changes.

    set -a; . ./.env; set +a
    python -m app.features.c5_policy.build_vector_index            # the startup set (base + Diwali)
    python -m app.features.c5_policy.build_vector_index --all      # also every valid sale overlay PDF

Needs POLICY_VECTOR_URL and an embedding key (OPENAI_API_KEY, or the AZURE_OPENAI_* settings).
Local: POLICY_VECTOR_URL=postgresql://refund:refund_dev@localhost:5432/refunds (infra/docker-compose.yml).
Azure: the flexible server's URL with ?sslmode=require. See docs/G2_Retail_C5_VectorIndex.md.
Clauses whose text and model have not changed are not embedded again.
"""

from __future__ import annotations

import argparse
import os
import sys

from app.features.c5_policy.embeddings import embedder_from_env
from app.features.c5_policy.index import chunk_from_dict
from app.features.c5_policy.pdf_ingest import parse_pdf
from app.features.c5_policy.service import PolicyService
from app.features.c5_policy.vector_store import (DEFAULT_TABLE, PgVectorStore, VectorRanker,
                                                 VectorStoreError)


def overlay_chunks(svc: PolicyService) -> list:
    """Every sale overlay PDF that passes validation (the BAD example is skipped, as ingest would)."""
    out = []
    for pdf in sorted((svc.pdf_root / "overlays").glob("*.pdf")):
        rel = pdf.relative_to(svc.pdf_root).as_posix()
        try:
            svc.ingest(rel)
        except Exception as e:
            print(f"  skipped {rel}: {type(e).__name__}")
            continue
        out += [chunk_from_dict(d, rel) for d in parse_pdf(pdf, rel)]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="also embed every valid sale overlay PDF")
    args = ap.parse_args(argv)
    dsn = os.environ.get("POLICY_VECTOR_URL", "").strip()
    embedder = embedder_from_env()
    if not dsn or embedder is None:
        print("Set POLICY_VECTOR_URL and OPENAI_API_KEY (or AZURE_OPENAI_*). Run: set -a; . ./.env; set +a",
              file=sys.stderr)
        return 2
    store = PgVectorStore(dsn, embedder.dim, table=os.environ.get("POLICY_VECTOR_TABLE") or DEFAULT_TABLE)
    try:
        store.ensure_schema()
    except VectorStoreError as e:
        print(e, file=sys.stderr)
        return 1
    svc = PolicyService()
    chunks = list(svc.index.snapshot.chunks)
    if args.all:
        seen = {c.chunk_id for c in chunks}
        chunks += [c for c in overlay_chunks(svc) if c.chunk_id not in seen]
    result = store.sync(chunks, embedder)
    versions = sorted({c.version for c in chunks})
    print(f"{store.table}: {len(chunks)} clauses ({', '.join(versions)}) with {embedder.model} "
          f"({embedder.dim} dims): {result['embedded']} embedded, {result['unchanged']} unchanged; "
          f"{store.count(embedder.model)} rows for this model")
    svc.ranker = VectorRanker(store, embedder)
    order = {"order_id": "SMOKE", "order_date": "2026-11-20", "category": "Electronics",
             "seller_type": "first_party", "city_tier": "Tier1"}
    r = svc.search(order, "my phone arrived broken and does not switch on", k=1)
    print(f"smoke search: ranker {r['ranker']}, top clause {r['clauses'][0]['clause_id']}"
          + (f" (fallback: {r['ranker_fallback']})" if r.get("ranker_fallback") else ""))
    return 0 if r["ranker"] == "pgvector" else 1


if __name__ == "__main__":
    raise SystemExit(main())
