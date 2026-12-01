"""Repo-wide pytest settings (applies to tests/ and eval/).

Tests must never send traces to the real LangSmith project, even when .env has been loaded into the
shell. Tracing is switched off for the whole session, before any fixture runs (module-scoped
fixtures, such as eval's, run before function-scoped ones). The one test that checks tracing turns it
back on itself and points LangSmith at a local fake server (tests/features/test_o2_tracing.py).
"""

import os

import pytest

_TRACING_VARS = ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_API_KEY", "LANGSMITH_ENDPOINT", "LANGSMITH_PROJECT")


def _clear_langsmith_caches() -> None:
    try:
        import langsmith.utils as ls_utils
    except ImportError:
        return
    for fn in ("get_env_var", "get_tracer_project", "tracing_is_enabled"):
        getattr(getattr(ls_utils, fn, None), "cache_clear", lambda: None)()


def pytest_configure(config):
    """Runs before collection and before any fixture: strip the real LangSmith settings."""
    for name in _TRACING_VARS:
        os.environ.pop(name, None)
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    _clear_langsmith_caches()


@pytest.fixture(autouse=True)
def _no_real_langsmith(monkeypatch):
    # Belt and braces per test: a test that turned tracing on cannot leak it into the next one.
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    _clear_langsmith_caches()
    yield
