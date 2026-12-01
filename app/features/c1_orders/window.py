"""Return window for an order, computed on the server (C1-01).

The browser never computes the window. This asks D1's rules (pure code) for
the standard window of an order on a given day, as if the customer had changed
their mind and the item were unopened, and adds the defect window. It is the
window shown on the orders page, not an eligibility decision: the real
decision is made by D1 on the actual return (reason, condition, evidence).
The citation comes from C5's live policy set.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Optional

from app.features.c5_policy.service import PolicyService
from app.features.d1_eligibility.evaluate import EvalInput, evaluate
from app.features.d1_eligibility.policy_rules import PolicySet

# Fields the browser must never see. Only the refund call may use the payment token.
PRIVATE_FIELDS = ("payment_token",)


def public_order(order: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in order.items() if k not in PRIVATE_FIELDS}


def return_window(order: dict[str, Any], policy: PolicySet, today: date,
                  policies: Optional[PolicyService] = None) -> Optional[dict[str, Any]]:
    """None for an order that has not been delivered (no window runs yet)."""
    if not order.get("delivery_date"):
        return None
    placed = date.fromisoformat(order["order_date"])
    delivered = date.fromisoformat(order["delivery_date"])
    d = evaluate(
        EvalInput(order_date=placed, delivery_date=delivered, request_date=today,
                  category=order["category"], seller_type=order["seller_type"],
                  city_tier=order["city_tier"], reason="changed_mind", condition="unopened"),
        policy,
    )
    version = policy.for_order_date(placed)
    defect_closes = delivered + timedelta(days=version.defect_days)
    returnable = d.window_days > 0
    out: dict[str, Any] = {
        "returnable": returnable,
        "open": returnable and today <= d.closes_on,
        "window_days": d.window_days,
        "closes_on": d.closes_on.isoformat(),
        "days_left": (d.closes_on - today).days,
        "clause": d.clause,
        "policy_version": d.policy_version,
        "overlay_id": d.overlay_id,
        "defect_window_days": version.defect_days,
        "defect_closes_on": defect_closes.isoformat(),
        "as_of": today.isoformat(),
    }
    if policies is not None:
        hit = policies.index.snapshot.clause(d.clause, placed, order["category"],
                                             order["city_tier"], order["seller_type"])
        out["citation"] = hit.citation if hit else None
    return out
