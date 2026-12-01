"""D1 eligibility: a pure function from order facts to a decision. No LLM, no I/O, no clock.

The decision order is fixed (plan §6, D1):
1. Policy version is chosen by the order date. A sale overlay outranks it inside its date window.
2. A defect-type return (defective, wrong item, missing item, damaged in transit) uses the DEF-01
   window. Category and condition rules do not apply to it.
3. Otherwise a worn or used item (or an opened Beauty item) is refused on condition.
4. Otherwise the category window applies, plus the regional extension for Tier 2 and Tier 3.
5. Past the window, an Electronics defect inside the 12-month warranty goes to warranty service.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Optional

from app.features.d1_eligibility.policy_rules import (
    CATEGORY_CODE,
    DEFAULT_POLICY_SET,
    DEFECT_CONDITIONS,
    DEFECT_REASONS,
    NOT_RETURNABLE,
    WARRANTY_CLAUSE,
    WARRANTY_DAYS,
    WARRANTY_TEXT,
    PolicySet,
    window_text,
)
from app.shared.case import Eligibility

EligibilityCode = Literal["eligible", "not_eligible_window", "not_eligible_condition", "warranty_route"]

SELLER_CODE = {"first_party": "FP", "marketplace": "MP"}


@dataclass(frozen=True)
class EvalInput:
    order_date: date  # selects the policy version
    delivery_date: date  # the window runs from here
    request_date: date
    category: str  # Fashion, Footwear, Electronics, Home, Beauty
    seller_type: str  # first_party or marketplace
    city_tier: str  # Tier1, Tier2, Tier3
    reason: str  # typed reason code, for example defective_damaged
    condition: str  # declared condition, for example tags_intact, used_worn


@dataclass(frozen=True)
class EligibilityDecision:
    code: EligibilityCode
    clause: str
    policy_version: str
    window_days: int
    days_since_delivery: int
    closes_on: date
    text: str
    overlay_id: Optional[str] = None

    @property
    def eligible(self) -> bool:
        return self.code == "eligible"

    def to_case_eligibility(self) -> Eligibility:
        """Map to the shared case model. Warranty is `no` there, with clause WT-01."""
        return Eligibility(
            result="yes" if self.eligible else "no",
            clause=self.clause,
            policy_version=self.policy_version,
            window_days=self.window_days,
            days_since_delivery=self.days_since_delivery,
            closes_on=self.closes_on,
            text=self.text,
        )


def is_defect(reason: str, condition: str) -> bool:
    return reason in DEFECT_REASONS or condition in DEFECT_CONDITIONS


def evaluate(inp: EvalInput, policy: PolicySet = DEFAULT_POLICY_SET) -> EligibilityDecision:
    version = policy.for_order_date(inp.order_date)
    v = version.version
    cat_code = CATEGORY_CODE[inp.category]
    seller = SELLER_CODE[inp.seller_type]
    days = (inp.request_date - inp.delivery_date).days
    defect = is_defect(inp.reason, inp.condition)

    base = version.windows[(inp.category, seller)]
    extension = version.region_extension.get(inp.city_tier, 0) if base != NOT_RETURNABLE else 0

    overlay = None
    if not defect:
        hits = [
            o
            for o in policy.overlays
            if inp.category in o.categories and o.order_from <= inp.order_date <= o.order_to
        ]
        if hits:
            overlay = max(hits, key=lambda o: o.precedence)

    if defect:
        window, clause, text = version.defect_days, f"RP-{v}-DEF-01", version.texts["DEF"]
    elif overlay is not None:
        window, clause, text = overlay.window_days, f"OV-{overlay.overlay_id}", overlay.text
    else:
        window = base + extension
        clause = f"RP-{v}-WIN-{cat_code}-{seller}"
        text = window_text(v, inp.category, seller, base)

    closes_on = inp.delivery_date + timedelta(days=window)

    def make(code: EligibilityCode, clause_: str, text_: str) -> EligibilityDecision:
        return EligibilityDecision(
            code=code,
            clause=clause_,
            policy_version=v,
            window_days=window,
            days_since_delivery=days,
            closes_on=closes_on,
            text=text_,
            overlay_id=overlay.overlay_id if overlay else None,
        )

    if not defect:
        if inp.category == "Beauty" and inp.condition in ("opened", "used_worn"):
            return make("not_eligible_condition", f"RP-{v}-BEA-01", version.texts["BEA"])
        if inp.condition == "used_worn":
            return make("not_eligible_condition", f"RP-{v}-CON-01", version.texts["CON"])

    not_returnable = base == NOT_RETURNABLE and not defect and overlay is None
    if not not_returnable and days <= window:
        return make("eligible", clause, text)

    # Past the window (or never returnable). Warranty applies to Electronics manufacturing defects.
    if inp.category == "Electronics" and inp.reason == "defective_damaged" and days <= WARRANTY_DAYS:
        return make("warranty_route", WARRANTY_CLAUSE, WARRANTY_TEXT)
    return make("not_eligible_window", clause, text)
