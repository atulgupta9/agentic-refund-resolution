#!/usr/bin/env python3
"""CartNova mock enterprise APIs for the G2 Retail returns agent.

Serves the systems named in the case study:
  OMS (orders), CRM (customer history), fraud score, Payments/Refunds,
  WMS (restock grades), reverse logistics (slots and pickups).

Standard library only, so it runs without pip installs.
Data: data_policies_synthetic/data/*.csv, plus mock_api/demo_overlay.json
for the prototype's demo customer and orders.

Ground-truth columns (*_gt, abuse_label, expected_route) are never returned,
so the system under test cannot read the answers it is evaluated on.

Run:   python3 mock_api/server.py --port 8080
Auth:  header X-API-Key (env MOCK_API_KEY, default 'mock-local-key').
       /health needs no key.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
import threading
import time
import traceback
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = HERE.parent / "data_policies_synthetic" / "data"
DEFAULT_OVERLAY = HERE / "demo_overlay.json"

HIDDEN_FIELDS = {
    "reason_label_gt", "eligibility_gt", "clause_id_gt", "window_days_gt",
    "policy_version_gt", "overlay_id_gt", "abuse_label", "abuse_type", "expected_route",
}
REFUND_SETTLE_SECONDS = 2.0   # refund moves processing -> succeeded after this
PICKUP_BOOK_SECONDS = 2.0     # pickup moves pending -> booked after this
FRAUD_LOW, FRAUD_HIGH = 0.35, 0.65
GRADES = ("resell", "refurbish", "liquidate")
SLOTS = {
    "PU-1": {"slot_id": "PU-1", "mode": "pickup", "label": "Tue, 1 Dec, 10 am to 12 pm"},
    "PU-2": {"slot_id": "PU-2", "mode": "pickup", "label": "Tue, 1 Dec, 2 pm to 6 pm"},
    "ST-1": {"slot_id": "ST-1", "mode": "store", "label": "Drop at any CartNova store within 7 days"},
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fingerprint(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def _public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k not in HIDDEN_FIELDS}


def _int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _band(score: float) -> str:
    if score >= FRAUD_HIGH:
        return "high"
    if score >= FRAUD_LOW:
        return "medium"
    return "low"


def _read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _out_refund(r: dict) -> dict:
    settled = time.monotonic() - r["_t"] >= REFUND_SETTLE_SECONDS
    return {
        "refund_id": r["refund_id"], "order_id": r["order_id"], "amount_inr": r["amount_inr"],
        "status": "succeeded" if settled else "processing", "created_at": r["created_at"],
    }


def _out_pickup(p: dict) -> dict:
    base = {k: v for k, v in p.items() if not k.startswith("_")}
    if p["mode"] == "store":
        return {**base, "status": "drop_code_issued", "drop_code": p["pickup_id"][-6:]}
    booked = time.monotonic() - p["_t"] >= PICKUP_BOOK_SECONDS
    return {**base, "status": "booked" if booked else "pending"}


class Store:
    """All mock state. Reference data is read-only; transactions reset on /mock/reset."""

    def __init__(self, data_dir: Path = DEFAULT_DATA_DIR, overlay_path: Path = DEFAULT_OVERLAY):
        self.lock = threading.RLock()
        self.customers: dict[str, dict] = {}
        self.returns: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.overlay_loaded = False
        self._load(Path(data_dir), Path(overlay_path))
        self.reset_transactions()

    def _load(self, data_dir: Path, overlay_path: Path) -> None:
        for row in _read_csv(data_dir / "customers.csv"):
            self.customers[row["customer_id"]] = row
        for row in _read_csv(data_dir / "returns.csv"):
            self.returns[row["return_id"]] = row
        for row in _read_csv(data_dir / "orders.csv"):
            row["amount_inr"] = _int(row["amount_inr"])
            self.orders[row["order_id"]] = row
        if overlay_path.exists():
            overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
            for c in overlay.get("customers", []):
                self.customers[c["customer_id"]] = {**self.customers.get(c["customer_id"], {}), **c}
            for o in overlay.get("orders", []):
                o["amount_inr"] = _int(o["amount_inr"])
                self.orders[o["order_id"]] = o   # overlay replaces a CSV row with the same ID
            self.overlay_loaded = True
        self.orders_by_customer: dict[str, list[dict]] = defaultdict(list)
        for o in self.orders.values():
            self.orders_by_customer[o["customer_id"]].append(o)
        self.returns_by_customer: dict[str, list[dict]] = defaultdict(list)
        for r in self.returns.values():
            self.returns_by_customer[r["customer_id"]].append(r)

    # ---- transaction state -------------------------------------------------
    def reset_transactions(self) -> None:
        with self.lock:
            self.refunds: dict[str, dict] = {}
            self.credits: dict[str, dict] = {}
            self.pickups: dict[str, dict] = {}
            self.restock: dict[str, dict] = {}
            self.exchanges: dict[str, dict] = {}   # keyed by return_id, one exchange per return
            self.idem: dict[tuple, dict] = {}
            self.timeout_armed = False

    def state(self) -> dict:
        with self.lock:
            return {
                "payments_timeout_armed": self.timeout_armed,
                "refunds": len(self.refunds), "credits": len(self.credits),
                "exchanges": len(self.exchanges),
                "pickups": len(self.pickups), "restock_records": len(self.restock),
                "orders": len(self.orders), "customers": len(self.customers),
                "returns": len(self.returns), "overlay_loaded": self.overlay_loaded,
            }

    def set_timeout(self, armed: bool) -> None:
        with self.lock:
            self.timeout_armed = armed

    # ---- OMS ---------------------------------------------------------------
    def customer_orders(self, cid: str, status: str | None) -> list[dict]:
        if cid not in self.customers:
            raise ApiError(404, "customer_not_found", f"Unknown customer {cid}")
        rows = [o for o in self.orders_by_customer.get(cid, []) if status is None or o["status"] == status]
        rows.sort(key=lambda o: o["order_date"], reverse=True)
        return [_public(o) for o in rows]

    def order(self, oid: str) -> dict:
        o = self.orders.get(oid)
        if o is None:
            raise ApiError(404, "order_not_found", f"Unknown order {oid}")
        return _public(o)

    def create_exchange(self, body: dict) -> tuple[int, dict]:
        """Replacement order for an exchange. One per return: a repeat returns the first (200)."""
        with self.lock:
            rid, oid = body.get("return_id"), body.get("order_id")
            if not rid:
                raise ApiError(422, "return_id_required", "return_id is required")
            if oid not in self.orders:
                raise ApiError(404, "order_not_found", f"Unknown order {oid}")
            existing = self.exchanges.get(rid)
            if existing is not None:
                if existing["order_id"] != oid:
                    raise ApiError(409, "exchange_conflict", f"Return {rid} already has an exchange for another order")
                return 200, existing
            ex = {"exchange_id": "EXC-" + uuid.uuid4().hex[:10].upper(), "return_id": rid, "order_id": oid,
                  "status": "created", "created_at": _now_iso()}
            self.exchanges[rid] = ex
            return 201, ex

    def slots(self, oid: str, mode: str | None) -> list[dict]:
        if oid not in self.orders:
            raise ApiError(404, "order_not_found", f"Unknown order {oid}")
        return [s for s in SLOTS.values() if mode is None or s["mode"] == mode]

    # ---- CRM ---------------------------------------------------------------
    def customer_profile(self, cid: str) -> dict:
        c = self.customers.get(cid)
        if c is None:
            raise ApiError(404, "customer_not_found", f"Unknown customer {cid}")
        history = sorted(self.returns_by_customer.get(cid, []), key=lambda r: r["request_date"], reverse=True)
        return {
            "customer_id": cid, "name": c.get("name"), "zone": c.get("zone"),
            "city_tier": c.get("city_tier"), "segment": c.get("segment"),
            "member_since": c.get("member_since"),
            "returns_last_90d": _int(c.get("returns_last_90d")),
            "orders_last_12m": _int(c.get("orders_last_12m")),
            "returns_total": _int(c.get("returns_total")),
            "return_history": [
                {
                    "return_id": r["return_id"], "order_id": r["order_id"],
                    "request_date": r["request_date"], "reason_text": r["reason_text"],
                    "requested_resolution": r["requested_resolution"],
                    "historical_decision": r.get("historical_decision"),
                    "refund_days": r.get("refund_days"),
                }
                for r in history
            ],
        }

    # ---- Fraud score -------------------------------------------------------
    def fraud_score(self, body: dict) -> dict:
        rid = body.get("return_id")
        if rid and rid in self.returns:
            r = self.returns[rid]
            return {"return_id": rid, "score": round(float(r["fraud_score"]), 2),
                    "band": r["fraud_band"], "source": "dataset"}
        amount = float(body.get("amount_inr") or 0)
        if amount <= 0:
            raise ApiError(422, "amount_required", "amount_inr is required when return_id is not in the dataset")
        # Heuristic stand-in for a return the dataset has not scored. Source is reported as 'heuristic'.
        z = -3.0
        z += 0.33 * min(_int(body.get("returns_90d")), 12)
        z += 0.00007 * min(amount, 40000)
        if body.get("claimed_item_missing"):
            z += 2.6
        if body.get("declared_condition") == "worn":
            z += 0.4
        photos = _int(body.get("photo_count"))
        if photos == 0 and body.get("reason") in ("defective_damaged", "item_missing"):
            z += 0.6
        if photos > 0 and body.get("photo_quality") not in (None, "", "ok"):
            z += 0.35
        score = round(1 / (1 + math.exp(-z)), 2)
        return {"return_id": rid, "score": score, "band": _band(score), "source": "heuristic"}

    # ---- Payments ----------------------------------------------------------
    def _idem_check(self, scope: str, key: str | None, fp: str) -> dict | None:
        if not key:
            raise ApiError(400, "idempotency_key_required", "Idempotency-Key header is required for money movements")
        rec = self.idem.get((scope, key))
        if rec is not None and rec["fp"] != fp:
            raise ApiError(409, "idempotency_conflict", "This Idempotency-Key was used with a different request body")
        return rec

    def create_refund(self, key: str | None, body: dict) -> tuple[int, dict]:
        with self.lock:
            fp = _fingerprint(body)
            rec = self._idem_check("refund", key, fp)
            if rec is not None:
                return 200, rec["body"]   # replay: same key, same body, no second refund
            oid, amount, token = body.get("order_id"), body.get("amount_inr"), body.get("payment_token")
            o = self.orders.get(oid)
            if o is None:
                raise ApiError(404, "order_not_found", f"Unknown order {oid}")
            if not isinstance(amount, int) or isinstance(amount, bool) or not 0 < amount <= o["amount_inr"]:
                raise ApiError(422, "amount_out_of_range", f"amount_inr must be between 1 and {o['amount_inr']}")
            if token != o["payment_token"]:
                raise ApiError(422, "payment_token_mismatch", "payment_token does not belong to this order")
            refund = {"refund_id": "RFD-" + uuid.uuid4().hex[:10].upper(), "order_id": oid,
                      "amount_inr": amount, "created_at": _now_iso(), "_t": time.monotonic()}
            self.refunds[refund["refund_id"]] = refund
            out = _out_refund(refund)
            self.idem[("refund", key)] = {"fp": fp, "body": out}
            if self.timeout_armed:
                # The refund was recorded but the response was lost. A retry with the same key must replay it.
                self.timeout_armed = False
                raise ApiError(504, "gateway_timeout",
                               "Payments partner did not respond in time. Retry with the same Idempotency-Key.")
            return 201, out

    def get_refund(self, rid: str) -> dict:
        r = self.refunds.get(rid)
        if r is None:
            raise ApiError(404, "refund_not_found", f"Unknown refund {rid}")
        return _out_refund(r)

    def create_credit(self, key: str | None, body: dict) -> tuple[int, dict]:
        with self.lock:
            fp = _fingerprint(body)
            rec = self._idem_check("credit", key, fp)
            if rec is not None:
                return 200, rec["body"]
            oid, amount = body.get("order_id"), body.get("amount_inr")
            o = self.orders.get(oid)
            if o is None:
                raise ApiError(404, "order_not_found", f"Unknown order {oid}")
            if not isinstance(amount, int) or isinstance(amount, bool) or not 0 < amount <= o["amount_inr"]:
                raise ApiError(422, "amount_out_of_range", f"amount_inr must be between 1 and {o['amount_inr']}")
            credit = {"credit_id": "CRD-" + uuid.uuid4().hex[:10].upper(), "order_id": oid,
                      "amount_inr": amount, "status": "issued", "created_at": _now_iso()}
            self.credits[credit["credit_id"]] = credit
            self.idem[("credit", key)] = {"fp": fp, "body": credit}
            return 201, credit

    # ---- WMS ---------------------------------------------------------------
    def create_restock(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            rid, grade = body.get("return_id"), body.get("grade")
            if not rid:
                raise ApiError(422, "return_id_required", "return_id is required")
            if grade not in GRADES:
                raise ApiError(422, "invalid_grade", f"grade must be one of {', '.join(GRADES)}")
            existing = self.restock.get(rid)
            if existing is not None:
                if existing["grade"] != grade:
                    raise ApiError(409, "restock_conflict", f"Return {rid} already graded {existing['grade']}")
                return 200, existing
            rec = {"restock_id": "RST-" + uuid.uuid4().hex[:10].upper(), "return_id": rid,
                   "sku": body.get("sku"), "grade": grade, "status": "received", "created_at": _now_iso()}
            self.restock[rid] = rec
            return 201, rec

    # ---- Reverse logistics -------------------------------------------------
    def create_pickup(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            rid, oid, slot_id = body.get("return_id"), body.get("order_id"), body.get("slot_id")
            if not rid:
                raise ApiError(422, "return_id_required", "return_id is required")
            if oid not in self.orders:
                raise ApiError(404, "order_not_found", f"Unknown order {oid}")
            slot = SLOTS.get(slot_id)
            if slot is None:
                raise ApiError(422, "slot_not_found", f"Unknown slot {slot_id}")
            if any(p["return_id"] == rid for p in self.pickups.values()):
                raise ApiError(409, "pickup_exists", f"Return {rid} already has a pickup or drop booked")
            p = {"pickup_id": "PKP-" + uuid.uuid4().hex[:10].upper(), "return_id": rid, "order_id": oid,
                 "slot_id": slot_id, "mode": slot["mode"], "label": slot["label"],
                 "created_at": _now_iso(), "_t": time.monotonic()}
            self.pickups[p["pickup_id"]] = p
            return 202, _out_pickup(p)

    def get_pickup(self, pid: str) -> dict:
        p = self.pickups.get(pid)
        if p is None:
            raise ApiError(404, "pickup_not_found", f"Unknown pickup {pid}")
        return _out_pickup(p)


def dispatch(store: Store, method: str, path: str, query: dict, headers, body: dict) -> tuple[int, dict]:
    parts = [p for p in path.split("/") if p]
    if method == "GET" and path == "/health":
        return 200, {"status": "ok", "overlay_loaded": store.overlay_loaded}
    if method == "GET" and len(parts) == 4 and parts[:2] == ["oms", "customers"] and parts[3] == "orders":
        status = query.get("status", [None])[0]
        return 200, {"customer_id": parts[2], "orders": store.customer_orders(parts[2], status)}
    if method == "GET" and len(parts) == 3 and parts[:2] == ["oms", "orders"]:
        return 200, store.order(parts[2])
    if method == "POST" and path == "/oms/exchanges":
        return store.create_exchange(body)
    if method == "GET" and len(parts) == 3 and parts[:2] == ["crm", "customers"]:
        return 200, store.customer_profile(parts[2])
    if method == "POST" and path == "/fraud/score":
        return 200, store.fraud_score(body)
    if method == "POST" and path == "/payments/refunds":
        return store.create_refund(headers.get("Idempotency-Key"), body)
    if method == "GET" and len(parts) == 3 and parts[:2] == ["payments", "refunds"]:
        return 200, store.get_refund(parts[2])
    if method == "POST" and path == "/payments/credits":
        return store.create_credit(headers.get("Idempotency-Key"), body)
    if method == "POST" and path == "/wms/restock-grades":
        return store.create_restock(body)
    if method == "GET" and path == "/logistics/slots":
        oid = query.get("order_id", [None])[0]
        mode = query.get("mode", [None])[0]
        return 200, {"order_id": oid, "slots": store.slots(oid, mode)}
    if method == "POST" and path == "/logistics/pickups":
        return store.create_pickup(body)
    if method == "GET" and len(parts) == 3 and parts[:2] == ["logistics", "pickups"]:
        return 200, store.get_pickup(parts[2])
    if method == "GET" and path == "/mock/state":
        return 200, store.state()
    if method == "POST" and path == "/mock/control/payments-timeout":
        store.set_timeout(bool(body.get("armed")))
        return 200, store.state()
    if method == "POST" and path == "/mock/reset":
        store.reset_transactions()
        return 200, store.state()
    raise ApiError(404, "not_found", f"No route for {method} {path}")


class Handler(BaseHTTPRequestHandler):
    server_version = "CartNovaMock/1.0"

    def log_message(self, fmt, *args):   # request logging is done in _respond, without bodies or headers
        pass

    def _respond(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        sys.stderr.write(f"{self.command} {urlparse(self.path).path} {status}\n")

    def _handle(self, method: str) -> None:
        try:
            url = urlparse(self.path)
            path = url.path.rstrip("/") or "/"
            if path != "/health" and self.headers.get("X-API-Key") != self.server.api_key:
                raise ApiError(401, "unauthorized", "Missing or invalid X-API-Key")
            body: dict = {}
            length = _int(self.headers.get("Content-Length"))
            if length:
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise ApiError(400, "invalid_json", "Body must be JSON")
                if not isinstance(body, dict):
                    raise ApiError(400, "invalid_json", "Body must be a JSON object")
            status, payload = dispatch(self.server.store, method, path, parse_qs(url.query), self.headers, body)
        except ApiError as e:
            status, payload = e.status, {"error": e.code, "message": e.message}
        except Exception:
            traceback.print_exc()
            status, payload = 500, {"error": "internal_error", "message": "Mock API failed"}
        self._respond(status, payload)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")


def make_server(host: str = "127.0.0.1", port: int = 8080, api_key: str | None = None,
                data_dir: Path = DEFAULT_DATA_DIR, overlay: Path = DEFAULT_OVERLAY) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.store = Store(data_dir, overlay)
    srv.api_key = api_key or os.environ.get("MOCK_API_KEY", "mock-local-key")
    return srv


def main() -> None:
    ap = argparse.ArgumentParser(description="CartNova mock enterprise APIs")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--data-dir", default=os.environ.get("MOCK_DATA_DIR", str(DEFAULT_DATA_DIR)))
    args = ap.parse_args()
    srv = make_server(args.host, args.port, data_dir=Path(args.data_dir))
    print(f"CartNova mock API on http://{args.host}:{srv.server_address[1]} "
          f"(overlay={'yes' if srv.store.overlay_loaded else 'no'})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
