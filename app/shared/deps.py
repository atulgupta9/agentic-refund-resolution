"""FastAPI dependencies for the shared stores and mock clients.

Clients are created once per process. Tests override these with FastAPI's dependency_overrides.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.logistics import LogisticsClient
from app.clients.oms import OmsClient
from app.clients.payments import PaymentsClient
from app.clients.wms import WmsClient


@lru_cache(maxsize=1)
def get_oms() -> OmsClient:
    return OmsClient()


@lru_cache(maxsize=1)
def get_payments() -> PaymentsClient:
    return PaymentsClient()


@lru_cache(maxsize=1)
def get_wms() -> WmsClient:
    return WmsClient()


@lru_cache(maxsize=1)
def get_logistics() -> LogisticsClient:
    return LogisticsClient()
