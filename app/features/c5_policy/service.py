"""C5 policy service: the live policy index, overlay ingest and activation.

Startup loads the base documents (return policy v1, v2, v3, warranty terms, care
guides) from `data_policies_synthetic/policies/`, plus the overlays in
STARTUP_OVERLAYS (Diwali 2026, because past orders were placed in its window).
Other overlay PDFs in that folder, including the ELEC-30D curveball example
and the BAD example, are never loaded at startup. They come in through:

1. `ingest(file)`: parse the PDF and validate it. An invalid file is rejected
   with every reason (C5-02); a valid one is staged, not live.
2. `activate(overlay_ids)`: make exactly this set of staged overlays live.
   The C5 index reloads first. Only if that succeeds does D1 get the same
   overlays through `set_active_policy()`, so the clause C5 quotes and the
   decision D1 makes always come from one policy set (C5-04). An empty list
   rolls every overlay back. No restart, no redeploy.

The PDFs are parsed into a per-process runtime folder; the provided data
folder is never modified.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import shutil
import tempfile
import threading
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

from app.features.c5_policy.index import PolicyIndex, chunk_from_dict
from app.features.c5_policy.pdf_ingest import parse_pdf
from app.features.c5_policy.retrieval import citation_for
from app.features.c5_policy.vector_store import VectorRanker, ranker_from_env
from app.features.c5_policy.schema import (
    RETURN_WINDOW,
    DocType,
    PolicyChunk,
    active_overlay,
    select_applicable,
)
from app.features.d1_eligibility.active import get_active_policy, set_active_policy
from app.features.d1_eligibility.policy_rules import Overlay

log = logging.getLogger(__name__)

POLICY_ROOT = Path(__file__).resolve().parents[3] / "data_policies_synthetic" / "policies"
STARTUP_OVERLAYS = ("DIWALI-2026-FASHION",)


class PolicyRejected(Exception):
    """A policy file failed validation. Every reason is listed; nothing went live."""

    def __init__(self, errors: list[str], overlay_id: Optional[str] = None):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.overlay_id = overlay_id


class UnknownOverlay(Exception):
    def __init__(self, overlay_ids: list[str]):
        super().__init__(f"not ingested: {', '.join(overlay_ids)}")
        self.overlay_ids = overlay_ids


def _write(chunks: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")


def _validate(chunks: list[dict], source: str) -> list[str]:
    errors = []
    for c in chunks:
        try:
            chunk_from_dict(c, source)
        except (ValueError, TypeError, KeyError) as e:
            errors.append(str(e))
    return errors


def to_d1_overlay(chunks: list[dict]) -> Overlay:
    """One D1 Overlay from an overlay's per-category chunks. Its text is the
    overlay's Name line, word for word from the PDF, so a quote of it passes
    the grounding check."""
    c0 = chunks[0]
    return Overlay(
        overlay_id=c0["version"],
        categories=frozenset(c["category"] for c in chunks),
        order_from=date.fromisoformat(c0["effective_from"]),
        order_to=date.fromisoformat(c0["effective_to"]),
        window_days=c0["return_window_days"],
        precedence=c0["precedence"],
        text=c0["section_title"],
    )


def clause_json(c: PolicyChunk, score: Optional[float] = None) -> dict[str, Any]:
    out = {
        "citation": citation_for(c),
        "clause_id": c.clause_id,
        "doc_id": c.doc_id,
        "version": c.version,
        "section_title": c.section_title,
        "text": c.text,
        "source_file": c.source_file,
    }
    if score is not None:
        out["score"] = round(score, 3)
    return out


class PolicyService:
    def __init__(
        self,
        pdf_root: Path = POLICY_ROOT,
        runtime_dir: Optional[Path] = None,
        startup_overlays: Iterable[str] = STARTUP_OVERLAYS,
        ranker: Optional[VectorRanker] = None,
    ):
        self.ranker = ranker  # None: BM25 (the default). See vector_store.py for pgvector.
        self.last_sync: Optional[dict[str, Any]] = None
        self.pdf_root = Path(pdf_root).resolve()
        self.runtime = Path(runtime_dir or tempfile.mkdtemp(prefix="c5_policies_"))
        self._lock = threading.Lock()
        self.staged: dict[str, list[dict]] = {}

        for pdf in sorted(self.pdf_root.rglob("*.pdf")):
            rel = pdf.relative_to(self.pdf_root).as_posix()
            if rel.startswith("overlays/"):
                continue
            _write(parse_pdf(pdf, rel), self.runtime / Path(rel).with_suffix(".json"))
        wanted = set(startup_overlays)
        for pdf in sorted((self.pdf_root / "overlays").glob("*.pdf")):
            rel = pdf.relative_to(self.pdf_root).as_posix()
            chunks = parse_pdf(pdf, rel)
            oid = chunks[0]["version"]
            if oid in wanted:
                errors = _validate(chunks, rel)
                if errors:
                    raise PolicyRejected(errors, oid)
                self.staged[oid] = chunks
        missing = wanted - set(self.staged)
        if missing:
            raise UnknownOverlay(sorted(missing))
        self._write_overlays(sorted(wanted))
        self.index = PolicyIndex(self.runtime)
        self.live: list[str] = sorted(wanted)

    # ---- admin ---------------------------------------------------------------------------
    def ingest(self, file: str) -> dict[str, Any]:
        path = (self.pdf_root / file).resolve()
        if self.pdf_root not in path.parents or path.suffix.lower() != ".pdf" or not path.is_file():
            raise PolicyRejected([f"{file}: not a PDF under the policy folder"])
        rel = path.relative_to(self.pdf_root).as_posix()
        chunks = parse_pdf(path, rel)
        if chunks[0]["doc_type"] != DocType.SALE_OVERLAY.value:
            raise PolicyRejected(
                [f"{rel}: only sale overlays are ingested at runtime; base versions load at startup"]
            )
        oid = chunks[0]["version"]
        errors = _validate(chunks, rel)
        if errors:
            raise PolicyRejected(errors, oid)
        with self._lock:
            self.staged[oid] = chunks
        c0 = chunks[0]
        return {
            "status": "staged",
            "overlay_id": oid,
            "live": oid in self.live,
            "categories": sorted(c["category"] for c in chunks),
            "orders_placed_from": c0["effective_from"],
            "orders_placed_to": c0["effective_to"],
            "return_window_days": c0["return_window_days"],
            "precedence": c0["precedence"],
            "source_file": rel,
        }

    def activate(self, overlay_ids: list[str]) -> dict[str, Any]:
        ids = sorted(set(overlay_ids))
        unknown = [o for o in ids if o not in self.staged]
        if unknown:
            raise UnknownOverlay(unknown)
        with self._lock:
            previous = list(self.live)
            self._write_overlays(ids)
            result = self.index.reload()
            if not result.ok:  # keep serving the previous set, in C5 and D1
                self._write_overlays(previous)
                self.index.reload()
                raise PolicyRejected(result.errors)
            self.live = ids
            set_active_policy(
                dataclasses.replace(
                    get_active_policy(),
                    overlays=tuple(to_d1_overlay(self.staged[o]) for o in ids),
                )
            )
        self._sync_vectors()
        return self.active()

    def _sync_vectors(self) -> None:
        """Best effort, after the swap: a failure never undoes an activation. Searches whose
        clauses lack a vector fall back to BM25 until the next sync."""
        if self.ranker is None:
            return
        try:
            self.last_sync = {"ok": True, **self.ranker.sync(self.index.snapshot.chunks)}
        except Exception as e:
            log.warning("policy vector sync failed: %s", type(e).__name__)
            self.last_sync = {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}

    def _write_overlays(self, ids: list[str]) -> None:
        folder = self.runtime / "overlays"
        if folder.exists():
            shutil.rmtree(folder)
        for oid in ids:
            _write(self.staged[oid], folder / f"sale_overlay_{oid}.json")

    # ---- read ----------------------------------------------------------------------------
    def active(self) -> dict[str, Any]:
        snap = self.index.snapshot
        versions = {}
        for c in snap.chunks:
            if c.doc_type == DocType.RETURN_POLICY:
                versions[c.version] = {
                    "version": c.version,
                    "effective_from": c.effective_from.isoformat(),
                    "effective_to": c.effective_to.isoformat() if c.effective_to else None,
                }
        d1_ids = sorted(o.overlay_id for o in get_active_policy().overlays)
        return {
            "snapshot_id": snap.snapshot_id,
            "loaded_at": snap.loaded_at.isoformat(),
            "clause_count": len(snap.chunks),
            "return_policy_versions": [versions[v] for v in sorted(versions)],
            "live_overlays": list(self.live),
            "staged_overlays": sorted(self.staged),
            "d1_overlays": d1_ids,
            "in_sync_with_d1": d1_ids == self.live,
            "ranker": ({"name": "pgvector", "embedding_model": self.ranker.embedder.model,
                        "dim": self.ranker.embedder.dim, "last_sync": self.last_sync}
                       if self.ranker else {"name": "bm25"}),
        }

    def search(
        self,
        order: dict[str, Any],
        question: str = "",
        k: int = 3,
        clause_id: Optional[str] = None,
        order_date: Optional[date] = None,
    ) -> dict[str, Any]:
        """Clauses in force for this order. `order` is the OMS order (order_date, category,
        seller_type, city_tier). `order_date` overrides the order's date for curveball tests."""
        snap = self.index.snapshot  # one consistent snapshot for the whole request
        d = order_date or date.fromisoformat(order["order_date"])
        args = (d, order["category"], order["city_tier"], order["seller_type"])
        cands = select_applicable(snap.chunks, *args)
        rp = sorted({c.version for c in cands if c.doc_type == DocType.RETURN_POLICY})
        ov = active_overlay(snap.chunks, d, order["category"])
        window = ov or next(
            (c for c in cands if c.doc_type == DocType.RETURN_POLICY and c.topic == RETURN_WINDOW),
            None,
        )
        out: dict[str, Any] = {
            "order_id": order.get("order_id"),
            "order_date": d.isoformat(),
            "category": order["category"],
            "seller_type": order["seller_type"],
            "city_tier": order["city_tier"],
            "policy_version": rp[0] if len(rp) == 1 else None,
            "snapshot_id": snap.snapshot_id,
            "overlay_id": ov.version if ov else None,
            "window_clause": clause_json(window) if window else None,
        }
        run = self.ranker.run() if self.ranker else None
        out["clauses"] = [clause_json(h.chunk, h.score)
                          for h in snap.retrieve(question or "return", *args, k=k, ranker=run)]
        out["ranker"] = run.used if run else "bm25"
        if run and run.fallback_reason:
            out["ranker_fallback"] = run.fallback_reason
        if clause_id:
            hit = snap.clause(clause_id, *args)
            out["requested_clause"] = clause_json(hit.chunk) if hit else None
            # The decision cites a clause this policy set does not have in force: route to a human.
            out["conflict"] = hit is None
        return out


@lru_cache(maxsize=1)
def get_policy_service() -> PolicyService:
    return PolicyService(ranker=ranker_from_env())
