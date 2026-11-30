"""Start, resume and re-drive a case graph. The HTTP layer (D2 router) calls only this."""

from __future__ import annotations

from typing import Any, Literal, Optional

from langgraph.types import Command

from app.features.d2_resolution.money import release_money
from app.features.d3_logistics.booking import mode_for_slot
from app.shared.audit import audit
from app.shared.case import Case, CaseStatus, Logistics, Resolution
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

    def is_waiting_for_human(self, case_id: str) -> bool:
        return "human_gate" in (self._snapshot(case_id).next or ())

    def start(self, case_id: str, resolution_type: Literal["refund", "exchange", "credit"], slot_id: Optional[str] = None) -> Case:
        """Run the case graph from the start. It stops at the human gate if one is needed."""
        case = self._case(case_id)
        if not case.reason:
            raise RunnerError("reason_missing", "the return reason has not been set yet", 409)
        if self._snapshot(case_id).values:
            raise RunnerError("already_started", f"case {case_id} has already been resolved or is in progress", 409)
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
        self.graph.invoke({"case": case.model_dump(mode="json")}, self._config(case_id))
        return self._case(case_id)

    def resume(self, case_id: str, decision: dict[str, Any]) -> Case:
        """Approve or reject a paused case. Validates the payload before the graph sees it."""
        self._case(case_id)
        try:
            parse_decision(decision)
        except ValueError as e:
            raise RunnerError("invalid_decision", str(e), 422) from None
        if not self.is_waiting_for_human(case_id):
            raise RunnerError("not_waiting", f"case {case_id} is not waiting for a decision", 409)
        self.graph.invoke(Command(resume=decision), self._config(case_id))
        return self._case(case_id)

    def retry_money(self, case_id: str) -> Case:
        """Try the refund or credit again for a case left in refund_pending. Same idempotency key."""
        case = self._case(case_id)
        s = self.services
        if case.status != CaseStatus.REFUND_PENDING or not case.resolution or case.resolution.type not in ("refund", "credit"):
            raise RunnerError("not_pending", f"case {case_id} has no pending refund", 409)
        kind: Literal["refund", "credit"] = "refund" if case.resolution.type == "refund" else "credit"
        release_money(case, kind, s.oms, s.payments, s.save, sleep=s.sleep, backoff=s.backoff)
        return self._case(case_id)
