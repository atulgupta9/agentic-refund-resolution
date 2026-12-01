"""Policy chunk metadata schema (C5-01, schema v1.0).

Every chunk in the policy index carries this metadata so retrieval can filter
by the policy version in force on the order date, plus category, region and
seller type, before any semantic search runs.

Stdlib only, so it works with any vector store. "*" means the clause applies
to every value. Real values (from the provided policies):
category Fashion/Footwear/Electronics/Home/Beauty, seller_type
first_party/marketplace. Region (city tier) is not a filter: the regional
clause (REG-01) applies to every order and only adjusts the window.

The ORDER DATE selects the version. Every provided policy states this in its
GEN-01 clause, and all 1,800 returns in the ground truth agree.

Sale overlays SUPERSEDE, they do not outrank everything. An overlay in force
for an order removes the base clauses with the same `topic` (the return
window) for its category. Defect, condition and other clauses stay, which is
what the provided ground truth does (e.g. defect claims during Diwali still
cite RP-v3-DEF-01). Among overlays on the same topic, the highest precedence
wins.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from enum import Enum
from typing import Iterable, Optional

SCHEMA_VERSION = "1.0"
ANY = "*"
OPEN_ENDED = date(9999, 12, 31)  # stand-in for "still in force"


class DocType(str, Enum):
    RETURN_POLICY = "return_policy"
    WARRANTY = "warranty"
    CARE_GUIDE = "care_guide"
    SALE_OVERLAY = "sale_overlay"  # temporary sale rules; outrank base policy


# Overlays win over base policy when both are in force on the same date.
DEFAULT_PRECEDENCE = {DocType.SALE_OVERLAY: 10}

# Categories in the provided orders and policies (lower case for matching).
KNOWN_CATEGORIES = frozenset(
    {"fashion", "footwear", "electronics", "home", "beauty"})

# The topic an overlay replaces unless it says otherwise.
RETURN_WINDOW = "return_window"


@dataclass(frozen=True)
class PolicyChunk:
    chunk_id: str               # e.g. "return_policy:v2:4.1:0"
    doc_id: str                 # e.g. "return_policy"
    doc_type: DocType
    version: str                # e.g. "v2" or "sale_2026_11"
    effective_from: date        # inclusive
    effective_to: Optional[date]  # inclusive; None = still in force
    clause_id: str              # e.g. "4.1"; shown in citations
    section_title: str
    source_file: str
    text: str
    category: str = ANY
    region: str = ANY
    seller_type: str = ANY
    sale_event: Optional[str] = None
    precedence: int = 0
    topic: str = ""             # e.g. "return_window"; overlays supersede it
    return_window_days: Optional[int] = None  # structured rule, overlays

    def __post_init__(self) -> None:
        errors = []
        if not self.text.strip():
            errors.append("text is empty")
        if not self.clause_id.strip():
            errors.append("clause_id is empty (needed for citations)")
        if self.effective_to and self.effective_to < self.effective_from:
            errors.append("effective_to is before effective_from")
        if self.doc_type == DocType.SALE_OVERLAY:
            if not self.sale_event:
                errors.append("sale_overlay needs sale_event")
            if self.effective_to is None:
                errors.append("sale_overlay must have an end date")
            if not self.topic:  # overlays replace the window by default
                object.__setattr__(self, "topic", RETURN_WINDOW)
        if errors:
            raise ValueError(f"{self.chunk_id}: " + "; ".join(errors))

    # ---- filtering -----------------------------------------------------
    def is_effective_on(self, d: date) -> bool:
        return self.effective_from <= d <= (self.effective_to or OPEN_ENDED)

    def applies_to(self, category: str, region: str, seller_type: str) -> bool:
        def match(rule: str, value: str) -> bool:
            return rule == ANY or rule.lower() == value.lower()

        return (match(self.category, category)
                and match(self.region, region)
                and match(self.seller_type, seller_type))

    def to_vector_metadata(self) -> dict:
        """Flat metadata for the vector store. Dates become YYYYMMDD ints
        because many vector stores can only range-filter on numbers."""
        d = asdict(self)
        d["doc_type"] = self.doc_type.value
        d["effective_from"] = _as_int(self.effective_from)
        d["effective_to"] = _as_int(self.effective_to or OPEN_ENDED)
        d["sale_event"] = self.sale_event or ""
        d["return_window_days"] = self.return_window_days or 0
        d["schema_version"] = SCHEMA_VERSION
        d.pop("text")  # stored as the document body, not metadata
        return d


def _as_int(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def select_applicable(chunks: Iterable[PolicyChunk], order_date: date,
                      category: str, region: str,
                      seller_type: str) -> list[PolicyChunk]:
    """Chunks in force on order_date for this order, after sale overlays have
    superseded the base clauses on their topic. Highest precedence first.
    Use as the pre-filter before semantic ranking, and in tests."""
    hits = [c for c in chunks
            if c.is_effective_on(order_date)
            and c.applies_to(category, region, seller_type)]
    winners: dict[str, PolicyChunk] = {}
    for c in hits:
        if c.doc_type == DocType.SALE_OVERLAY:
            best = winners.get(c.topic)
            if best is None or (c.precedence, c.effective_from) > (
                    best.precedence, best.effective_from):
                winners[c.topic] = c
    if winners:
        hits = [c for c in hits
                if (c.doc_type == DocType.SALE_OVERLAY
                    and winners[c.topic] is c)
                or (c.doc_type == DocType.RETURN_POLICY
                    and c.topic not in winners)
                or c.doc_type not in (DocType.SALE_OVERLAY,
                                      DocType.RETURN_POLICY)]
    return sorted(hits, key=lambda c: -c.precedence)


def active_overlay(chunks: Iterable[PolicyChunk], order_date: date,
                   category: str, topic: str = RETURN_WINDOW
                   ) -> Optional[PolicyChunk]:
    """The sale overlay that governs `topic` for this order, if any."""
    for c in select_applicable(chunks, order_date, category, ANY, ANY):
        if c.doc_type == DocType.SALE_OVERLAY and c.topic == topic:
            return c
    return None


def find_version_overlaps(chunks: Iterable[PolicyChunk]) -> list[str]:
    """Ingest-time check: two base-policy versions of the same doc and scope
    must never both be in force on one day (readiness gap G3)."""
    spans: dict[tuple, dict[str, tuple[date, date]]] = {}
    for c in chunks:
        if c.doc_type == DocType.SALE_OVERLAY:
            continue  # overlays are meant to overlap
        key = (c.doc_id, c.category.lower(), c.region.lower(),
               c.seller_type.lower())
        spans.setdefault(key, {})[c.version] = (
            c.effective_from, c.effective_to or OPEN_ENDED)

    problems = []
    for key, versions in spans.items():
        items = sorted(versions.items(), key=lambda kv: kv[1][0])
        for (v1, (_, end1)), (v2, (start2, _)) in zip(items, items[1:]):
            if start2 <= end1:
                problems.append(f"{key}: {v1} and {v2} overlap from {start2}")
    return problems
