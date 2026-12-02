"""Shared case object and trace event (plan §5.2, §5.3, §5.4).

One JSON shape for every feature. Features read and write this model; they do not invent
their own. Field names follow the contract exactly. Changes go in the DemoChecklist Notes (S-07).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class CaseStatus(str, Enum):
    """Plan §5.3. The values are the contract; do not add states without agreement."""

    OPEN = "open"
    INELIGIBLE = "ineligible"
    EVIDENCE = "evidence"
    PENDING_RISK = "pending_risk"
    PENDING_APPROVAL = "pending_approval"
    REFUND_PENDING = "refund_pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CLOSED = "closed"


class Actor(str, Enum):
    """Plan §5.4. Who made a decision: model, rules, ML score, API call, code, or human."""

    LLM = "LLM"
    RULES = "RULES"
    ML = "ML"
    API = "API"
    CODE = "CODE"
    HUMAN = "HUMAN"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Item(_Model):
    sku: str
    name: str
    category: str
    price: int = Field(ge=0, description="INR, whole rupees")
    seller_type: str


class OrderDates(_Model):
    placed: date
    delivered: Optional[date] = None


class Eligibility(_Model):
    result: Literal["yes", "no"]
    clause: Optional[str] = None
    policy_version: Optional[str] = None
    window_days: Optional[int] = None
    days_since_delivery: Optional[int] = None
    closes_on: Optional[date] = None
    text: Optional[str] = None
    # Set by the C5 knowledge step: the clause's citation and the policy set that backed it.
    citation: Optional[str] = None
    policy_set: Optional[str] = None


class Risk(_Model):
    band: Optional[Literal["low", "medium", "high"]] = None
    # Optional. The band is the contract (plan §8.2); the score is used only if the endpoint gives it.
    score: Optional[float] = Field(default=None, ge=0, le=1)
    signals: list[str] = Field(default_factory=list)


class Resolution(_Model):
    type: Optional[Literal["refund", "exchange", "credit"]] = None
    amount: Optional[int] = Field(default=None, ge=0, description="INR, from the OMS")


class Approval(_Model):
    required: bool = False
    by: Optional[str] = None
    at: Optional[datetime] = None
    reason: Optional[str] = None
    # Added by D2 (additive, optional): the supervisor's decision. Only "approve" releases money, so
    # a recorded rejection can never be mistaken for an approval.
    decision: Optional[Literal["approve", "reject"]] = None


class Logistics(_Model):
    mode: Optional[Literal["pickup", "store"]] = None
    slot: Optional[str] = None
    state: Optional[Literal["pending", "booked"]] = None
    restock_grade: Optional[Literal["resell", "refurbish", "liquidate"]] = None
    # Added by D3 (additive, optional; recorded in the DemoChecklist S-07 notes).
    slot_id: Optional[str] = None  # PU-1, PU-2 or ST-1: the id the logistics API takes
    pickup_id: Optional[str] = None  # set once the logistics API accepts the booking
    drop_code: Optional[str] = None  # store drops only


class TraceEvent(_Model):
    """Plan §5.4: {case_id, t, actor, title, detail}. Every feature emits this shape."""

    case_id: str
    t: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    actor: Actor
    title: str
    detail: str = ""


class Case(_Model):
    """Plan §5.2. The case as the prototype and the features see it."""

    id: str
    customer_id: str
    order_id: str
    created_at: datetime
    status: CaseStatus = CaseStatus.OPEN
    item: Optional[Item] = None
    order: Optional[OrderDates] = None
    reason: Optional[str] = None
    symptom: Optional[str] = None
    condition: Optional[str] = None
    photos: list[str] = Field(default_factory=list, description="references, not image bytes")
    eligibility: Optional[Eligibility] = None
    risk: Optional[Risk] = None
    resolution: Optional[Resolution] = None
    route: Optional[Literal["auto", "human_risk", "approval"]] = None
    approval: Optional[Approval] = None
    logistics: Optional[Logistics] = None
    thread_id: Optional[str] = Field(default=None, description="LangGraph checkpoint id")
    trace: list[TraceEvent] = Field(default_factory=list)
    audit: list[dict] = Field(default_factory=list, description="filled by T3; shape set there")
