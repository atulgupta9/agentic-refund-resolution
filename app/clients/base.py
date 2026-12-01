"""Shared HTTP plumbing for the mock enterprise APIs (plan §5.6).

Every request carries X-API-Key. Error responses (4xx and 5xx) raise MockApiError with the
server's error code, so callers can branch on it. Transport failures, such as timeouts, are not
wrapped: the refund node (D2) decides how to retry them.
"""

from __future__ import annotations

import os
from typing import Any, Optional

import httpx

from app.features.o2_observability.tracing import api_span

# Local defaults that match mock_api/README.md. They are demo values, not secrets.
DEFAULT_BASE_URL = "http://localhost:8080"
DEFAULT_API_KEY = "mock-local-key"


class MockApiError(Exception):
    """A non-2xx response from a mock API, carrying its status and error code."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class MockClient:
    """Base for one system's client. Subclasses add the endpoint methods."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 10.0,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        resolved_base = base_url or os.environ.get("MOCK_BASE_URL") or DEFAULT_BASE_URL
        resolved_key = api_key or os.environ.get("MOCK_API_KEY") or DEFAULT_API_KEY
        self._http = httpx.Client(
            base_url=resolved_base,
            headers={"X-API-Key": resolved_key},
            timeout=timeout,
            transport=transport,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        # O2: one LangSmith "tool" span per call when tracing is on. Method, path and status only;
        # bodies are never traced (the OMS order carries a payment token).
        with api_span(method, path) as span:
            response = self._http.request(method, path, params=params, json=json, headers=headers)
            span["status"] = response.status_code
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            raise MockApiError(
                response.status_code,
                body.get("error", "http_error"),
                body.get("message", response.text),
            )
        return response.json()

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()
