"""Order Management System client: customer orders and order detail (C1, D2 amounts)."""

from __future__ import annotations

from typing import Any, Optional

from app.clients.base import MockClient


class OmsClient(MockClient):
    def customer_orders(self, customer_id: str, status: Optional[str] = None) -> list[dict[str, Any]]:
        params = {"status": status} if status else None
        body = self._request("GET", f"/oms/customers/{customer_id}/orders", params=params)
        return body["orders"]

    def create_exchange(self, return_id: str, order_id: str) -> dict[str, Any]:
        """Create the replacement order for an exchange. One exchange per return (replays return it)."""
        return self._request("POST", "/oms/exchanges", json={"return_id": return_id, "order_id": order_id})

    def order(self, order_id: str) -> dict[str, Any]:
        # The order includes payment_token, as the real OMS does. Only the refund call may use it.
        return self._request("GET", f"/oms/orders/{order_id}")
