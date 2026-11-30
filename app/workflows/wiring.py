"""Builds the one CaseRunner the HTTP routes share. Tests replace get_runner with a test runner."""

from __future__ import annotations

import threading
from typing import Optional

from app.shared.case_store import get_case_store
from app.workflows.checkpointer import make_checkpointer
from app.workflows.runner import CaseRunner
from app.workflows.services import default_services

_runner: Optional[CaseRunner] = None
_lock = threading.Lock()


def get_runner() -> CaseRunner:
    global _runner
    with _lock:
        if _runner is None:
            _runner = CaseRunner(default_services(get_case_store()), checkpointer=make_checkpointer())
        return _runner
