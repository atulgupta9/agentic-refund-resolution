"""CRM client: customer profile and return history (T1 re-use of 90-day counts, C3 summaries)."""

from __future__ import annotations

from typing import Any

from app.clients.base import MockClient


class CrmClient(MockClient):
    def customer_profile(self, customer_id: str) -> dict[str, Any]:
        return self._request("GET", f"/crm/customers/{customer_id}")
