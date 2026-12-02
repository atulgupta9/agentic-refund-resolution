"""C5 knowledge step in the case graph: evaluate (D1) -> knowledge (C5) -> risk.

D1 decides eligibility and names the clause it relied on. This step does not
decide anything. It looks that clause up in the live C5 policy set, for this
order (order date, category, city tier, seller type), and puts the policy's own
wording and citation on the case. What the customer and the supervisor see is
then quoted word for word from the policy PDF, with the policy set that
produced it.

If the clause D1 cited is not in force in the C5 policy set for this order, the
quote and the decision disagree (for example, a sale overlay was given to D1
but never activated through C5). The case is flagged as a policy conflict and
goes to a person; it is never auto-decided on a clause the policy does not
back.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from app.features.c5_policy.schema import DocType
from app.features.c5_policy.service import PolicyService
from app.shared.case import Case


@dataclass(frozen=True)
class PolicyBasis:
    clause_id: str
    citation: Optional[str]  # None when the clause is not in force (conflict)
    quote: Optional[str]  # verbatim from the policy PDF
    version: Optional[str]
    policy_set: str  # C5 snapshot id, for the audit trail

    @property
    def conflict(self) -> bool:
        return self.citation is None


def quote_for(chunk) -> str:
    """The sentence to show. For an overlay, its Name line (the rest is a table)."""
    if chunk.doc_type == DocType.SALE_OVERLAY and chunk.section_title in chunk.text:
        return chunk.section_title
    return chunk.text


def policy_basis(case: Case, order: dict[str, Any], svc: PolicyService) -> PolicyBasis:
    """Fetch the clause D1 cited, if it is in force for this order. Pure lookup, no LLM."""
    assert case.eligibility and case.eligibility.clause
    snap = svc.index.snapshot  # one consistent policy set for the whole lookup
    clause_id = case.eligibility.clause
    hit = snap.clause(
        clause_id,
        date.fromisoformat(order["order_date"]),
        order["category"],
        order["city_tier"],
        order["seller_type"],
    )
    if hit is None:
        return PolicyBasis(clause_id, None, None, None, snap.snapshot_id)
    return PolicyBasis(clause_id, hit.citation, quote_for(hit.chunk), hit.chunk.version, snap.snapshot_id)


def apply_basis(case: Case, basis: PolicyBasis) -> None:
    """Write the verbatim quote and citation onto the case's eligibility."""
    assert case.eligibility
    case.eligibility.policy_set = basis.policy_set
    if not basis.conflict:
        case.eligibility.citation = basis.citation
        case.eligibility.text = basis.quote
