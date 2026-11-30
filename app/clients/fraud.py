"""Fraud score client (T1, plan §5.7 and §8.2).

The band is the contract. The score is optional and is read only when the endpoint gives it.
The source field says whether the score came from the dataset or from the heuristic stand-in.
Do not present a heuristic result as a trained model.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

from app.clients.base import MockClient


class FraudScore(BaseModel):
    return_id: Optional[str] = None
    band: Literal["low", "medium", "high"]
    score: Optional[float] = None
    source: Literal["dataset", "heuristic"]


class FraudClient(MockClient):
    def score(self, return_id: Optional[str] = None, **features) -> FraudScore:
        """Score a return by id (dataset), or by features for a return the dataset has not scored.

        For an unknown return, pass amount_inr and the features the mock reads, such as
        returns_90d, claimed_item_missing, declared_condition, photo_count, photo_quality, reason.
        """
        payload = {"return_id": return_id, **features}
        body = self._request("POST", "/fraud/score", json=payload)
        return FraudScore.model_validate(body)
