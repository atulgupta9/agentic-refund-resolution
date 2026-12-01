"""RabbitMQ transport for pickup bookings (ADR-5: the queue is for pickups, not refunds).

Publisher: RabbitBooker puts a durable, persistent message on the `pickup.bookings` queue and
returns at once. The worker (worker.py) consumes it and calls the logistics API.

Delivery is at least once, so processing must be safe to repeat. process_booking() is: a second
booking for the same return is answered `pickup_exists` and changes nothing.

Failed messages are republished with a retry count and, after MAX_ATTEMPTS, moved to the
`pickup.bookings.dead` queue for a person to look at. Nothing is dropped silently.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Optional

import httpx

from app.clients.base import MockApiError
from app.features.d3_logistics.booking import BookingRequest

QUEUE = "pickup.bookings"
DEAD_QUEUE = "pickup.bookings.dead"
MAX_ATTEMPTS = 4
# Matches infra/docker-compose.yml. Local development credentials, not secrets.
DEFAULT_URL = "amqp://refund:refund_dev@localhost:5672/%2F"


def rabbit_url() -> str:
    return os.environ.get("RABBITMQ_URL") or DEFAULT_URL


def _connect(url: str):
    import pika

    return pika.BlockingConnection(pika.URLParameters(url))


def declare(channel) -> None:
    channel.queue_declare(queue=QUEUE, durable=True)
    channel.queue_declare(queue=DEAD_QUEUE, durable=True)


def publish(channel, body: dict[str, Any], attempt: int = 1, queue: str = QUEUE) -> None:
    import pika

    channel.basic_publish(
        exchange="",
        routing_key=queue,
        body=json.dumps(body).encode(),
        properties=pika.BasicProperties(delivery_mode=2, headers={"attempt": attempt}),  # 2 = persistent
    )


class RabbitBooker:
    """Publishes booking requests. A short-lived connection per message: volume is low and pika's
    BlockingConnection is not thread-safe, so sharing one across request threads would be unsafe."""

    def __init__(self, url: Optional[str] = None):
        self._url = url or rabbit_url()

    def request(self, req: BookingRequest) -> None:
        conn = _connect(self._url)
        try:
            ch = conn.channel()
            declare(ch)
            publish(ch, req.to_dict())
        finally:
            conn.close()


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
        return True
    return isinstance(exc, MockApiError) and exc.status >= 500


def handle_delivery(
    body: bytes,
    attempt: int,
    process: Callable[[BookingRequest], Any],
    republish: Callable[[dict[str, Any], int], None],
    dead_letter: Callable[[dict[str, Any], int, str], None],
) -> str:
    """Decide what to do with one message. Returns "done", "retry" or "dead". The caller then acks.

    Kept free of pika so it can be tested without a broker.
    """
    try:
        payload = json.loads(body)
        req = BookingRequest.from_dict(payload)
    except (ValueError, KeyError, TypeError) as e:
        dead_letter({"raw": body.decode(errors="replace")}, attempt, f"unreadable message: {e}")
        return "dead"
    try:
        process(req)
        return "done"
    except Exception as e:  # noqa: BLE001 - classified: transient errors retry, the rest go to the dead queue
        if is_transient(e) and attempt < MAX_ATTEMPTS:
            republish(payload, attempt + 1)
            return "retry"
        dead_letter(payload, attempt, f"{type(e).__name__}: {e}")
        return "dead"
