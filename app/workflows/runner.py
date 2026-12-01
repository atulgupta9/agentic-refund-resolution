"""Start, resume and re-drive a case graph. The HTTP layer (D2 router) calls only this."""

from __future__ import annotations

from typing import Any, Literal, Optional

from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from app.clients.base import MockApiError
from app.features.d1_eligibility.service import EligibilityInputError
from app.features.d2_resolution import messages
from app.features.d2_resolution.money import release_money
from app.features.o2_observability.tracing import case_run_config
from app.features.d3_logistics.booking import mode_for_slot
from app.shared.audit import audit
from app.shared.case import Actor, Case, CaseStatus, Logistics, Resolution
from app.shared.notify import notify
from app.shared.trace import add_trace
from app.workflows.return_case import RECURSION_LIMIT, build_graph, parse_decision
from app.workflows.services import Services


class RunnerError(Exception):
    """A request the case cannot accept now. `code` is stable; `status` is the HTTP status to use."""

    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code = code
        self.status = status


class CaseRunner:
    def __init__(self, services: Services, checkpointer: Any = None, node_retry_seconds: float = 0.5):
        """`checkpointer` defaults to an in-memory saver. The app passes make_checkpointer() so the
        real service uses PostgreSQL when DATABASE_URL is set."""
        if checkpointer is None:
            from langgraph.checkpoint.memory import InMemorySaver

            checkpointer = InMemorySaver()
        self.services = services
        self.graph = build_graph(services, checkpointer, node_retry_seconds)

    @staticmethod
    def _config(case_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": case_id}, "recursion_limit": RECURSION_LIMIT}

    def _case(self, case_id: str) -> Case:
        case = self.services.store.get(case_id)
        if case is None:
            raise RunnerError("case_not_found", f"no case {case_id}", 404)
        return case

    def _snapshot(self, case_id: str):
        return self.graph.get_state(self._config(case_id))

    def _require_delivered(self, case: Case) -> None:
        """Refuse an order that has not been delivered: no delivery date means no return window.

        Checked before the case is changed or the graph starts, so the case stays clean and the
        customer can ask again once the order arrives.
        """
        try:
            order = self.services.oms.order(case.order_id)
        except MockApiError as e:
            if e.status == 404:
                raise RunnerError("order_not_found", f"no order {case.order_id}", 422) from None
            raise
        if not order.get("delivery_date"):
            raise RunnerError(
                "not_delivered",
                f"Order {case.order_id} has not been delivered yet, so it cannot be returned. "
                "You can start a return once it arrives.",
                409,
            )

    def _run(self, case_id: str, payload: Any, stage: str) -> Case:
        """Run the graph until it pauses, finishes, or hits the step limit (T2-03).

        The limit stops a looping graph. The case is then parked for a person: nothing more is done
        automatically, and the customer gets the review wording, never a failure message.
        """
        try:
            # O2: a named LangSmith root run per invocation (no-op without a LangSmith key).
            self.graph.invoke(payload, {**self._config(case_id), **case_run_config(case_id, stage)})
        except GraphRecursionError:
            self._park_at_loop_limit(case_id)
        except EligibilityInputError as e:  # backstop: the rules lack an input; never a 500
            raise RunnerError(e.code, str(e), 409) from None
        return self._case(case_id)

    def _park_at_loop_limit(self, case_id: str) -> None:
        case = self._case(case_id)
        case.status = CaseStatus.PENDING_RISK
        add_trace(case, Actor.CODE, "Step limit", f"graph stopped after {RECURSION_LIMIT} steps; sent to a person")
        audit(case_id, "CODE", "Step limit reached", str(RECURSION_LIMIT))
        notify(case.customer_id, case.id, messages.awaiting_review_notification(case.id))
        self.services.save(case)

    def is_waiting_for_human(self, case_id: str) -> bool:
        return "human_gate" in (self._snapshot(case_id).next or ())

    def start(self, case_id: str, resolution_type: Literal["refund", "exchange", "credit"], slot_id: Optional[str] = None) -> Case:
        """Run the case graph from the start. It stops at the human gate if one is needed."""
        case = self._case(case_id)
        if not case.reason:
            raise RunnerError("reason_missing", "the return reason has not been set yet", 409)
        if self._snapshot(case_id).values:
            raise RunnerError("already_started", f"case {case_id} has already been resolved or is in progress", 409)
        self._require_delivered(case)  # a clean refusal before anything is saved or started
        if slot_id is not None:
            try:
                mode_for_slot(slot_id)
            except ValueError:
                raise RunnerError("slot_not_found", f"unknown slot {slot_id}", 422) from None
        case.resolution = Resolution(type=resolution_type)
        if slot_id is not None:
            case.logistics = case.logistics or Logistics()
            case.logistics.slot_id = slot_id
            case.logistics.mode = mode_for_slot(slot_id)  # type: ignore[assignment]
        case.thread_id = case_id
        self.services.save(case)
        audit(case_id, "CODE", "Resolution requested", resolution_type)
        return self._run(case_id, {"case": case.model_dump(mode="json")}, "start")

    def resume(self, case_id: str, decision: dict[str, Any]) -> Case:
        """Approve or reject a paused case. Validates the payload before the graph sees it."""
        self._case(case_id)
        try:
            parse_decision(decision)
        except ValueError as e:
            raise RunnerError("invalid_decision", str(e), 422) from None
        if not self.is_waiting_for_human(case_id):
            raise RunnerError("not_waiting", f"case {case_id} is not waiting for a decision", 409)
        return self._run(case_id, Command(resume=decision), f"resume-{decision.get('decision')}")

    def retry_money(self, case_id: str) -> Case:
        """Try the refund or credit again for a case left in refund_pending. Same idempotency key."""
        case = self._case(case_id)
        s = self.services
        if case.status != CaseStatus.REFUND_PENDING or not case.resolution or case.resolution.type not in ("refund", "credit"):
            raise RunnerError("not_pending", f"case {case_id} has no pending refund", 409)
        kind: Literal["refund", "credit"] = "refund" if case.resolution.type == "refund" else "credit"
        release_money(case, kind, s.oms, s.payments, s.save, sleep=s.sleep, backoff=s.backoff)
        return self._case(case_id)
