"""Demo-day check: the five prototype orders for CUST-01284, run on the demo date through the real graph.

Answers integration-spec gap 4 (are the demo orders still inside their windows on 2 Dec?) and shows
what each rehearsed journey actually does in the backend, so the live demo matches the rehearsal.

    python -m eval.demo_scenarios [--date 2026-12-02]

These orders are not in returns.csv, so the fraud band comes from the mock's heuristic (source
'heuristic'), not the dataset. Expected outcomes are the prototype's intended journeys
(docs/G2_Retail_Prototype_Integration_Spec.md §2).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

from eval import harness as H

OUT = Path(__file__).resolve().parent / "results" / "demo_scenarios"

SCENARIOS = [
    # (case id, order, reason, condition, photos, resolution, intended route, journey)
    ("RET-DEMO-J1", "ORD-004871", "size_fit", "tags_intact", 0, "refund", "auto_resolve", "J1 shirt, auto-refund within limit"),
    ("RET-DEMO-J2", "ORD-004912", "defective_damaged", "opened", 1, "refund", "supervisor_approval", "J2 phone, refund above INR 5,000"),
    ("RET-DEMO-J3", "ORD-004655", "item_missing", "unopened", 0, "refund", "human_review", "J3 cookware, item missing, no photo: high risk"),
    ("RET-DEMO-J4", "ORD-004390", "changed_mind", "opened", 0, "refund", "reject_with_clause", "Opened Beauty serum: refused with clause"),
    ("RET-DEMO-J5", "ORD-004998", "changed_mind", "unopened", 0, "refund", "not_returnable", "Earbuds in transit: no return yet"),
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-02", help="request date (the demo day)")
    args = ap.parse_args(argv)

    rows = []
    with contextlib.redirect_stderr(io.StringIO()), H.Harness() as h:
        for cid, order_id, reason, cond, photos, res, intended, journey in SCENARIOS:
            ec = {
                "case_id": cid,
                "input": {
                    "order_id": order_id,
                    "customer_id": "CUST-01284",
                    "request_date": args.date,
                    "reason": reason,
                    "condition": cond,
                    "requested_resolution": res,
                    "photo_count": photos,
                },
            }
            try:
                r = h.run_case(ec, approve_gated=False)
            except Exception as e:  # noqa: BLE001 - the in-process test client re-raises server errors
                # Recorded as an error row and fails the demo's exit code. test_eval_targets covers the
                # in-transit path directly, so a crash cannot pass the pytest gate unnoticed.
                r = {"case_id": cid, "error": f"{type(e).__name__}: {e}"}
            got = r.get("route") or ("error" if r.get("error") or r.get("http_status") != 200 else "?")
            rows.append(
                {
                    "case_id": cid,
                    "journey": journey,
                    "intended": intended,
                    "got_route": got,
                    # A clean refusal (4xx) is the right answer for an undelivered order; a crash (500 or exception) is not.
                    "match": got == intended or (intended == "not_returnable" and r.get("http_status") in (409, 422)),
                    "eligibility": r.get("eligibility"),
                    "clause": r.get("clause"),
                    "day_of_window": None,
                    "risk_band": r.get("risk_band"),
                    "http_status": r.get("http_status"),
                    "error": r.get("error"),
                    "trace": r.get("trace"),
                }
            )

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(rows, indent=2, default=str) + "\n", encoding="utf-8")
    lines = [
        f"# Demo scenarios on {args.date}",
        "",
        "| Case | Journey | Intended | Got | Eligibility | Clause | Risk band | OK |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for x in rows:
        lines.append(
            f"| {x['case_id']} | {x['journey']} | {x['intended']} | {x['got_route']} | {x['eligibility']} | "
            f"{x['clause']} | {x['risk_band']} | {'yes' if x['match'] else '**NO**'} |"
        )
    errs = [x for x in rows if x["error"]]
    if errs:
        lines += ["", "Errors:", ""] + [f"- {x['case_id']} (HTTP {x['http_status']}): {x['error'][:200]}" for x in errs]
    (OUT / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if all(x["match"] for x in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
