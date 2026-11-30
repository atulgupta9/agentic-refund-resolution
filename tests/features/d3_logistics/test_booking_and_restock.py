"""D3-01 and D3-02 acceptance: slots, async booking pending to booked, and a grade for every return."""

import httpx
import pytest

from app.features.d3_logistics.booking import BookingRequest, mode_for_slot, process_booking
from app.features.d3_logistics.restock import restock_grade
from app.shared.case import CaseStatus
from tests.features.conftest import KEY, build_env, find_orders, make_case

SUP = {"decision": "approve", "by": "Meera Nair"}


def test_logistics_offers_three_slots(env, cheap_order):
    slots = env.services.logistics.slots(cheap_order["order_id"])
    assert {s["slot_id"] for s in slots} == {"PU-1", "PU-2", "ST-1"}
    assert {s["mode"] for s in env.services.logistics.slots(cheap_order["order_id"], "store")} == {"store"}


def test_slot_modes():
    assert mode_for_slot("PU-1") == mode_for_slot("PU-2") == "pickup"
    assert mode_for_slot("ST-1") == "store"
    with pytest.raises(ValueError):
        mode_for_slot("XX-9")


def test_pickup_goes_pending_then_booked(env, cheap_order):
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund", slot_id="PU-1")
    assert case.logistics.state in ("pending", "booked")  # 202 pending first, booked once polled
    env.booker.wait()
    case = env.store.get("RET-9001")
    assert case.logistics.state == "booked"
    assert case.logistics.pickup_id and case.logistics.mode == "pickup"
    assert case.logistics.slot_id == "PU-1"
    assert env.mock.state()["pickups"] == 1


def test_booking_result_survives_the_graphs_later_saves(env, cheap_order):
    """The restock node saves after the booking thread may have finished. Neither write may be lost."""
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund", slot_id="PU-2")
    env.booker.wait()
    case = env.store.get("RET-9001")
    assert case.logistics.state == "booked" and case.logistics.restock_grade == "resell"


def test_store_drop_issues_a_code_at_once(env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund", slot_id="ST-1")
    env.booker.wait()
    case = env.store.get("RET-9001")
    assert case.logistics.mode == "store" and case.logistics.state == "booked"
    assert case.logistics.drop_code


def test_pickup_is_held_until_the_supervisor_approves(env, pricey_order):
    env.add(make_case(pricey_order))
    env.runner.start("RET-9001", "refund", slot_id="PU-1")
    assert env.mock.state()["pickups"] == 0  # nothing booked while waiting
    assert env.mock.state()["restock_records"] == 0
    env.runner.resume("RET-9001", SUP)
    env.booker.wait()
    assert env.mock.state()["pickups"] == 1 and env.mock.state()["restock_records"] == 1
    assert env.store.get("RET-9001").logistics.state == "booked"


def test_unknown_slot_is_refused(env, cheap_order):
    from app.workflows.runner import RunnerError

    env.add(make_case(cheap_order))
    with pytest.raises(RunnerError) as err:
        env.runner.start("RET-9001", "refund", slot_id="XX-9")
    assert err.value.status == 422 and env.mock.state()["refunds"] == 0


def test_repeating_a_booking_message_does_not_double_book(env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund", slot_id="PU-1")
    env.booker.wait()
    req = BookingRequest("RET-9001", "RET-9001", cheap_order["order_id"], "PU-1")
    process_booking(req, env.services.logistics, env.store, poll_seconds=0.05)  # redelivered message
    assert env.mock.state()["pickups"] == 1


def test_no_slot_chosen_means_no_booking(env, cheap_order):
    env.add(make_case(cheap_order))
    env.runner.start("RET-9001", "refund")
    assert env.mock.state()["pickups"] == 0 and env.mock.state()["restock_records"] == 1


# ---- D3-02: a grade for every resolved return ------------------------------------------------


@pytest.mark.parametrize(
    "category,reason,condition,grade",
    [
        ("Fashion", "size_fit", "tags_intact", "resell"),
        ("Fashion", "changed_mind", "tags_removed", "resell"),
        ("Electronics", "wrong_item", "unopened", "resell"),
        ("Electronics", "defective_damaged", "opened", "refurbish"),
        ("Home", "defective_damaged", "unopened", "refurbish"),
        ("Home", "wrong_item", "damaged_in_transit", "refurbish"),
        ("Fashion", "defective_damaged", "opened", "liquidate"),
        ("Footwear", "wrong_item", "damaged_in_transit", "liquidate"),
        ("Beauty", "defective_damaged", "opened", "liquidate"),
        ("Beauty", "changed_mind", "opened", "liquidate"),
        ("Fashion", "defective_damaged", "used_worn", "liquidate"),
    ],
)
def test_restock_grade_table(category, reason, condition, grade):
    assert restock_grade(category, reason, condition) == grade


def test_every_resolved_return_gets_exactly_one_grade_including_liquidate(mock):
    env = build_env(mock)
    picks = [
        ("Fashion", "changed_mind", "tags_intact", "resell"),
        ("Electronics", "defective_damaged", "opened", "refurbish"),
        ("Fashion", "defective_damaged", "opened", "liquidate"),
        ("Home", "wrong_item", "unopened", "resell"),
        ("Beauty", "defective_damaged", "opened", "liquidate"),
    ]
    used: set[str] = set()
    expected = {}
    for i, (cat, reason, cond, grade) in enumerate(picks):
        order = next(
            o
            for o in find_orders(
                lambda r, cat=cat: r["category"] == cat
                and r["seller_type"] == "first_party"
                and int(r["amount_inr"]) <= 5000,
                50,
            )
            if o["order_id"] not in used
        )
        used.add(order["order_id"])
        cid = f"RET-91{i:02d}"
        env.add(make_case(order, case_id=cid, reason=reason, condition=cond))
        expected[cid] = grade
        rtype = "exchange" if i == 3 else "refund"  # exchanges are resolved returns too
        case = env.runner.start(cid, rtype)
        assert case.status == CaseStatus.APPROVED, (cid, case.status, case.eligibility)
    env.booker.wait()
    assert mock.state()["restock_records"] == len(picks)
    for cid, grade in expected.items():
        assert env.store.get(cid).logistics.restock_grade == grade
    assert "liquidate" in expected.values()


def test_refused_and_rejected_returns_get_no_grade(env, cheap_order, pricey_order):
    env.add(make_case(cheap_order, case_id="RET-9201", days=400))  # outside every window
    env.runner.start("RET-9201", "refund")
    env.add(make_case(pricey_order, case_id="RET-9202"))
    env.runner.start("RET-9202", "refund")
    env.runner.resume("RET-9202", {"decision": "reject", "by": "Meera", "reason": "No"})
    assert env.mock.state()["restock_records"] == 0


def test_a_flaky_warehouse_is_retried_by_the_node(mock, cheap_order):
    """Node-level retry: two transient WMS errors, then success, still one grade."""
    from app.clients.wms import WmsClient

    class Flaky(WmsClient):
        calls = 0

        def post_restock_grade(self, *a, **k):
            Flaky.calls += 1
            if Flaky.calls <= 2:
                raise httpx.ConnectError("wms down")
            return super().post_restock_grade(*a, **k)

    env = build_env(mock)
    env.services.wms = Flaky(base_url=mock.url, api_key=KEY)
    env.add(make_case(cheap_order))
    case = env.runner.start("RET-9001", "refund")
    assert case.logistics.restock_grade == "resell"
    assert mock.state()["restock_records"] == 1 and Flaky.calls == 3
