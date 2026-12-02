"""Fraud scoring and routing (T1-01, plan §5.7, §8.2 and §6 Atul).

The band is the contract. The fraud endpoint returns a band; this module never derives a band
from the score. A high band never auto-decides. Any unknown band fails closed to a human.
"""

from __future__ import annotations

from typing import Any, Callable, Literal, Optional

from app.clients.fraud import FraudClient
from app.shared.audit import audit
from app.shared.case import Actor, Case, CaseStatus, Risk, TraceEvent
from app.shared.constants import RETURNS_90D_HUMAN_THRESHOLD

Route = Literal["auto", "human_risk", "approval"]


def route_for_risk(band: str, returns_90d: int) -> Route:
    """Pure routing rule for the fraud step. No LLM, no I/O.

    - high band: human_risk, always.
    - five or more returns in 90 days: human_risk (prototype rule, plan §5.7).
    - low or medium band with fewer returns: auto.
    - any other band value: human_risk (fail closed).

    The approval route belongs to D2 (amount above the INR limit). T1 never returns it.
    """
    if band not in ("low", "medium"):
        return "human_risk"
    if returns_90d >= RETURNS_90D_HUMAN_THRESHOLD:
        return "human_risk"
    return "auto"


def may_auto_decide(case: Case) -> bool:
    """True only if the fraud step allows an automatic decision. D2 checks this before acting."""
    return (
        case.route == "auto"
        and case.risk is not None
        and case.risk.band in ("low", "medium")
    )


def assess_risk(
    case: Case,
    client: FraudClient,
    *,
    returns_90d: int,
    return_id: Optional[str] = None,
    **features,
) -> Case:
    """Score the return, store the band on the case, set the route, and write trace events.

    Pass return_id for a return the dataset has scored. For any other return, pass the features
    the mock reads (amount_inr, claimed_item_missing, declared_condition, photo_count,
    photo_quality, reason). returns_90d is always passed, because the routing rule uses it.
    """
    scored = client.score(return_id=return_id, returns_90d=returns_90d, **features)

    signals = [f"fraud band: {scored.band}"]
    if scored.source == "heuristic":
        signals.append("score from heuristic stand-in, not a trained model")
    route = route_for_risk(scored.band, returns_90d)

    case.risk = Risk(band=scored.band, score=scored.score, signals=signals)
    case.route = route
    if route == "human_risk":
        case.status = CaseStatus.PENDING_RISK

    source_note = "dataset" if scored.source == "dataset" else "heuristic stand-in"
    case.trace.append(
        TraceEvent(
            case_id=case.id,
            actor=Actor.ML,
            title="Fraud score",
            detail=f"band {scored.band} ({source_note})",
        )
    )
    case.trace.append(
        TraceEvent(
            case_id=case.id,
            actor=Actor.RULES,
            title="Risk route",
            detail=f"route {route}; returns in 90 days {returns_90d}",
        )
    )
    return case


# The case graph's risk step (app/workflows/services.py). Returns the Risk only; routing stays in the
# graph's decide_route, so the route and the trace are written once.
RiskScorer = Callable[[Case, dict[str, Any], int], Risk]


def fraud_risk_scorer(fraud: FraudClient) -> RiskScorer:
    """Ask the fraud endpoint for a band and keep it as the contract. The score is kept only if given."""

    def score(case: Case, order: dict[str, Any], returns_90d: int) -> Risk:
        fs = fraud.score(
            case.id,
            amount_inr=int(order["amount_inr"]),
            returns_90d=returns_90d,
            declared_condition=case.condition,
            reason=case.reason,
            photo_count=len(case.photos),
            # The mock's heuristic adds 2.6 to the score for a missing item. Without this the cookware
            # case (item missing, no photo) scored low and skipped risk review.
            claimed_item_missing=(case.reason == "item_missing"),
        )
        signals = [f"{returns_90d} returns in the last 90 days", f"fraud score source: {fs.source}"]
        if fs.source == "heuristic":
            signals.append("score from heuristic stand-in, not a trained model")
        return Risk(band=fs.band, score=fs.score, signals=signals)

    return score


def rescore_after_evidence(case: Case, scorer: RiskScorer, returns_90d: int) -> bool:
    """Score the case again after evidence is added (T1-02). Returns True if the band or score changed.

    A case with no score yet is left alone: the graph scores it, with whatever evidence it has, when it runs.
    The route is not changed here. A case the graph has parked (pending_approval or pending_risk) is
    still waiting for a person, and a route change would not move the paused graph. If the new band
    would send the case to a person, the trace says so for the reviewer.
    """
    if case.risk is None or case.item is None:
        return False
    before = case.risk
    after = scorer(case, {"amount_inr": case.item.price}, returns_90d)
    case.risk = after
    changed = (before.band, before.score) != (after.band, after.score)

    score_before = "n/a" if before.score is None else f"{before.score:.2f}"
    score_after = "n/a" if after.score is None else f"{after.score:.2f}"
    case.trace.append(
        TraceEvent(
            case_id=case.id,
            actor=Actor.ML,
            title="Re-score after evidence",
            detail=f"band {before.band} to {after.band} · score {score_before} to {score_after} · "
                   f"photos {len(case.photos)}",
        )
    )
    audit(case.id, "ML", "Re-score after evidence", str(after.band), changed=changed, photos=len(case.photos))
    if route_for_risk(after.band or "", returns_90d) == "human_risk" and case.route == "approval":
        case.trace.append(
            TraceEvent(
                case_id=case.id,
                actor=Actor.RULES,
                title="Routing note",
                detail="new band needs risk review; route kept (the approval gate still applies)",
            )
        )
    return changed
