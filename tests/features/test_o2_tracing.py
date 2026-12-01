"""O2-01: LangSmith tracing of the case graph and the enterprise-API calls.

The end-to-end test points LangSmith at a local fake server, so it needs no key and no internet.
It checks the trace tree (named root run, graph nodes, one tool span per API call under its node)
and that no payment token or request body leaves the machine.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.features.o2_observability import tracing
from app.main import build_app
from app.workflows.wiring import get_runner
from tests.features.conftest import build_env, make_case

KEY = "app-test-key"


@pytest.fixture(autouse=True)
def _fresh_runs():
    tracing.clear_runs()
    yield
    tracing.clear_runs()


def _no_tracing(monkeypatch):
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")


def test_without_a_key_tracing_is_off_and_turns_the_env_flag_off(monkeypatch):
    _no_tracing(monkeypatch)
    assert not tracing.tracing_enabled()
    tracing.disable_if_no_key()
    import os

    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_each_graph_invocation_records_a_named_run(monkeypatch, mock, pricey_order):
    _no_tracing(monkeypatch)
    env = build_env(mock)
    env.add(make_case(pricey_order, condition="unopened"))
    env.runner.start("RET-9001", "refund")
    env.runner.resume("RET-9001", {"decision": "approve", "by": "SUP-1"})
    runs = tracing.runs_for_case("RET-9001")
    assert [r["stage"] for r in runs] == ["start", "resume-approve"]
    assert all(not r["traced"] for r in runs)  # no key: nothing sent
    assert len({r["run_id"] for r in runs}) == 2

    cfg = tracing.case_run_config("RET-X", "start")
    assert cfg["run_name"] == "return-case RET-X · start"
    assert cfg["metadata"]["case_id"] == "RET-X" and "case-graph" in cfg["tags"]


def test_traces_endpoint(monkeypatch, mock, cheap_order):
    _no_tracing(monkeypatch)
    env = build_env(mock)
    env.add(make_case(cheap_order))
    app = build_app(KEY)
    app.dependency_overrides[get_runner] = lambda: env.runner
    client = TestClient(app, headers={"X-API-Key": KEY})
    assert client.get("/observability/cases/RET-9001/traces").status_code == 404
    assert client.post("/returns/RET-9001/resolution", json={"type": "refund"}).status_code == 200
    body = client.get("/observability/cases/RET-9001/traces").json()
    assert body["tracing_enabled"] is False and body["runs"][0]["stage"] == "start"
    assert TestClient(app).get("/observability/cases/RET-9001/traces").status_code == 401  # T2-04 applies


# ---- end to end against a fake LangSmith ---------------------------------------------------------


class _FakeLangSmith(BaseHTTPRequestHandler):
    uploads: list[bytes] = []

    def log_message(self, *a):
        pass

    def _reply(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/info"):
            return self._reply(
                {
                    "version": "0.10.0",
                    "instance_flags": {},
                    "batch_ingest_config": {
                        "use_multipart_endpoint": False,
                        "size_limit": 100,
                        "size_limit_bytes": 20971520,
                        "scale_up_qsize_trigger": 1000,
                        "scale_up_nthreads_limit": 16,
                        "scale_down_nempty_trigger": 4,
                    },
                }
            )
        self._reply({})

    def _capture(self):
        n = int(self.headers.get("Content-Length") or 0)
        type(self).uploads.append(self.rfile.read(n) if n else b"")
        self._reply({})

    do_POST = _capture
    do_PATCH = _capture


@pytest.fixture
def fake_langsmith(monkeypatch):
    _FakeLangSmith.uploads = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeLangSmith)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)  # the repo conftest sets it to false; it wins if present
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake-key-local-test")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("LANGSMITH_PROJECT", "local-test")
    import langsmith
    import langsmith.run_trees as ls_rt
    import langsmith.utils as ls_utils

    def _clear_caches():
        for fn in ("get_env_var", "get_tracer_project"):  # langsmith caches env lookups
            getattr(getattr(ls_utils, fn, None), "cache_clear", lambda: None)()

    _clear_caches()
    # The tracer uses one process-wide client. Point it at the fake server for this test only.
    previous = ls_rt._CLIENT
    ls_rt._CLIENT = langsmith.Client(api_url=f"http://127.0.0.1:{srv.server_address[1]}", api_key="fake-key-local-test")
    yield _FakeLangSmith
    ls_rt._CLIENT.flush()
    ls_rt._CLIENT = previous
    srv.shutdown()
    _clear_caches()


def test_trace_tree_reaches_langsmith_without_secrets(fake_langsmith, mock, pricey_order):
    from langchain_core.tracers.langchain import wait_for_all_tracers

    env = build_env(mock)
    env.add(make_case(pricey_order, condition="unopened"))
    env.runner.start("RET-9001", "refund")
    env.runner.resume("RET-9001", {"decision": "approve", "by": "SUP-1"})
    wait_for_all_tracers()

    raw = b"".join(fake_langsmith.uploads)
    assert raw, "nothing was uploaded to the fake LangSmith"
    assert b"payment_token" not in raw and b"tok_" not in raw  # the OMS token never leaves

    posts = []
    for chunk in fake_langsmith.uploads:
        try:
            body = json.loads(chunk)
        except ValueError:
            continue
        posts += body.get("post", []) if isinstance(body, dict) else []
    by_id = {r["id"]: r for r in posts}
    names = {r["name"] for r in posts}
    assert {"return-case RET-9001 · start", "return-case RET-9001 · resume-approve"} <= names
    assert {"evaluate", "knowledge", "risk", "route", "human_gate", "resolve", "restock"} <= names

    tools = [r for r in posts if r.get("run_type") == "tool"]
    assert any(t["name"] == "Payments POST /payments/refunds" for t in tools)
    for t in tools:
        assert set(t["inputs"]) == {"method", "path"}  # no request bodies
        assert by_id[t["parent_run_id"]]["name"] in {"evaluate", "knowledge", "risk", "resolve", "restock", "logistics"}
    assert {t["name"] for t in tools} >= {"OMS GET /oms/orders/{id}", "Payments POST /payments/refunds"}
    assert any(t["inputs"]["path"].startswith("/oms/orders/ORD-") for t in tools)  # the real path stays in inputs

    roots = {r["run_id"] for r in tracing.runs_for_case("RET-9001")}
    assert roots <= set(by_id), "the run ids we record are the LangSmith root run ids"


def test_route_template():
    assert tracing.route_template("/oms/orders/ORD-000030") == "/oms/orders/{id}"
    assert tracing.route_template("/payments/refunds") == "/payments/refunds"
    assert tracing.route_template("/logistics/pickups/PK-12") == "/logistics/pickups/{id}"
