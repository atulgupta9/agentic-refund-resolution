"""Customer session for the browser (decision: option 3, T2-04).

The browser never holds the service API key. `POST /session` names one customer and sets a
signed, HttpOnly cookie. Customer routes read that cookie and only ever answer for that customer.
The demo sign-in is a picker that chooses the demo customer, so it is not real authentication.
Production needs a real login before this is used with real customers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Optional

COOKIE = "cn_session"
TTL_SECONDS = 8 * 3600


def _sign(payload: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def issue(customer_id: str, secret: str, now: Optional[float] = None) -> str:
    """A token that names one customer and expires after TTL_SECONDS."""
    exp = int((now if now is not None else time.time()) + TTL_SECONDS)
    payload = base64.urlsafe_b64encode(json.dumps({"c": customer_id, "e": exp}).encode())
    return payload.decode() + "." + _sign(payload, secret)


def read(token: Optional[str], secret: Optional[str], now: Optional[float] = None) -> Optional[str]:
    """The customer id in a valid, unexpired token, else None. Fails closed without a secret."""
    if not token or not secret or "." not in token:
        return None
    payload_b64, _, sig = token.rpartition(".")
    payload = payload_b64.encode()
    if not hmac.compare_digest(sig, _sign(payload, secret)):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, TypeError):
        return None
    if (now if now is not None else time.time()) >= data.get("e", 0):
        return None
    cid = data.get("c")
    return cid if isinstance(cid, str) and cid else None
