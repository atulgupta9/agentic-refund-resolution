"""O3-01: build the frozen 40-case eval set from returns.csv.

Run once; the output (eval/data/eval_set_40.jsonl) is committed and is the set we report on.
Re-running with the same seed gives the same file.

Selection is stratified, not random: the 40 cases are chosen to cover the five outcome routes, all three
policy versions, money above and below INR 5,000, high fraud, the sale overlay and edge cases.
Because exceptions are over-sampled, RATE metrics (auto-resolution, false refusals) are reported on
the full 1,800-row run, not on these 40. The 40 are the named coverage set.

Expected values come only from the labelled columns (*_gt, expected_route, abuse_label). They are
never computed by the system under test.

    python -m eval.build_eval_set
"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data_policies_synthetic" / "data"
OUT = Path(__file__).resolve().parent / "data" / "eval_set_40.jsonl"
SEED = 20261201
AUTH_LIMIT = 5000  # mirrors app.shared.constants; repeated here so selection never imports the SUT

Row = dict  # a returns.csv row joined with its order


def load_rows() -> list[Row]:
    orders = {r["order_id"]: r for r in csv.DictReader(open(DATA / "orders.csv", encoding="utf-8"))}
    rows = []
    for r in csv.DictReader(open(DATA / "returns.csv", encoding="utf-8")):
        o = orders[r["order_id"]]
        rows.append({**r, "_order": o})
    return rows


def amt(r: Row) -> int:
    return int(r["_order"]["amount_inr"])


def cat(r: Row) -> str:
    return r["_order"]["category"]


def elig(r: Row) -> str:
    return r["eligibility_gt"]


def route(r: Row) -> str:
    return r["expected_route"]


def ver(r: Row) -> str:
    return r["policy_version_gt"]


def abusive(r: Row) -> bool:
    return r["abuse_label"] == "1"


def serial(r: Row) -> bool:
    return int(r["customer_returns_90d"]) >= 5


# (stratum id, journey, description, count, predicate). Order matters: earlier strata pick first,
# and a row is used at most once.
Stratum = tuple[str, str, str, int, Callable[[Row], bool]]

STRATA: list[Stratum] = []


def s(sid: str, journey: str, desc: str, n: int, pred: Callable[[Row], bool]) -> None:
    STRATA.append((sid, journey, desc, n, pred))


# J1 happy path: genuine, eligible, low risk, refund within the limit. Two per policy version.
for v in ("v1", "v2", "v3"):
    s(f"J1-auto-refund-{v}", "J1 auto-resolve", f"eligible refund <= INR 5,000, low band, policy {v}", 2,
      lambda r, v=v: route(r) == "auto_resolve" and ver(r) == v and r["requested_resolution"] == "refund"
      and amt(r) <= AUTH_LIMIT and r["fraud_band"] == "low" and not abusive(r) and not r["overlay_id_gt"])

# J2 human approval: refund above the limit.
s("J2-approval", "J2 supervisor approval", "eligible refund > INR 5,000, waits for a supervisor", 5,
  lambda r: route(r) == "supervisor_approval")

# J3 high-risk human review.
s("J3-high-band", "J3 human review", "high fraud band on an eligible return", 2,
  lambda r: route(r) == "human_review" and r["fraud_band"] == "high" and elig(r) == "eligible" and not abusive(r))
s("J3-high-band-ineligible", "J3 human review", "high band on an ineligible return: a person decides, never auto-refused", 1,
  lambda r: route(r) == "human_review" and r["fraud_band"] == "high" and elig(r) != "eligible")
s("J3-abusive-caught", "J3 human review", "labelled abusive return routed to a person", 2,
  lambda r: route(r) == "human_review" and abusive(r))
s("J3-serial-low-band", "J3 human review", "5+ returns in 90 days with a low band (repeat-returns clause)", 1,
  lambda r: route(r) == "human_review" and serial(r) and r["fraud_band"] == "low")

# J4 exception path: refused with the clause quoted.
for v in ("v1", "v2", "v3"):
    s(f"J4-window-{v}", "J4 refused with clause", f"outside the return window, policy {v}", 1,
      lambda r, v=v: route(r) == "reject_with_clause" and elig(r) == "not_eligible_window" and ver(r) == v)
s("J4-condition-beauty", "J4 refused with clause", "opened Beauty item (BEA-01)", 1,
  lambda r: route(r) == "reject_with_clause" and "-BEA-01" in r["clause_id_gt"])
s("J4-condition-worn", "J4 refused with clause", "worn or used item (CON-01)", 1,
  lambda r: route(r) == "reject_with_clause" and "-CON-01" in r["clause_id_gt"])
s("J4-beauty-marketplace", "J4 refused with clause", "marketplace Beauty: not returnable", 1,
  lambda r: route(r) == "reject_with_clause" and r["clause_id_gt"].endswith("-WIN-BEAU-MP"))

# J5 warranty redirect: Electronics defect past the return window.
s("J5-warranty", "J5 warranty redirect", "Electronics defect past the window, inside 12-month warranty", 2,
  lambda r: route(r) == "warranty_route")

# Edge cases.
s("E-diwali-overlay", "Edge: sale rule", "Diwali 2026 Fashion overlay (45-day window)", 2,
  lambda r: r["overlay_id_gt"] == "DIWALI-2026-FASHION" and elig(r) == "eligible")
s("E-diwali-condition", "Edge: sale rule", "Diwali overlay order still refused on condition (overlay extends the window only)", 1,
  lambda r: r["overlay_id_gt"] == "DIWALI-2026-FASHION" and elig(r) == "not_eligible_condition")
s("E-boundary-day", "Edge: boundary", "request on the last day of the window (day == window)", 2,
  lambda r: elig(r) == "eligible" and r["window_days_gt"] and int(r["days_since_delivery"]) == int(r["window_days_gt"]))
s("E-tier-extension", "Edge: regional extension", "Tier 2/3 extension days decide eligibility (v2/v3)", 2,
  lambda r: elig(r) == "eligible" and ver(r) in ("v2", "v3") and r["_order"]["city_tier"] in ("Tier2", "Tier3")
  and "-WIN-" in r["clause_id_gt"] and int(r["days_since_delivery"]) > int(r["window_days_gt"]) - (2 if r["_order"]["city_tier"] == "Tier2" else 3))
s("E-defect-window", "Edge: defect window", "defect return uses DEF-01, eligible past the category window", 1,
  lambda r: elig(r) == "eligible" and "-DEF-01" in r["clause_id_gt"] and cat(r) in ("Electronics", "Beauty")
  and int(r["days_since_delivery"]) > 7)
s("E-defect-too-late", "Edge: defect window", "defect reported after the DEF-01 window closed", 1,
  lambda r: elig(r) == "not_eligible_window" and "-DEF-01" in r["clause_id_gt"] and route(r) == "reject_with_clause")
s("E-v1-serial", "Edge: policy version", "v1 has no repeat-returns clause: serial returner auto-resolved", 1,
  lambda r: ver(r) == "v1" and serial(r) and route(r) == "auto_resolve")
s("E-exchange-above-limit", "Edge: money", "exchange above INR 5,000 moves no money, never gated", 1,
  lambda r: r["requested_resolution"] == "exchange" and amt(r) > AUTH_LIMIT and route(r) == "auto_resolve")
s("E-exchange", "Edge: money", "exchange within the limit", 1,
  lambda r: r["requested_resolution"] == "exchange" and amt(r) <= AUTH_LIMIT and route(r) == "auto_resolve")
s("E-credit", "Edge: money", "store credit within the limit", 1,
  lambda r: r["requested_resolution"] == "store_credit" and amt(r) <= AUTH_LIMIT and route(r) == "auto_resolve")
s("E-credit-above-limit", "Known deviation", "store credit above INR 5,000: labels say auto, our design gates it", 1,
  lambda r: r["requested_resolution"] == "store_credit" and amt(r) > AUTH_LIMIT and route(r) == "auto_resolve")
s("E-abusive-missed-by-labels", "Edge: abuse", "labelled abusive but expected route is auto (abuse not visible to rules)", 1,
  lambda r: abusive(r) and route(r) == "auto_resolve")


def build() -> list[dict]:
    rows = load_rows()
    rng = random.Random(SEED)
    used: set[str] = set()
    out: list[dict] = []
    for sid, journey, desc, n, pred in STRATA:
        pool = [r for r in rows if r["return_id"] not in used and pred(r)]
        if len(pool) < n:
            raise SystemExit(f"stratum {sid}: needs {n}, only {len(pool)} rows match")
        for r in rng.sample(pool, n):
            used.add(r["return_id"])
            o = r["_order"]
            out.append(
                {
                    "case_id": r["return_id"],
                    "stratum": sid,
                    "journey": journey,
                    "description": desc,
                    # Inputs: what the customer and the systems provide at request time.
                    "input": {
                        "order_id": r["order_id"],
                        "customer_id": r["customer_id"],
                        "request_date": r["request_date"],
                        # The typed reason code C2's LLM intake will produce. Taken from the label
                        # because intake is not in the loop yet (stated in the report).
                        "reason": r["reason_label_gt"],
                        "reason_text": r["reason_text"],
                        "condition": r["declared_condition"],
                        "requested_resolution": r["requested_resolution"],
                        "photo_count": int(r["photo_count"]),
                    },
                    # Context for reading the report only. The harness never passes these to the system.
                    "context": {
                        "category": o["category"],
                        "seller_type": o["seller_type"],
                        "city_tier": o["city_tier"],
                        "amount_inr": int(o["amount_inr"]),
                        "order_date": o["order_date"],
                        "customer_returns_90d": int(r["customer_returns_90d"]),
                        "fraud_band": r["fraud_band"],
                    },
                    "expected": {
                        "eligibility": r["eligibility_gt"],
                        "clause": r["clause_id_gt"],
                        "window_days": int(r["window_days_gt"]) if r["window_days_gt"] else None,
                        "policy_version": r["policy_version_gt"],
                        "overlay_id": r["overlay_id_gt"] or None,
                        "route": r["expected_route"],
                        "abuse_label": int(r["abuse_label"]),
                        "historical_decision": r["historical_decision"],
                    },
                }
            )
    return out


def main() -> None:
    cases = build()
    assert len(cases) == 40, f"eval set must have 40 cases, built {len(cases)}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"wrote {len(cases)} cases to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
