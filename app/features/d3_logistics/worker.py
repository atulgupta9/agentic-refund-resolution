"""Pickup booking worker. Run it as its own process next to the API:

    python -m app.features.d3_logistics.worker

It reads RABBITMQ_URL, DATABASE_URL, MOCK_BASE_URL and MOCK_API_KEY from the environment, the same
as the API, so both share one case table. Stop it with Ctrl+C.
"""

from __future__ import annotations

import json
import logging
import os

from app.clients.logistics import LogisticsClient
from app.features.d3_logistics.booking import process_booking
from app.features.d3_logistics.rabbit import DEAD_QUEUE, QUEUE, _connect, declare, handle_delivery, publish, rabbit_url
from app.shared.case_store import get_case_store

log = logging.getLogger("pickup-worker")


def run(url: str | None = None) -> None:
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("DATABASE_URL is required: the worker must share the API's case table")
    logistics = LogisticsClient()
    store = get_case_store()
    conn = _connect(url or rabbit_url())
    ch = conn.channel()
    declare(ch)
    ch.basic_qos(prefetch_count=1)  # one booking at a time: each one polls until booked

    def on_message(channel, method, properties, body) -> None:
        attempt = int((properties.headers or {}).get("attempt", 1))

        def dead(payload: dict, n: int, why: str) -> None:
            log.error("booking moved to %s after %d attempt(s): %s", DEAD_QUEUE, n, why)
            publish(channel, {**payload, "error": why}, n, queue=DEAD_QUEUE)

        outcome = handle_delivery(
            body,
            attempt,
            process=lambda req: process_booking(req, logistics, store),
            republish=lambda payload, n: publish(channel, payload, n),
            dead_letter=dead,
        )
        try:
            label = json.loads(body).get("case_id", "?")
        except (ValueError, AttributeError):
            label = "unreadable"
        log.info("booking %s: %s", label, outcome)
        channel.basic_ack(delivery_tag=method.delivery_tag)  # ack after the outcome is safely recorded

    ch.basic_consume(queue=QUEUE, on_message_callback=on_message)
    log.info("waiting for pickup bookings on %s", QUEUE)
    try:
        ch.start_consuming()
    except KeyboardInterrupt:
        ch.stop_consuming()
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    run()
