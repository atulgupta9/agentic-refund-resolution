"""C5-01: top-1 policy clause for customer-style questions, pgvector (real embeddings) vs BM25.

The version filter is the same for both; only the ranking of the clauses in force differs.
Questions are written in customer words, mostly avoiding the policy's own wording, in English
and Hinglish. `ok` lists the clauses a correct answer may cite.

    set -a; . ./.env; set +a
    POLICY_VECTOR_URL=postgresql://refund:refund_dev@localhost:5432/refunds POLICY_RANKER=pgvector \
        python -m eval.policy_search.compare_rankers

Run the build script first (python -m app.features.c5_policy.build_vector_index).
Writes eval/policy_search/results/{metrics.json, results.jsonl, report.md}.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.features.c5_policy.service import PolicyService
from app.features.c5_policy.vector_store import ranker_from_env

OUT = Path(__file__).resolve().parent / "results"


def o(category: str, seller: str = "first_party", tier: str = "Tier1", d: str = "2026-11-20") -> dict:
    return {"order_id": "EVAL", "order_date": d, "category": category, "seller_type": seller, "city_tier": tier}


CASES = [
    ("Electronics", "my phone screen came cracked in the box", {"RP-v3-DEF-01"}),
    ("Electronics", "the laptop dies after a few months, can you fix it", {"WT-01"}),
    ("Electronics", "I dropped it in water, will you repair it free", {"WT-02"}),
    ("Electronics", "how long after it arrives can I send it back", {"RP-v3-WIN-ELEC-FP", "RP-v3-GEN-01"}),
    ("Electronics", "can I get my money back on my card instead of a voucher", {"RP-v3-REF-01"}),
    ("Fashion", "I wore the shirt once, can I still give it back", {"RP-v3-CON-01"}),
    ("Fashion", "I live in a small town, do I get extra days", {"RP-v3-REG-01"}),
    ("Fashion", "the parcel came empty", {"RP-v3-DEF-01"}),
    ("Fashion", "they sent me a different shirt from what I bought", {"RP-v3-DEF-01"}),
    ("Fashion", "kapda pehen liya ek baar, wapas ho jayega?", {"RP-v3-CON-01"}),
    ("Beauty", "I opened the cream and tried it, can I return it", {"RP-v3-BEA-01", "RP-v3-CON-01"}),
    ("Beauty", "the lotion gave me a rash", {"CG-BEAU-01", "RP-v3-DEF-01"}),
    ("Beauty", "does make-up have any guarantee", {"WT-03"}),
    ("Home", "I have sent back lots of things this quarter, is that a problem", {"RP-v3-SER-01"}),
    ("Home", "which rules apply, the ones from when I ordered or today", {"RP-v3-GEN-01"}),
]


def main() -> int:
    ranker = ranker_from_env()
    if ranker is None:
        print("Set POLICY_RANKER=pgvector, POLICY_VECTOR_URL and OPENAI_API_KEY", file=sys.stderr)
        return 2
    vec, bm25 = PolicyService(ranker=ranker), PolicyService()
    rows = []
    for category, q, ok in CASES:
        rv, rb = vec.search(o(category), q, k=1), bm25.search(o(category), q, k=1)
        if rv["ranker"] != "pgvector":
            print(f"pgvector did not run: {rv.get('ranker_fallback')}", file=sys.stderr)
            return 1
        tv, tb = rv["clauses"][0]["clause_id"], rb["clauses"][0]["clause_id"]
        rows.append({"category": category, "question": q, "ok": sorted(ok),
                     "pgvector": tv, "pgvector_ok": tv in ok, "bm25": tb, "bm25_ok": tb in ok})
    n = len(rows)
    m = {"n": n, "pgvector_top1": sum(r["pgvector_ok"] for r in rows), "bm25_top1": sum(r["bm25_ok"] for r in rows),
         "embedding_model": ranker.embedder.model, "dim": ranker.embedder.dim}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "metrics.json").write_text(json.dumps(m, indent=2) + "\n")
    (OUT / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    lines = [f"# C5-01 policy search: pgvector vs BM25", "",
             f"Embeddings `{m['embedding_model']}` ({m['dim']} dims). Same version filter for both; top-1 clause.", "",
             f"**pgvector {m['pgvector_top1']}/{n}, BM25 {m['bm25_top1']}/{n}.** Hand-written questions, so this is "
             "a small spot check, not a benchmark.", "",
             "| Category | Question | Correct | pgvector | BM25 |", "|---|---|---|---|---|"]
    lines += [f"| {r['category']} | {r['question']} | {', '.join(r['ok'])} | "
              f"{'✅' if r['pgvector_ok'] else '❌'} {r['pgvector']} | {'✅' if r['bm25_ok'] else '❌'} {r['bm25']} |"
              for r in rows]
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print(f"pgvector {m['pgvector_top1']}/{n}, BM25 {m['bm25_top1']}/{n} -> {OUT / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
