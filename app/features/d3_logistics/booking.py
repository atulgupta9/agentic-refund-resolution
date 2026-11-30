"""D3 pickup booking: asynchronous, pending then booked (plan §3 D3, ADR-5).

The graph never waits for the logistics API. It records the request on the case as `pending` and
hands a BookingRequest to a PickupBooker. Two bookers exist:

  RabbitBooker (rabbit.py)  publishes to a durable queue; worker.py consumes it. Production path.
  InlineBooker (here)       runs the same processing in a background thread. Used when no broker
                            is configured, and in unit tests.

Both call process_booking(), so the behaviour is identical and tested once.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Callable, Optional, Protocol

from app.clients.base import MockApiError
from app.clients.logistics import LogisticsClient
from app.shared.audit import audit
from app.shared.case import Actor, Case, Logistics
from app.shared.case_store import CaseStore
from app.shared.trace import add_trace

SLOT_MODE = {"PU-1": "pickup", "PU-2": "pickup", "ST-1": "store"}


@dataclass(frozen=True)
class BookingRequest:
    case_id: str
    return_id: str
    order_id: str
    slot_id: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "BookingRequest":
        return cls(d["case_id"], d["return_id"], d["order_id"], d["slot_id"])


class PickupBooker(Protocol):
    def request(self, req: BookingRequest) -> None: ...


def mode_for_slot(slot_id: str) -> str:
    try:
        return SLOT_MODE[slot_id]
    except KeyError:
        raise ValueError(f"unknown slot {slot_id}") from None


def record_booking_request(case: Case, slot_id: str, slot_label: Optional[str] = None) -> None:
    """Put the customer's slot choice on the case (state stays empty until booking is requested)."""
    if case.logistics is None:
        case.logistics = Logistics()
    case.logistics.slot_id = slot_id
    case.logistics.mode = mode_for_slot(slot_id)  # type: ignore[assignment]
    if slot_label:
        case.logistics.slot = slot_label


def merge_stored_logistics(case: Case, stored: Optional[Case]) -> None:
    """Fold the stored logistics into the graph's copy before the graph saves it.

    The graph holds its own copy of the case, which can be older than the store. Two other writers
    change logistics: the customer (slot choice, via POST /returns/{id}/pickup, possibly while the
    case waits for approval) and the booking thread (pickup id, drop code, booked). Their values are
    authoritative, so they win. The restock grade is the graph's own, so the graph's value stays.
    """
    if stored is None or stored.logistics is None:
        return
    if case.logistics is None:
        case.logistics = Logistics()
    s, c = stored.logistics, case.logistics
    for name in ("slot_id", "mode", "slot", "pickup_id", "drop_code"):
        value = getattr(s, name)
        if value is not None:
            setattr(c, name, value)
    if s.state == "booked" or c.state is None:
        c.state = s.state or c.state
    c.restock_grade = c.restock_grade or s.restock_grade


def mark_pending(case: Case) -> None:
    assert case.logistics is not None
    case.logistics.state = "pending"
    add_trace(case, Actor.API, "Pickup booking (async)", "queued · POST /logistics/pickups · 202 pending")


def _patch_logistics(store: CaseStore, case_id: str, change: Callable[[Case], None]) -> None:
    """Apply a change to the freshest stored copy. Atomic, so the graph's saves are never overwritten."""

    def mutate(c: Optional[Case]) -> Optional[Case]:
        if c is None or c.logistics is None:
            return None
        change(c)
        return c

    store.update(case_id, mutate)


def process_booking(
    req: BookingRequest,
    logistics: LogisticsClient,
    store: CaseStore,
    sleep: Callable[[float], None] = time.sleep,
    poll_seconds: float = 0.5,
    max_wait_seconds: float = 30.0,
) -> Optional[str]:
    """Create the pickup, poll until booked, update the case. Returns the final state or None."""
    case = store.get(req.case_id)
    if case is None or case.logistics is None:
        return None
    try:
        created = logistics.create_pickup(req.return_id, req.order_id, req.slot_id)
    except MockApiError as e:
        if e.code == "pickup_exists":
            # A repeat of a booking already made (for example a redelivered queue message).
            audit(req.case_id, "API", "Pickup already booked", req.return_id)
            return case.logistics.state
        raise

    if created["status"] == "drop_code_issued":  # store drop: no courier, nothing to wait for

        def issue(c: Case) -> None:
            assert c.logistics is not None
            c.logistics.pickup_id = created["pickup_id"]
            c.logistics.slot = created.get("label") or c.logistics.slot
            c.logistics.drop_code = created.get("drop_code")
            c.logistics.state = "booked"
            add_trace(c, Actor.API, "Store drop code issued", f"drop code {c.logistics.drop_code}")

        _patch_logistics(store, req.case_id, issue)
        audit(req.case_id, "API", "Store drop issued", created["pickup_id"])
        return "booked"

    def accepted(c: Case) -> None:  # pickup_id is durable while the courier confirms
        assert c.logistics is not None
        c.logistics.pickup_id = created["pickup_id"]
        c.logistics.slot = created.get("label") or c.logistics.slot

    _patch_logistics(store, req.case_id, accepted)
    waited = 0.0
    while waited <= max_wait_seconds:
        if logistics.get_pickup(created["pickup_id"])["status"] == "booked":

            def booked(c: Case) -> None:
                assert c.logistics is not None
                c.logistics.state = "booked"
                add_trace(c, Actor.API, "Pickup booked", f"{created['pickup_id']} · {c.logistics.slot}")

            _patch_logistics(store, req.case_id, booked)
            audit(req.case_id, "API", "Pickup booked", created["pickup_id"])
            return "booked"
        sleep(poll_seconds)
        waited += poll_seconds
    return "pending"  # still pending after max wait; a later poll or the status endpoint will catch up


class InlineBooker:
    """Runs process_booking() on a background thread. No broker needed."""

    def __init__(self, logistics: LogisticsClient, store: CaseStore, **kwargs):
        self._logistics = logistics
        self._store = store
        self._kwargs = kwargs
        self.threads: list[threading.Thread] = []

    def request(self, req: BookingRequest) -> None:
        t = threading.Thread(
            target=process_booking, args=(req, self._logistics, self._store), kwargs=self._kwargs, daemon=True
        )
        self.threads.append(t)
        t.start()

    def wait(self, timeout: float = 15.0) -> None:
        for t in self.threads:
            t.join(timeout)
