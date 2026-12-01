"""Return-policy rule tables for D1, written from the policy PDFs (plan §11.10, task D1-02).

Source: data_policies_synthetic/policies/return_policy_v1.pdf, v2, v3, the DIWALI-2026-FASHION
overlay and warranty_terms.pdf. Each window cites its clause id. The policy version is chosen by
the ORDER date (RP-vN-GEN-01), and the window runs from the delivery date.

This module is data only. `evaluate.py` holds the logic. A different `PolicySet` can be passed to
`evaluate()` to change the rules without redeploying (curveball hot-swap, C5).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

# Category -> clause code used in clause ids (RP-v3-WIN-FASH-FP).
CATEGORY_CODE: dict[str, str] = {
    "Fashion": "FASH",
    "Footwear": "FOOT",
    "Electronics": "ELEC",
    "Home": "HOME",
    "Beauty": "BEAU",
}

# Reasons that make an item a "defective, damaged or wrong" return (RP-vN-DEF-01).
DEFECT_REASONS = frozenset({"defective_damaged", "wrong_item", "item_missing"})
# A declared condition that also counts as damaged in transit (data: wrong_item + damaged_in_transit).
DEFECT_CONDITIONS = frozenset({"damaged_in_transit"})

WARRANTY_CLAUSE = "WT-01"
WARRANTY_DAYS = 365  # WT-01: 12 months from delivery, Electronics only.
WARRANTY_TEXT = (
    "Electronics carry a 12-month warranty from the delivery date against manufacturing defects. "
    "A defect reported after the return window but inside the warranty is handled by warranty "
    "service, not as a return."
)

NOT_RETURNABLE = 0  # Beauty marketplace: "not returnable, except as set out in DEF-01".


@dataclass(frozen=True)
class Overlay:
    """A sale overlay. It outranks the base policy for orders placed inside its date window."""

    overlay_id: str
    categories: frozenset[str]
    order_from: date
    order_to: date
    window_days: int
    precedence: int
    text: str


@dataclass(frozen=True)
class PolicyVersion:
    version: str
    effective_from: date  # orders placed from this date
    effective_to: Optional[date]  # None means open-ended
    # (category, seller) -> days. seller is "FP" (first party) or "MP" (marketplace).
    windows: dict[tuple[str, str], int]
    # Days added by delivery city tier, for category clauses only. Never applied to DEF-01.
    region_extension: dict[str, int]
    defect_days: int
    # Verbatim sentence per clause kind, quoted back to the customer and the supervisor.
    texts: dict[str, str]
    ser_applies: bool  # RP-vN-SER-01 (5+ returns in 90 days goes to a human) exists in this version.

    def covers(self, order_date: date) -> bool:
        if order_date < self.effective_from:
            return False
        return self.effective_to is None or order_date <= self.effective_to


@dataclass(frozen=True)
class PolicySet:
    """Everything evaluate() needs. Swap this object to hot-swap policy (curveball)."""

    versions: tuple[PolicyVersion, ...]
    overlays: tuple[Overlay, ...] = field(default_factory=tuple)

    def for_order_date(self, order_date: date) -> PolicyVersion:
        for v in self.versions:
            if v.covers(order_date):
                return v
        raise ValueError(f"no policy version covers order date {order_date.isoformat()}")


def _windows(fash, foot, elec, home, beau):
    """Each argument is (first_party_days, marketplace_days)."""
    out: dict[tuple[str, str], int] = {}
    for cat, (fp, mp) in {
        "Fashion": fash,
        "Footwear": foot,
        "Electronics": elec,
        "Home": home,
        "Beauty": beau,
    }.items():
        out[(cat, "FP")] = fp
        out[(cat, "MP")] = mp
    return out


_TIER = {"Tier1": 0, "Tier2": 2, "Tier3": 3}


def _texts(v: str, defect_days: int) -> dict[str, str]:
    return {
        "DEF": (
            f"An item that is defective, damaged in transit, missing from the parcel or not the item "
            f"ordered may be returned within {defect_days} days of delivery, in every category and for "
            f"every seller type. Photo evidence is requested."
        ),
        "CON": (
            "Items that have been worn, washed or used are not accepted for return unless "
            f"RP-{v}-DEF-01 applies. Tags should be intact for Fashion and Footwear."
        ),
        "BEA": f"Opened or used Beauty items are not accepted unless RP-{v}-DEF-01 applies.",
    }


V1 = PolicyVersion(
    version="v1",
    effective_from=date(2025, 1, 1),
    effective_to=date(2025, 12, 31),
    windows=_windows((15, 7), (15, 7), (7, 7), (10, 7), (7, NOT_RETURNABLE)),
    region_extension={"Tier1": 0, "Tier2": 0, "Tier3": 0},  # RP-v1-REG-01: no regional adjustment
    defect_days=10,
    texts=_texts("v1", 10),
    ser_applies=False,  # v1 has no repeat-returns clause
)

V2 = PolicyVersion(
    version="v2",
    effective_from=date(2026, 1, 1),
    effective_to=date(2026, 6, 30),
    windows=_windows((30, 10), (30, 10), (10, 7), (15, 10), (7, NOT_RETURNABLE)),
    region_extension=dict(_TIER),  # RP-v2-REG-01: Tier2 +2, Tier3 +3
    defect_days=20,
    texts=_texts("v2", 20),
    ser_applies=True,
)

V3 = PolicyVersion(
    version="v3",
    effective_from=date(2026, 7, 1),
    effective_to=None,
    windows=_windows((30, 15), (30, 15), (7, 7), (15, 10), (7, NOT_RETURNABLE)),
    region_extension=dict(_TIER),  # RP-v3-REG-01: Tier2 +2, Tier3 +3
    defect_days=30,
    texts=_texts("v3", 30),
    ser_applies=True,
)

DIWALI_2026_FASHION = Overlay(
    overlay_id="DIWALI-2026-FASHION",
    categories=frozenset({"Fashion", "Footwear"}),
    order_from=date(2026, 10, 20),
    order_to=date(2026, 10, 26),
    window_days=45,
    precedence=100,
    text="Diwali Fest 2026: Fashion and Footwear orders placed 20 to 26 Oct 2026 may be returned "
    "within 45 days of delivery.",
)

DEFAULT_POLICY_SET = PolicySet(versions=(V1, V2, V3), overlays=(DIWALI_2026_FASHION,))


def window_text(version: str, category: str, seller: str, days: int) -> str:
    """The quoted sentence for a category window clause, as the PDFs word it."""
    who = "CartNova" if seller == "FP" else "marketplace sellers"
    if days == NOT_RETURNABLE:
        return (
            f"{category} items sold by {who} are not returnable, except as set out in "
            f"RP-{version}-DEF-01."
        )
    return f"{category} items sold by {who} may be returned within {days} days of delivery."
