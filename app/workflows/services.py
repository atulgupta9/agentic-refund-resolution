"""Everything the case graph talks to, in one object, so tests can swap any piece.

Other owners plug in here without touching the graph: T1 replaces `risk`, T3 replaces the audit
sink (app/shared/audit.py), C3 replaces the notify sink (app/shared/notify.py).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.clients.crm import CrmClient
from app.clients.fraud import FraudClient
from app.clients.logistics import LogisticsClient
from app.clients.oms import OmsClient
from app.clients.payments import PaymentsClient
from app.clients.wms import WmsClient
from app.features.d1_eligibility.active import get_active_policy
from app.features.d1_eligibility.policy_rules import PolicySet
from app.features.d2_resolution.money import DEFAULT_BACKOFF
from app.features.d3_logistics.booking import InlineBooker, PickupBooker, merge_stored_logistics
from app.shared.case import Case, Risk
from app.shared.case_store import CaseStore

# (case, oms_order, returns_in_last_90_days) -> Risk. T1 owns the real one.
RiskScorer = Callable[[Case, dict[str, Any], int], Risk]


def default_risk_scorer(fraud: FraudClient) -> RiskScorer:
    """Stand-in until T1 lands: asks the fraud endpoint and keeps the band, which is the contract."""

    def score(case: Case, order: dict[str, Any], returns_90d: int) -> Risk:
        fs = fraud.score(
            case.id,
            amount_inr=int(order["amount_inr"]),
            returns_90d=returns_90d,
            declared_condition=case.condition,
            reason=case.reason,
            photo_count=len(case.photos),
        )
        signals = [f"{returns_90d} returns in the last 90 days", f"fraud score source: {fs.source}"]
        return Risk(band=fs.band, score=fs.score, signals=signals)

    return score


@dataclass
class Services:
    store: CaseStore
    oms: OmsClient
    crm: CrmClient
    payments: PaymentsClient
    wms: WmsClient
    logistics: LogisticsClient
    fraud: FraudClient
    booker: PickupBooker
    risk: Optional[RiskScorer] = None
    policy: Callable[[], PolicySet] = get_active_policy
    sleep: Callable[[float], None] = time.sleep
    backoff: tuple[float, ...] = DEFAULT_BACKOFF
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.risk is None:
            self.risk = default_risk_scorer(self.fraud)

    def save(self, case: Case) -> None:
        """Save the graph's copy of the case without losing what the booking thread wrote."""

        def merged(stored: Optional[Case]) -> Case:
            merge_stored_logistics(case, stored)
            return case

        self.store.update(case.id, merged)  # atomic: no writer's change is lost


def default_services(store: CaseStore) -> Services:
    """Real clients (base URL and key from the environment).

    Pickups go through RabbitMQ when RABBITMQ_URL is set, with the worker as a separate process.
    Without it they are booked on a background thread in this process: same behaviour, no broker.
    """
    logistics = LogisticsClient()
    booker: PickupBooker
    if os.environ.get("RABBITMQ_URL"):
        if not os.environ.get("DATABASE_URL"):
            # The worker is a separate process. An in-memory case store is invisible to it, so a
            # booking would be made and its result lost.
            raise RuntimeError("RABBITMQ_URL needs DATABASE_URL: the worker and the API must share one case table")
        from app.features.d3_logistics.rabbit import RabbitBooker

        booker = RabbitBooker()
    else:
        booker = InlineBooker(logistics, store)
    return Services(
        store=store,
        oms=OmsClient(),
        crm=CrmClient(),
        payments=PaymentsClient(),
        wms=WmsClient(),
        logistics=logistics,
        fraud=FraudClient(),
        booker=booker,
    )
