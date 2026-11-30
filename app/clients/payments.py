"""Payments client: refunds and store credit (D2).

Every money-moving call takes an Idempotency-Key. A retry with the same key and the same body
returns the first result and creates no second refund (mock_api/README.md). The ₹5,000 limit is
NOT checked here. It is enforced in the refund node (D2), before this client is called.
"""

from __future__ import annotations

from typing import Any

from app.clients.base import MockClient


class PaymentsClient(MockClient):
    def create_refund(
        self,
        idempotency_key: str,
        order_id: str,
        amount_inr: int,
        payment_token: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/payments/refunds",
            json={"order_id": order_id, "amount_inr": amount_inr, "payment_token": payment_token},
            headers={"Idempotency-Key": idempotency_key},
        )

    def get_refund(self, refund_id: str) -> dict[str, Any]:
        # processing -> succeeded after about 2 s in the mock.
        return self._request("GET", f"/payments/refunds/{refund_id}")

    def create_credit(self, idempotency_key: str, order_id: str, amount_inr: int) -> dict[str, Any]:
        return self._request(
            "POST",
            "/payments/credits",
            json={"order_id": order_id, "amount_inr": amount_inr},
            headers={"Idempotency-Key": idempotency_key},
        )
