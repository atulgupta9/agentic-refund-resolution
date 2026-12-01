"""O2-01: LangSmith tracing for the case graph and every mock-API call (ADR-4).

What goes to LangSmith:

* One root run per graph invocation (start of a case, or a supervisor's resume). LangGraph traces
  each node (evaluate, risk, route, human_gate, resolve, logistics, restock) as a child run on its own
  once LANGSMITH_TRACING is on. We give the root run a fixed run id, a name and case metadata, so the
  trace can be found by case id and linked from the console.
* One "tool" child run per call to an enterprise API made inside a graph run (OMS, CRM, fraud, payments, WMS, logistics),
  recording **method, path, status and latency only**. Request and response bodies are never sent: the
  OMS order carries a payment token, and LangSmith is an external service.

Tracing is on only when LANGSMITH_TRACING is true AND LANGSMITH_API_KEY is set. With no key, nothing
leaves the machine and every helper here is a no-op, so tests and offline demos are unaffected.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

PROJECT_DEFAULT = "cartnova-returns-g2"
APP_VERSION = "0.1.0"

_lock = threading.Lock()
MAX_CASES = 1000  # most recent cases kept in memory; the oldest are dropped first
MAX_RUNS_PER_CASE = 50  # a case has a handful of graph invocations; a cap keeps a loop from growing memory
_runs: "OrderedDict[str, deque[dict[str, Any]]]" = OrderedDict()  # case_id -> root runs, oldest first


def tracing_enabled() -> bool:
    flag = os.environ.get("LANGSMITH_TRACING", os.environ.get("LANGCHAIN_TRACING_V2", "")).strip().lower()
    return flag in ("1", "true", "yes") and bool(os.environ.get("LANGSMITH_API_KEY", "").strip())


def disable_if_no_key() -> None:
    """LANGSMITH_TRACING=true with no key makes LangChain log upload errors. Turn it off instead."""
    if not tracing_enabled() and os.environ.get("LANGSMITH_TRACING", "").strip().lower() in ("1", "true", "yes"):
        os.environ["LANGSMITH_TRACING"] = "false"


def project_name() -> str:
    return os.environ.get("LANGSMITH_PROJECT") or PROJECT_DEFAULT


def case_run_config(case_id: str, stage: str) -> dict[str, Any]:
    """Extra RunnableConfig for one graph invocation: a known root run id, a name, tags, metadata.

    Merge it into the config passed to graph.invoke(). Without tracing it still records the run id
    locally, so the console and the eval can show which invocation is which.
    """
    run_id = uuid.uuid4()
    record = {
        "stage": stage,
        "run_id": str(run_id),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "traced": tracing_enabled(),
        "project": project_name(),
    }
    with _lock:
        runs = _runs.get(case_id)
        if runs is None:
            runs = _runs[case_id] = deque(maxlen=MAX_RUNS_PER_CASE)
            while len(_runs) > MAX_CASES:
                _runs.popitem(last=False)
        else:
            _runs.move_to_end(case_id)
        runs.append(record)
    return {
        "run_id": run_id,
        "run_name": f"return-case {case_id} · {stage}",
        "tags": ["cartnova", "case-graph", stage],
        "metadata": {"case_id": case_id, "stage": stage, "app_version": APP_VERSION, "thread_id": case_id},
    }


def runs_for_case(case_id: str) -> list[dict[str, Any]]:
    with _lock:
        return [dict(r) for r in _runs.get(case_id, ())]


def clear_runs() -> None:
    with _lock:
        _runs.clear()


def run_url(run_id: str) -> Optional[str]:
    """LangSmith UI link for a root run, or None when tracing is off or the run is not uploaded yet.

    Calls the LangSmith API (one read), so use it on demand, not on the request path of a case.
    """
    if not tracing_enabled():
        return None
    try:
        from langsmith import Client

        client = Client()
        run = client.read_run(run_id)
        return client.get_run_url(run=run, project_name=project_name())
    except Exception:  # noqa: BLE001 - a missing link must never break the caller
        return None


def route_template(path: str) -> str:
    """/oms/orders/ORD-000030 -> /oms/orders/{id}. Any path segment with a digit is an identifier, so
    one API shows up as one tool in LangSmith's tool stats instead of one entry per order."""
    return "/" + "/".join("{id}" if any(ch.isdigit() for ch in seg) else seg for seg in path.strip("/").split("/"))


def _system_for(path: str) -> str:
    head = path.strip("/").split("/", 1)[0]
    return {"oms": "OMS", "crm": "CRM", "fraud": "Fraud", "payments": "Payments", "wms": "WMS", "logistics": "Logistics"}.get(
        head, head or "API"
    )


@contextmanager
def api_span(method: str, path: str) -> Iterator[dict[str, Any]]:
    """Child "tool" run for one enterprise-API call. Records method, path, status and latency only.

    The caller sets result["status"] before leaving the block. Bodies are never passed in.
    """
    result: dict[str, Any] = {"status": None}
    if not tracing_enabled():
        yield result
        return

    import langsmith as ls
    from langsmith.run_helpers import get_current_run_tree

    if get_current_run_tree() is None:
        # Not inside a graph run (for example a plain eligibility lookup from a route). A lone API
        # span would only clutter the project, so it is not traced.
        yield result
        return

    t0 = time.perf_counter()
    with ls.trace(
        name=f"{_system_for(path)} {method} {route_template(path)}",
        run_type="tool",
        inputs={"method": method, "path": path},
        tags=["enterprise-api", _system_for(path).lower()],
    ) as rt:
        try:
            yield result
        except Exception as exc:
            rt.end(
                outputs={"status": result.get("status"), "latency_ms": round((time.perf_counter() - t0) * 1000, 1)},
                error=f"{type(exc).__name__}",
            )
            raise
        rt.end(outputs={"status": result.get("status"), "latency_ms": round((time.perf_counter() - t0) * 1000, 1)})
