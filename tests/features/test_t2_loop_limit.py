"""T2-03 acceptance: a looping graph stops at the limit with a safe message.

The case graph is not cyclic, so a loop is simulated by lowering the step limit under the real graph.
The graph then hits LangGraph's recursion limit part way through, as a loop would.
"""

import app.workflows.runner as runner_mod
from app.shared import audit as audit_mod
from app.shared.case import CaseStatus
from app.shared.notify import memory_notifications
from tests.features.conftest import make_case


def test_looping_graph_stops_at_the_limit_with_a_safe_message(env, cheap_order, monkeypatch):
    monkeypatch.setattr(runner_mod, "RECURSION_LIMIT", 3)  # the graph needs more steps than this
    env.add(make_case(cheap_order))

    case = env.runner.start("RET-9001", "refund")  # must return, not raise

    assert case.status == CaseStatus.PENDING_RISK  # parked for a person, nothing more done automatically
    assert env.mock.state()["refunds"] == 0  # no money moved
    assert any(e.title == "Step limit" for e in case.trace)

    texts = [m["text"] for m in memory_notifications() if m["case_id"] == "RET-9001"]
    assert texts, "the customer is told the case is with a person"
    assert all("fail" not in t.lower() for t in texts)  # never a failure message
    assert any("being reviewed" in t for t in texts)

    events = audit_mod.memory_events("RET-9001")
    assert any(e["action"] == "Step limit reached" for e in events)


def test_normal_path_is_not_stopped_by_the_real_limit(env, cheap_order):
    # Sanity check: the production limit lets a normal refund finish.
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    assert case.status == CaseStatus.APPROVED
    assert env.mock.state()["refunds"] == 1
