"""Glue between a Case plus its OMS order and the pure evaluate() function."""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from app.features.d1_eligibility.active import get_active_policy
from app.features.d1_eligibility.evaluate import EligibilityDecision, EvalInput, evaluate
from app.features.d1_eligibility.policy_rules import PolicySet
from app.shared.case import Case


class EligibilityInputError(Exception):
    """The case or order lacks something the rules need. `code` is stable for callers."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def decide_for_case(case: Case, order: dict[str, Any], policy: Optional[PolicySet] = None) -> EligibilityDecision:
    """Evaluate a case. Facts come from the OMS order, the reason and condition from the case."""
    if not case.reason:
        raise EligibilityInputError("reason_missing", "the return reason has not been set yet")
    if not order.get("delivery_date"):
        raise EligibilityInputError("not_delivered", "the order has no delivery date, so no window runs")
    return evaluate(
        EvalInput(
            order_date=date.fromisoformat(order["order_date"]),
            delivery_date=date.fromisoformat(order["delivery_date"]),
            request_date=case.created_at.date(),
            category=order["category"],
            seller_type=order["seller_type"],
            city_tier=order["city_tier"],
            reason=case.reason,
            condition=case.condition or "",
        ),
        policy or get_active_policy(),
    )
