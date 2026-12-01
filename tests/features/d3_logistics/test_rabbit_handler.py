"""The RabbitMQ message handling, tested without a broker: what happens to each delivery."""

import json

import httpx

from app.clients.base import MockApiError
from app.features.d3_logistics.booking import BookingRequest
from app.features.d3_logistics.rabbit import MAX_ATTEMPTS, QUEUE, handle_delivery, publish

REQ = BookingRequest("RET-1", "RET-1", "ORD-1", "PU-1")
BODY = json.dumps(REQ.to_dict()).encode()


class Spy:
    def __init__(self):
        self.republished, self.dead = [], []

    def republish(self, payload, attempt):
        self.republished.append((payload, attempt))

    def dead_letter(self, payload, attempt, why):
        self.dead.append((payload, attempt, why))


def run(process, attempt=1, body=BODY):
    spy = Spy()
    outcome = handle_delivery(body, attempt, process, spy.republish, spy.dead_letter)
    return outcome, spy


def test_success_is_done():
    got = []
    outcome, spy = run(lambda req: got.append(req))
    assert outcome == "done" and got == [REQ] and not spy.republished and not spy.dead


def test_transient_error_is_republished_with_a_higher_attempt():
    def boom(req):
        raise httpx.ConnectError("logistics down")

    outcome, spy = run(boom, attempt=1)
    assert outcome == "retry" and spy.republished == [(REQ.to_dict(), 2)] and not spy.dead


def test_server_error_from_the_api_is_transient():
    def boom(req):
        raise MockApiError(503, "unavailable", "try later")

    assert run(boom)[0] == "retry"


def test_transient_error_after_the_last_attempt_goes_to_the_dead_queue():
    def boom(req):
        raise httpx.ReadTimeout("slow")

    outcome, spy = run(boom, attempt=MAX_ATTEMPTS)
    assert outcome == "dead" and len(spy.dead) == 1 and not spy.republished


def test_client_error_is_not_retried():
    def boom(req):
        raise MockApiError(422, "slot_not_found", "no such slot")

    outcome, spy = run(boom)
    assert outcome == "dead" and not spy.republished and "slot_not_found" in spy.dead[0][2]


def test_unreadable_message_goes_to_the_dead_queue_not_a_crash():
    for bad in (b"not json", b"{}", b'{"case_id": "x"}', b"[1,2]"):
        outcome, spy = run(lambda req: None, body=bad)
        assert outcome == "dead" and len(spy.dead) == 1


def test_publish_marks_messages_persistent_and_counts_attempts():
    sent = {}

    class Channel:
        def basic_publish(self, exchange, routing_key, body, properties):
            sent.update(exchange=exchange, key=routing_key, body=json.loads(body), props=properties)

    publish(Channel(), REQ.to_dict(), attempt=3)
    assert sent["key"] == QUEUE and sent["body"] == REQ.to_dict()
    assert sent["props"].delivery_mode == 2  # survives a broker restart
    assert sent["props"].headers == {"attempt": 3}
