"""Version-aware policy retrieval (C5-03).

Two stages:
1. Hard pre-filter with `select_applicable`: only chunks in force on the
   ORDER DATE and matching category/region/seller type survive.
2. Rank the survivors by meaning with a pluggable ranker.

Sale overlays are applied in stage 1: an overlay in force removes the base
return-window clause it replaces, so the customer can never be quoted the
superseded window. Stage 2 then sorts by (score desc, precedence desc), so a
defect question during a sale still gets the defect clause first.

Retrieval explains decisions; it never decides eligibility (D1's rules
engine does). An empty result means "no clause covers this order": the
caller must flag it or route to a human (readiness gap G6).

The default ranker is a small stdlib BM25 so this works before the vector
store / embedding model is chosen. Swap it for an embedding ranker later by
passing any object with the `Ranker` signature.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Protocol, Sequence

from app.features.c5_policy.schema import PolicyChunk, select_applicable

_TOKEN = re.compile(r"\w+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


class Ranker(Protocol):
    def score(self, query: str, chunks: Sequence[PolicyChunk]) -> list[float]:
        """One relevance score per chunk, same order; higher is better."""
        ...


class BM25Ranker:
    """BM25 over the (already filtered) candidate set. Stdlib only."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b

    def score(self, query: str, chunks: Sequence[PolicyChunk]) -> list[float]:
        if not chunks:
            return []
        docs = [tokenize(f"{c.section_title} {c.text}") for c in chunks]
        n = len(docs)
        avg_len = sum(len(d) for d in docs) / n or 1.0
        df = Counter(t for d in docs for t in set(d))
        q_terms = set(tokenize(query))
        scores = []
        for d in docs:
            tf = Counter(d)
            s = 0.0
            for t in q_terms:
                if t not in tf:
                    continue
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                norm = tf[t] + self.k1 * (1 - self.b + self.b * len(d) / avg_len)
                s += idf * tf[t] * (self.k1 + 1) / norm
            scores.append(s)
        return scores


def citation_for(chunk: PolicyChunk) -> str:
    """Citation marker in the format the policy_quote prompt uses."""
    return f"[{chunk.doc_id} {chunk.version} §{chunk.clause_id}]"


@dataclass(frozen=True)
class RetrievalHit:
    chunk: PolicyChunk
    score: float

    @property
    def citation(self) -> str:
        return citation_for(self.chunk)

    def as_prompt_clause(self) -> dict:
        """Shape expected by prompts/policy_quote/v1.yaml `clauses` input."""
        c = self.chunk
        return {"chunk_id": c.chunk_id, "doc_id": c.doc_id,
                "version": c.version, "clause_id": c.clause_id,
                "text": c.text}


def retrieve(chunks: Iterable[PolicyChunk], query: str, order_date: date,
             category: str, region: str, seller_type: str, k: int = 3,
             ranker: Ranker | None = None) -> list[RetrievalHit]:
    """Top-k clauses in force on `order_date` for this order."""
    candidates = select_applicable(chunks, order_date, category, region,
                                   seller_type)
    scores = (ranker or BM25Ranker()).score(query, candidates)
    ranked = sorted(zip(candidates, scores),
                    key=lambda cs: (-cs[1], -cs[0].precedence))
    return [RetrievalHit(c, s) for c, s in ranked[:k]]
