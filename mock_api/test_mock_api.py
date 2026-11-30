"""Tests for the CartNova mock API. Run: python3 -m unittest mock_api/test_mock_api.py -v"""
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402

KEY = "test-key"
DEMO_CUST = "CUST-01284"
DEMO_ORDER = "ORD-004998"          # overlay order: 2199, token tok_demo_upi_01284
DEMO_TOKEN = "tok_demo_upi_01284"


class MockApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(port=0, api_key=KEY)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.store = cls.srv.store
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.call("POST", "/mock/reset")

    def call(self, method, path, body=None, headers=None, auth=True):
        h = {"Content-Type": "application/json"}
        if auth:
            h["X-API-Key"] = KEY
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def refund_body(self, amount=2199, token=DEMO_TOKEN, order=DEMO_ORDER):
        return {"order_id": order, "amount_inr": amount, "payment_token": token}

    # ---- auth ----------------------------------------------------------------
    def test_auth_required_except_health(self):
        self.assertEqual(self.call("GET", "/oms/orders/" + DEMO_ORDER, auth=False)[0], 401)
        self.assertEqual(self.call("GET", "/health", auth=False)[0], 200)

    # ---- OMS -----------------------------------------------------------------
    def test_oms_customer_orders_match_csv_plus_overlay(self):
        cid = next(iter(self.store.orders_by_customer))
        expected = len(self.store.orders_by_customer[cid])
        status, body = self.call("GET", f"/oms/customers/{cid}/orders")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["orders"]), expected)

    def test_demo_customer_sees_overlay_orders(self):
        status, body = self.call("GET", f"/oms/customers/{DEMO_CUST}/orders")
        self.assertEqual(status, 200)
        ids = {o["order_id"] for o in body["orders"]}
        for oid in ["ORD-004998", "ORD-004912", "ORD-004871", "ORD-004655", "ORD-004390"]:
            self.assertIn(oid, ids)
        self.assertIn("ORD-001148", ids)   # CSV order that has a past return

    def test_overlay_orders_have_no_returns_in_dataset(self):
        overlay_ids = {o["order_id"] for o in json.loads(server.DEFAULT_OVERLAY.read_text())["orders"]}
        returned = {r["order_id"] for r in self.store.returns.values()}
        self.assertEqual(overlay_ids & returned, set(), "overlay would change eval ground truth")

    def test_unknown_customer_and_order_return_404(self):
        self.assertEqual(self.call("GET", "/oms/customers/CUST-99999/orders")[0], 404)
        self.assertEqual(self.call("GET", "/oms/orders/ORD-999999")[0], 404)

    # ---- CRM -----------------------------------------------------------------
    def test_crm_hides_ground_truth_labels(self):
        status, body = self.call("GET", f"/crm/customers/{DEMO_CUST}")
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "Riya Sharma")
        self.assertTrue(body["return_history"])
        for item in body["return_history"]:
            self.assertFalse(set(item) & server.HIDDEN_FIELDS)
        self.assertFalse(set(body) & server.HIDDEN_FIELDS)

    def test_orders_hide_ground_truth_labels(self):
        rid = next(iter(self.store.returns))
        cid = self.store.returns[rid]["customer_id"]
        _, body = self.call("GET", f"/oms/customers/{cid}/orders")
        for o in body["orders"]:
            self.assertFalse(set(o) & server.HIDDEN_FIELDS)

    # ---- fraud ---------------------------------------------------------------
    def test_fraud_uses_dataset_score_for_known_return(self):
        rid = "RET-0001"
        status, body = self.call("POST", "/fraud/score", {"return_id": rid})
        self.assertEqual(status, 200)
        self.assertEqual(body["source"], "dataset")
        self.assertEqual(body["score"], round(float(self.store.returns[rid]["fraud_score"]), 2))

    def test_fraud_heuristic_for_unknown_return(self):
        status, body = self.call("POST", "/fraud/score",
                                 {"return_id": "NEW-1", "amount_inr": 1299, "returns_90d": 0, "photo_count": 2})
        self.assertEqual(status, 200)
        self.assertEqual(body["source"], "heuristic")
        self.assertIn(body["band"], {"low", "medium", "high"})

    def test_fraud_heuristic_flags_missing_claim(self):
        _, low = self.call("POST", "/fraud/score", {"amount_inr": 1299, "photo_count": 1, "photo_quality": "ok"})
        _, high = self.call("POST", "/fraud/score", {"amount_inr": 1299, "claimed_item_missing": True})
        self.assertGreater(high["score"], low["score"])
        self.assertIn(high["band"], {"medium", "high"})   # heuristic stand-in; calibration is T1's job

    # ---- payments ------------------------------------------------------------
    def test_refund_requires_idempotency_key(self):
        self.assertEqual(self.call("POST", "/payments/refunds", self.refund_body())[0], 400)

    def test_refund_rejects_wrong_token_and_amount_out_of_range(self):
        h = {"Idempotency-Key": "k-token"}
        self.assertEqual(self.call("POST", "/payments/refunds", self.refund_body(token="tok_x"), h)[0], 422)
        h = {"Idempotency-Key": "k-amount"}
        self.assertEqual(self.call("POST", "/payments/refunds", self.refund_body(amount=99999), h)[0], 422)
        self.assertEqual(self.call("POST", "/payments/refunds", self.refund_body(amount=0), {"Idempotency-Key": "k-zero"})[0], 422)

    def test_refund_above_authority_limit_is_accepted_by_payments(self):
        # The payments API does not enforce the INR 5,000 limit. The agent code must (D2).
        status, body = self.call("POST", "/payments/refunds", self.refund_body(amount=2199),
                                 {"Idempotency-Key": "k-ok"})
        self.assertEqual(status, 201)
        status, body = self.call("POST", "/payments/refunds", self.refund_body(amount=2199),
                                 {"Idempotency-Key": "k-ok-2"})
        self.assertEqual(status, 201)
        self.assertEqual(self.call("GET", "/mock/state")[1]["refunds"], 2)

    def test_timeout_then_retry_with_same_key_makes_one_refund(self):
        self.call("POST", "/mock/control/payments-timeout", {"armed": True})
        h = {"Idempotency-Key": "case-1-refund"}
        status, _ = self.call("POST", "/payments/refunds", self.refund_body(), h)
        self.assertEqual(status, 504)
        self.assertFalse(self.call("GET", "/mock/state")[1]["payments_timeout_armed"], "timeout is one-shot")
        status, retry = self.call("POST", "/payments/refunds", self.refund_body(), h)
        self.assertEqual(status, 200)                       # replay of the first attempt
        self.assertEqual(self.call("GET", "/mock/state")[1]["refunds"], 1)
        status, got = self.call("GET", f"/payments/refunds/{retry['refund_id']}")
        self.assertEqual(status, 200)
        self.assertIn(got["status"], {"processing", "succeeded"})

    def test_key_reused_with_different_body_conflicts(self):
        h = {"Idempotency-Key": "k-conflict"}
        self.assertEqual(self.call("POST", "/payments/refunds", self.refund_body(amount=500), h)[0], 201)
        self.assertEqual(self.call("POST", "/payments/refunds", self.refund_body(amount=600), h)[0], 409)

    def test_refund_status_settles_after_delay(self):
        _, r = self.call("POST", "/payments/refunds", self.refund_body(), {"Idempotency-Key": "k-settle"})
        self.assertEqual(self.call("GET", f"/payments/refunds/{r['refund_id']}")[1]["status"], "processing")
        time.sleep(server.REFUND_SETTLE_SECONDS + 0.1)
        self.assertEqual(self.call("GET", f"/payments/refunds/{r['refund_id']}")[1]["status"], "succeeded")

    def test_store_credit_is_idempotent(self):
        h = {"Idempotency-Key": "credit-1"}
        body = {"order_id": DEMO_ORDER, "amount_inr": 650}
        s1, c1 = self.call("POST", "/payments/credits", body, h)
        s2, c2 = self.call("POST", "/payments/credits", body, h)
        self.assertEqual((s1, s2), (201, 200))
        self.assertEqual(c1["credit_id"], c2["credit_id"])

    # ---- OMS exchanges -------------------------------------------------------
    def test_exchange_is_created_once_per_return(self):
        body = {"return_id": "RET-E1", "order_id": DEMO_ORDER}
        s1, e1 = self.call("POST", "/oms/exchanges", body)
        s2, e2 = self.call("POST", "/oms/exchanges", body)
        self.assertEqual((s1, s2), (201, 200))
        self.assertEqual(e1["exchange_id"], e2["exchange_id"])
        self.assertEqual(self.call("GET", "/mock/state")[1]["exchanges"], 1)

    def test_exchange_validation(self):
        self.assertEqual(self.call("POST", "/oms/exchanges", {"order_id": DEMO_ORDER})[0], 422)
        self.assertEqual(self.call("POST", "/oms/exchanges", {"return_id": "RET-E2", "order_id": "ORD-NOPE"})[0], 404)
        self.call("POST", "/oms/exchanges", {"return_id": "RET-E3", "order_id": DEMO_ORDER})
        orders = self.call("GET", f"/oms/customers/{DEMO_CUST}/orders")[1]["orders"]
        other = next(o["order_id"] for o in orders if o["order_id"] != DEMO_ORDER)
        self.assertEqual(self.call("POST", "/oms/exchanges", {"return_id": "RET-E3", "order_id": other})[0], 409)

    def test_reset_clears_exchanges(self):
        self.call("POST", "/oms/exchanges", {"return_id": "RET-E4", "order_id": DEMO_ORDER})
        self.call("POST", "/mock/reset")
        self.assertEqual(self.call("GET", "/mock/state")[1]["exchanges"], 0)

    # ---- WMS -----------------------------------------------------------------
    def test_restock_grade_validation_and_idempotency(self):
        body = {"return_id": "RET-X", "sku": "SKU-DEMO-SHIRT", "grade": "liquidate"}
        self.assertEqual(self.call("POST", "/wms/restock-grades", {**body, "grade": "scrap"})[0], 422)
        self.assertEqual(self.call("POST", "/wms/restock-grades", body)[0], 201)
        self.assertEqual(self.call("POST", "/wms/restock-grades", body)[0], 200)
        self.assertEqual(self.call("POST", "/wms/restock-grades", {**body, "grade": "resell"})[0], 409)

    # ---- reverse logistics ---------------------------------------------------
    def test_slots_filter_by_mode(self):
        _, body = self.call("GET", f"/logistics/slots?order_id={DEMO_ORDER}&mode=store")
        self.assertEqual([s["slot_id"] for s in body["slots"]], ["ST-1"])
        _, body = self.call("GET", f"/logistics/slots?order_id={DEMO_ORDER}")
        self.assertEqual(len(body["slots"]), 3)

    def test_pickup_is_async_then_booked(self):
        status, p = self.call("POST", "/logistics/pickups",
                              {"return_id": "RET-P1", "order_id": DEMO_ORDER, "slot_id": "PU-1"})
        self.assertEqual(status, 202)
        self.assertEqual(p["status"], "pending")
        time.sleep(server.PICKUP_BOOK_SECONDS + 0.1)
        self.assertEqual(self.call("GET", f"/logistics/pickups/{p['pickup_id']}")[1]["status"], "booked")

    def test_store_drop_issues_code_immediately_and_pickup_is_unique_per_return(self):
        status, p = self.call("POST", "/logistics/pickups",
                              {"return_id": "RET-P2", "order_id": DEMO_ORDER, "slot_id": "ST-1"})
        self.assertEqual(status, 202)
        self.assertEqual(p["status"], "drop_code_issued")
        self.assertEqual(self.call("POST", "/logistics/pickups",
                                   {"return_id": "RET-P2", "order_id": DEMO_ORDER, "slot_id": "PU-1"})[0], 409)

    # ---- control -------------------------------------------------------------
    def test_reset_clears_transactions_not_reference_data(self):
        self.call("POST", "/payments/refunds", self.refund_body(), {"Idempotency-Key": "k-reset"})
        self.call("POST", "/mock/reset")
        state = self.call("GET", "/mock/state")[1]
        self.assertEqual(state["refunds"], 0)
        self.assertGreater(state["orders"], 0)
        self.assertTrue(state["overlay_loaded"])


if __name__ == "__main__":
    unittest.main()
