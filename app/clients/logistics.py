"""Reverse logistics client: pickup and store-drop slots and bookings (D3-01).

Pickups are asynchronous. create_pickup returns 202 with status pending. Poll get_pickup until
status is booked. A store drop returns drop_code_issued at once.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from app.clients.base import MockClient


class LogisticsClient(MockClient):
    def slots(self, order_id: str, mode: Optional[Literal["pickup", "store"]] = None) -> list[dict[str, Any]]:
        params: dict[str, str] = {"order_id": order_id}
        if mode:
            params["mode"] = mode
        return self._request("GET", "/logistics/slots", params=params)["slots"]

    def create_pickup(self, return_id: str, order_id: str, slot_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/logistics/pickups",
            json={"return_id": return_id, "order_id": order_id, "slot_id": slot_id},
        )

    def get_pickup(self, pickup_id: str) -> dict[str, Any]:
        return self._request("GET", f"/logistics/pickups/{pickup_id}")
