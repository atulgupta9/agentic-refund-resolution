"""Warehouse management client: restock grades (D3-02). Grades: resell, refurbish, liquidate."""

from __future__ import annotations

from typing import Any, Literal, Optional

from app.clients.base import MockClient

RestockGrade = Literal["resell", "refurbish", "liquidate"]


class WmsClient(MockClient):
    def post_restock_grade(
        self,
        return_id: str,
        grade: RestockGrade,
        sku: Optional[str] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"return_id": return_id, "grade": grade}
        if sku is not None:
            payload["sku"] = sku
        return self._request("POST", "/wms/restock-grades", json=payload)
